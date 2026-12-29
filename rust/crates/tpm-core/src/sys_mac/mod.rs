//! Isolated macOS native FFI boundary (Security.framework, libproc, sysctl, flock).
//! Every `unsafe` block carries an explicit `// SAFETY:` justification.

#[cfg(target_os = "macos")]
pub mod http_mac;
#[cfg(target_os = "macos")]
pub mod instance_posix;
#[cfg(target_os = "macos")]
pub mod keychain;
#[cfg(target_os = "macos")]
pub mod process_mac;
#[cfg(target_os = "macos")]
pub mod tcp_ports;
