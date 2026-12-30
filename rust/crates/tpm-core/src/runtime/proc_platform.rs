#![forbid(unsafe_code)]

//! Platform-neutral process sampling, loopback TCP port probing, and data-dir watcher
//! abstractions isolating `sys_win` and `sys_mac` from `tpm_core::runtime`.

use std::collections::HashSet;
use std::path::Path;

use crate::error::CoreResult;

/// Platform-neutral OS process snapshot row.
#[derive(Debug, Clone, PartialEq)]
pub struct ProcessRow {
    pub pid: u32,
    pub ppid: u32,
    pub image_name: String,
    pub args: String,
    pub cpu_percent: f64,
}

#[cfg(windows)]
impl From<&crate::sys_win::process_spi::SpiProcessRow> for ProcessRow {
    fn from(r: &crate::sys_win::process_spi::SpiProcessRow) -> Self {
        Self {
            pid: r.pid,
            ppid: r.ppid,
            image_name: r.image_name.clone(),
            args: r.args.clone(),
            cpu_percent: r.cpu_percent,
        }
    }
}

#[cfg(windows)]
impl From<crate::sys_win::process_spi::SpiProcessRow> for ProcessRow {
    fn from(r: crate::sys_win::process_spi::SpiProcessRow) -> Self {
        Self {
            pid: r.pid,
            ppid: r.ppid,
            image_name: r.image_name,
            args: r.args,
            cpu_percent: r.cpu_percent,
        }
    }
}

#[cfg(target_os = "macos")]
impl From<&crate::sys_mac::process_mac::MacProcessRow> for ProcessRow {
    fn from(r: &crate::sys_mac::process_mac::MacProcessRow) -> Self {
        Self {
            pid: r.pid,
            ppid: r.ppid,
            image_name: r.image_name.clone(),
            args: r.args.clone(),
            cpu_percent: r.cpu_percent,
        }
    }
}

#[cfg(target_os = "macos")]
impl From<crate::sys_mac::process_mac::MacProcessRow> for ProcessRow {
    fn from(r: crate::sys_mac::process_mac::MacProcessRow) -> Self {
        Self {
            pid: r.pid,
            ppid: r.ppid,
            image_name: r.image_name,
            args: r.args,
            cpu_percent: r.cpu_percent,
        }
    }
}

/// Platform-neutral stateful process sampler interface.
pub trait ProcessSampler {
    fn poll_rows(
        &mut self,
        candidate_exes: &HashSet<String>,
        exclude_pid: Option<u32>,
    ) -> CoreResult<Vec<ProcessRow>>;
}

#[cfg(windows)]
impl ProcessSampler for crate::sys_win::process_spi::SpiProcessSampler {
    fn poll_rows(
        &mut self,
        candidate_exes: &HashSet<String>,
        exclude_pid: Option<u32>,
    ) -> CoreResult<Vec<ProcessRow>> {
        Ok(self
            .poll(candidate_exes, exclude_pid)?
            .into_iter()
            .map(ProcessRow::from)
            .collect())
    }
}

#[cfg(target_os = "macos")]
impl ProcessSampler for crate::sys_mac::process_mac::MacProcessSampler {
    fn poll_rows(
        &mut self,
        candidate_exes: &HashSet<String>,
        exclude_pid: Option<u32>,
    ) -> CoreResult<Vec<ProcessRow>> {
        Ok(self
            .poll(candidate_exes, exclude_pid)?
            .into_iter()
            .map(ProcessRow::from)
            .collect())
    }
}

/// Default OS-native process sampler (`SpiProcessSampler` on Windows, `MacProcessSampler` on macOS).
#[derive(Default)]
pub struct PlatformProcessSampler {
    #[cfg(windows)]
    inner: crate::sys_win::process_spi::SpiProcessSampler,
    #[cfg(target_os = "macos")]
    inner: crate::sys_mac::process_mac::MacProcessSampler,
}

impl PlatformProcessSampler {
    pub fn new() -> Self {
        Self::default()
    }
}

impl ProcessSampler for PlatformProcessSampler {
    fn poll_rows(
        &mut self,
        candidate_exes: &HashSet<String>,
        exclude_pid: Option<u32>,
    ) -> CoreResult<Vec<ProcessRow>> {
        #[cfg(any(windows, target_os = "macos"))]
        {
            self.inner.poll_rows(candidate_exes, exclude_pid)
        }
        #[cfg(not(any(windows, target_os = "macos")))]
        {
            let _ = (candidate_exes, exclude_pid);
            Ok(Vec::new())
        }
    }
}

/// Query loopback TCP listening ports owned by `pid` on the current OS.
pub fn listening_loopback_ports_for_pid(pid: u32) -> Vec<u16> {
    #[cfg(windows)]
    {
        crate::sys_win::tcp_ports::listening_loopback_ports_for_pid(pid)
    }
    #[cfg(target_os = "macos")]
    {
        crate::sys_mac::tcp_ports::listening_loopback_ports_for_pid(pid)
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = pid;
        Vec::new()
    }
}

/// Platform directory watcher for `data_dir` (recursive `WinDirWatcher` on Windows;
/// polling fallback on macOS/Unix with zero new crates).
#[cfg(windows)]
pub type DataDirWatcher = Option<crate::sys_win::dir_watch::WinDirWatcher>;

#[cfg(not(windows))]
#[derive(Debug, Default)]
pub struct DataDirWatcher;

pub fn watch_data_dir(data_dir: &Path) -> DataDirWatcher {
    #[cfg(windows)]
    {
        crate::sys_win::dir_watch::WinDirWatcher::watch(
            data_dir,
            true,
            std::time::Duration::from_millis(250),
        )
        .ok()
    }
    #[cfg(not(windows))]
    {
        let _ = data_dir;
        DataDirWatcher
    }
}

pub fn poll_data_dir_dirty(watcher: &mut DataDirWatcher) -> bool {
    #[cfg(windows)]
    {
        watcher
            .as_mut()
            .is_some_and(|w| w.poll_dirty().unwrap_or(false))
    }
    #[cfg(not(windows))]
    {
        let _ = watcher;
        true
    }
}
