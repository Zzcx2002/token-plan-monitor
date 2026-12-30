//! Bounded headless CLI execution guard on Windows (`CREATE_NO_WINDOW` + `JobGuard`,
//! closed stdin, `<= 2s` timeout, process-tree kill on timeout, zero shell wrappers).

use std::io::{self, Read};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use crate::atomic_io::is_unsafe_path;
use crate::sys_win::job_guard::JobGuard;

pub const DEFAULT_CLI_TIMEOUT: Duration = Duration::from_millis(2000);
pub const MAX_CLI_STDOUT_BYTES: usize = 16 * 1024;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CliExecOutput {
    pub stdout: String,
    pub exit_code: Option<i32>,
    pub timed_out: bool,
}

fn is_shell_wrapper(exe: &Path) -> bool {
    exe.extension().and_then(|e| e.to_str()).is_some_and(|ext| {
        ext.eq_ignore_ascii_case("cmd")
            || ext.eq_ignore_ascii_case("bat")
            || ext.eq_ignore_ascii_case("ps1")
    })
}

fn read_bounded(reader: impl Read, limit: usize) -> Vec<u8> {
    let mut out = Vec::new();
    let mut limited = reader.take(limit as u64);
    let _ = limited.read_to_end(&mut out);
    out
}

/// Run an absolute non-shell executable with `CREATE_NO_WINDOW`, closed stdin,
/// `JobGuard` kill-on-close protection, bounded stdout, and strict `<= 2s` timeout.
pub fn run_bounded_cli(exe: &Path, args: &[&str], timeout: Duration) -> io::Result<CliExecOutput> {
    if !exe.is_absolute() || !exe.is_file() || is_unsafe_path(exe) || is_shell_wrapper(exe) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "refusing unsafe, relative, or shell-wrapper executable",
        ));
    }
    let effective_timeout = timeout.min(DEFAULT_CLI_TIMEOUT);
    let mut cmd = Command::new(exe);
    cmd.args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    let mut guard = JobGuard::spawn_no_window(&mut cmd)?;
    let stdout = guard.take_stdout();
    let (tx, rx) = mpsc::sync_channel::<Vec<u8>>(1);
    let _reader_thread = thread::Builder::new()
        .name("tpm-cli-ver-out".to_string())
        .spawn(move || {
            let bytes = stdout
                .map(|s| read_bounded(s, MAX_CLI_STDOUT_BYTES))
                .unwrap_or_default();
            let _ = tx.send(bytes);
        });

    match rx.recv_timeout(effective_timeout) {
        Ok(bytes) => {
            let exit_code = guard.try_wait().ok().flatten().and_then(|s| s.code());
            drop(guard);
            Ok(CliExecOutput {
                stdout: String::from_utf8_lossy(&bytes).into_owned(),
                exit_code,
                timed_out: false,
            })
        }
        Err(_) => {
            guard.mark_err();
            drop(guard);
            Ok(CliExecOutput {
                stdout: String::new(),
                exit_code: None,
                timed_out: true,
            })
        }
    }
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;
    use std::time::Instant;

    use super::*;

    #[test]
    fn rejects_relative_and_cmd_wrappers() {
        assert!(
            run_bounded_cli(Path::new("mimo.exe"), &["--version"], DEFAULT_CLI_TIMEOUT).is_err()
        );
        assert!(run_bounded_cli(
            Path::new(r"C:\Windows\System32\foo.cmd"),
            &["--version"],
            DEFAULT_CLI_TIMEOUT
        )
        .is_err());
    }

    #[test]
    fn timeout_kills_slow_process_quickly() -> io::Result<()> {
        let root = std::env::var_os("SystemRoot").unwrap_or_else(|| r"C:\Windows".into());
        let ping = PathBuf::from(root).join("System32").join("PING.EXE");
        if !ping.is_file() {
            return Ok(());
        }
        let t0 = Instant::now();
        let out = run_bounded_cli(
            &ping,
            &["-n", "10", "127.0.0.1"],
            Duration::from_millis(250),
        )?;
        assert!(out.timed_out);
        assert!(t0.elapsed() < Duration::from_millis(1200));
        Ok(())
    }
}
