#![forbid(unsafe_code)]

use std::path::Path;

#[cfg(not(any(windows, target_os = "macos")))]
use crate::error::CoreError;
use crate::error::CoreResult;
use crate::paths::scope_hash;

/// Named Win32 Mutex, Raise Event, and Quit Event identifiers for a given data directory.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InstanceNames {
    pub scope_hash: String,
    pub mutex_name: String,
    pub raise_event_name: String,
    pub quit_event_name: String,
}

impl InstanceNames {
    /// Derive `scope_hash`, `Local\TokenPlanMonitor.SingleInstance.<hash>`,
    /// `Local\TokenPlanMonitor.Raise.<hash>` (matching Python `core/instance.py`),
    /// and `Local\TokenPlanMonitor_Quit_<hash>` for graceful shutdown signaling.
    pub fn for_data_dir(data_dir: &Path) -> CoreResult<Self> {
        let hash = scope_hash(data_dir)?;
        Ok(Self::from_scope_hash(hash))
    }

    /// Build instance names directly from a precomputed 16-hex scope hash.
    pub fn from_scope_hash(scope_hash: String) -> Self {
        let mutex_name = format!(r"Local\TokenPlanMonitor.SingleInstance.{scope_hash}");
        let raise_event_name = format!(r"Local\TokenPlanMonitor.Raise.{scope_hash}");
        let quit_event_name = format!(r"Local\TokenPlanMonitor_Quit_{scope_hash}");
        Self {
            scope_hash,
            mutex_name,
            raise_event_name,
            quit_event_name,
        }
    }
}

/// Cross-process single-instance guard backed by Win32 Mutex + auto-reset Raise Event
/// on Windows, or POSIX `flock(LOCK_EX | LOCK_NB)` on macOS.
pub struct SingleInstance {
    names: InstanceNames,
    #[cfg(windows)]
    inner: Option<crate::sys_win::instance::WinSingleInstance>,
    #[cfg(target_os = "macos")]
    data_dir: std::path::PathBuf,
    #[cfg(target_os = "macos")]
    inner: Option<crate::sys_mac::instance_posix::PosixInstanceLock>,
}

impl SingleInstance {
    /// Prepare a single-instance controller scoped to `data_dir`.
    pub fn for_data_dir(data_dir: &Path) -> CoreResult<Self> {
        let names = InstanceNames::for_data_dir(data_dir)?;
        Ok(Self {
            names,
            #[cfg(windows)]
            inner: None,
            #[cfg(target_os = "macos")]
            data_dir: data_dir.to_path_buf(),
            #[cfg(target_os = "macos")]
            inner: None,
        })
    }

    pub fn names(&self) -> &InstanceNames {
        &self.names
    }

    /// Acquire the primary instance lock. Returns `Ok(true)` if acquired, `Ok(false)` if
    /// another instance already owns the lock.
    pub fn acquire(&mut self) -> CoreResult<bool> {
        #[cfg(windows)]
        {
            if self.inner.is_some() {
                return Ok(true);
            }
            match crate::sys_win::instance::WinSingleInstance::try_acquire(
                &self.names.mutex_name,
                &self.names.raise_event_name,
                &self.names.quit_event_name,
            )? {
                Some(handle) => {
                    self.inner = Some(handle);
                    Ok(true)
                }
                None => Ok(false),
            }
        }
        #[cfg(target_os = "macos")]
        {
            if self.inner.is_some() {
                return Ok(true);
            }
            match crate::sys_mac::instance_posix::PosixInstanceLock::try_acquire(&self.data_dir)? {
                Some(lock) => {
                    self.inner = Some(lock);
                    Ok(true)
                }
                None => Ok(false),
            }
        }
        #[cfg(not(any(windows, target_os = "macos")))]
        {
            Err(CoreError::Instance(
                "single-instance lock is only available on Windows and macOS".to_string(),
            ))
        }
    }

    /// Signal an already-running primary instance to raise its window.
    pub fn signal_existing(&self) -> CoreResult<bool> {
        #[cfg(windows)]
        {
            crate::sys_win::instance::signal_raise_event(&self.names.raise_event_name)
        }
        #[cfg(target_os = "macos")]
        {
            Ok(false)
        }
        #[cfg(not(any(windows, target_os = "macos")))]
        {
            Err(CoreError::Instance(
                "Win32 raise event is only available on Windows".to_string(),
            ))
        }
    }

    /// Signal an already-running primary instance to exit gracefully.
    /// Returns `Ok(false)` cleanly if no instance has created the Quit Event.
    pub fn signal_quit(&self) -> CoreResult<bool> {
        #[cfg(windows)]
        {
            crate::sys_win::instance::signal_quit_event(&self.names.quit_event_name)
        }
        #[cfg(target_os = "macos")]
        {
            Ok(false)
        }
        #[cfg(not(any(windows, target_os = "macos")))]
        {
            Err(CoreError::Instance(
                "Win32 quit event is only available on Windows".to_string(),
            ))
        }
    }

    /// Check and consume a pending raise signal without blocking.
    pub fn poll_raise_signal(&self) -> bool {
        #[cfg(windows)]
        {
            self.inner
                .as_ref()
                .is_some_and(crate::sys_win::instance::WinSingleInstance::poll_raise_signal)
        }
        #[cfg(not(windows))]
        {
            false
        }
    }

    /// Zero-polling blocking wait for a raise signal with bounded timeout in milliseconds.
    pub fn wait_raise_signal(&self, timeout_ms: u32) -> CoreResult<bool> {
        #[cfg(windows)]
        {
            match self.inner.as_ref() {
                Some(inner) => inner.wait_raise_signal(timeout_ms),
                None => Ok(false),
            }
        }
        #[cfg(not(windows))]
        {
            let _ = timeout_ms;
            Ok(false)
        }
    }

    /// Zero-polling indefinite wait for a raise signal.
    pub fn wait_raise_signal_infinite(&self) -> CoreResult<bool> {
        #[cfg(windows)]
        {
            match self.inner.as_ref() {
                Some(inner) => inner.wait_raise_signal_infinite(),
                None => Ok(false),
            }
        }
        #[cfg(not(windows))]
        {
            Ok(false)
        }
    }

    /// Return the raw auto-reset Raise Event handle value (`usize`) for Win32 `MsgWaitForMultipleObjectsEx`.
    pub fn raise_event_raw_handle(&self) -> Option<usize> {
        #[cfg(windows)]
        {
            self.inner
                .as_ref()
                .and_then(crate::sys_win::instance::WinSingleInstance::raise_event_raw_handle)
        }
        #[cfg(not(windows))]
        {
            None
        }
    }

    /// Check and consume a pending quit signal without blocking.
    pub fn poll_quit_signal(&self) -> bool {
        #[cfg(windows)]
        {
            self.inner
                .as_ref()
                .is_some_and(crate::sys_win::instance::WinSingleInstance::poll_quit_signal)
        }
        #[cfg(not(windows))]
        {
            false
        }
    }

    /// Zero-polling blocking wait for a quit signal with bounded timeout in milliseconds.
    pub fn wait_quit_signal(&self, timeout_ms: u32) -> CoreResult<bool> {
        #[cfg(windows)]
        {
            match self.inner.as_ref() {
                Some(inner) => inner.wait_quit_signal(timeout_ms),
                None => Ok(false),
            }
        }
        #[cfg(not(windows))]
        {
            let _ = timeout_ms;
            Ok(false)
        }
    }

    /// Return the raw auto-reset Quit Event handle value (`usize`) for Win32 `MsgWaitForMultipleObjectsEx`.
    pub fn quit_event_raw_handle(&self) -> Option<usize> {
        #[cfg(windows)]
        {
            self.inner
                .as_ref()
                .and_then(crate::sys_win::instance::WinSingleInstance::quit_event_raw_handle)
        }
        #[cfg(not(windows))]
        {
            None
        }
    }

    /// Release the held handles immediately.
    pub fn release(&mut self) {
        #[cfg(any(windows, target_os = "macos"))]
        {
            self.inner = None;
        }
    }
}

#[cfg(all(test, target_os = "macos"))]
mod macos_tests {
    use super::*;

    #[test]
    fn single_instance_posix_flock_roundtrip() -> CoreResult<()> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-instance-mac-{}",
            uuid::Uuid::new_v4().simple()
        ));
        std::fs::create_dir_all(&dir)?;
        let mut primary = SingleInstance::for_data_dir(&dir)?;
        let mut secondary = SingleInstance::for_data_dir(&dir)?;
        assert!(primary.acquire()?);
        assert!(primary.acquire()?);
        assert!(!secondary.acquire()?);
        primary.release();
        assert!(secondary.acquire()?);
        secondary.release();
        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;

    #[test]
    fn single_instance_mutex_and_raise_event_roundtrip() -> CoreResult<()> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-instance-test-{}",
            uuid::Uuid::new_v4().simple()
        ));
        std::fs::create_dir_all(&dir)?;

        let mut primary = SingleInstance::for_data_dir(&dir)?;
        let mut secondary = SingleInstance::for_data_dir(&dir)?;

        assert!(primary.acquire()?);
        assert!(!secondary.acquire()?);
        assert!(!primary.poll_raise_signal());

        assert!(secondary.signal_existing()?);
        assert!(primary.wait_raise_signal(1000)?);
        // Auto-reset event should now be cleared.
        assert!(!primary.poll_raise_signal());

        primary.release();
        assert!(secondary.acquire()?);
        secondary.release();

        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }

    #[test]
    fn single_instance_quit_event_isolated_roundtrip() -> CoreResult<()> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-quit-event-test-{}",
            uuid::Uuid::new_v4().simple()
        ));
        std::fs::create_dir_all(&dir)?;

        let mut primary = SingleInstance::for_data_dir(&dir)?;
        let secondary = SingleInstance::for_data_dir(&dir)?;
        assert_eq!(
            primary.names().quit_event_name,
            format!(
                r"Local\TokenPlanMonitor_Quit_{}",
                primary.names().scope_hash
            )
        );
        // No owner yet: signaling quit must return Ok(false) cleanly.
        assert!(!secondary.signal_quit()?);

        assert!(primary.acquire()?);
        assert!(primary.quit_event_raw_handle().is_some());
        assert!(!primary.poll_quit_signal());

        assert!(secondary.signal_quit()?);
        assert!(primary.wait_quit_signal(1000)?);
        // Auto-reset quit event should now be cleared.
        assert!(!primary.poll_quit_signal());

        primary.release();
        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }
}
