#![forbid(unsafe_code)]

//! Thin re-export delegating 9-CLI path resolution to `tpm_core::hookup::probe`.

pub use tpm_core::hookup::probe::{resolve_home, user_home, HookupEnv};
