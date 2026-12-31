#![forbid(unsafe_code)]

//! Bounded headless CLI execution guard on macOS (`ProcessGroupGuard`,
//! closed stdin, `<= 2s` timeout, process-group kill on timeout).

use std::io::{self, Read};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use crate::atomic_io::is_unsafe_path;
use crate::sys_mac::process_mac::ProcessGroupGuard;

pub const DEFAULT_CLI_TIMEOUT: Duration = Duration::from_millis(2000);
pub const MAX_CLI_STDOUT_BYTES: usize = 16 * 1024;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CliExecOutput {
    pub stdout: String,
    pub exit_code: Option<i32>,
    pub timed_out: bool,
}

fn read_bounded(reader: impl Read, limit: usize) -> Vec<u8> {
    let mut out = Vec::new();
    let mut limited = reader.take(limit as u64);
    let _ = limited.read_to_end(&mut out);
    out
}

/// Run an absolute executable in its own POSIX process group with closed stdin,
/// bounded stdout, and strict `<= 2s` timeout killing `-pgid` on timeout/drop.
pub fn run_bounded_cli(exe: &Path, args: &[&str], timeout: Duration) -> io::Result<CliExecOutput> {
    if !exe.is_absolute() || !exe.is_file() || is_unsafe_path(exe) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "refusing unsafe or relative executable",
        ));
    }
    let effective_timeout = timeout.min(DEFAULT_CLI_TIMEOUT);
    let mut cmd = Command::new(exe);
    cmd.args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    let (mut child, guard) = ProcessGroupGuard::spawn(&mut cmd)?;
    let stdout = child.stdout.take();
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
            let exit_code = child.try_wait().ok().flatten().and_then(|s| s.code());
            drop(guard);
            let _ = child.wait();
            Ok(CliExecOutput {
                stdout: String::from_utf8_lossy(&bytes).into_owned(),
                exit_code,
                timed_out: false,
            })
        }
        Err(_) => {
            drop(guard);
            let _ = child.kill();
            let _ = child.wait();
            Ok(CliExecOutput {
                stdout: String::new(),
                exit_code: None,
                timed_out: true,
            })
        }
    }
}
