#![deny(unsafe_op_in_unsafe_fn)]
// macOS build compatibility: pre-existing Windows-first modules trigger these two lints
// under the newer local clippy; keeping them scoped to macOS leaves Windows CI unchanged.
#![cfg_attr(target_os = "macos", allow(unused_imports, clippy::needless_bool))]

//! Shared core library for TokenPlanMonitor (zero UI dependencies).
//! All business modules enforce `#![forbid(unsafe_code)]`; Win32 FFI is strictly
//! isolated inside [`sys_win`].

pub mod agent;
pub mod atomic_io;
pub(crate) mod atomic_io_unix;
pub mod decimal;
pub mod error;
pub mod hook;
pub mod hookup;
pub mod http;
pub mod instance;
pub mod ledger;
pub mod metered;
pub mod paths;
pub mod presentation;
pub mod providers;
pub mod runtime;
pub mod schema;
pub mod small_sort;
#[cfg(target_os = "macos")]
pub mod sys_mac;
#[cfg(windows)]
pub mod sys_win;
pub mod vault;

#[doc(hidden)]
pub use serde as __serde;
