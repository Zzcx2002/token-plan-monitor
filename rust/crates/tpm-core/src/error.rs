#![forbid(unsafe_code)]

use thiserror::Error;

/// Unified error type for `tpm-core` operations.
#[derive(Debug, Error)]
pub enum CoreError {
    #[error("I/O error: {0}")]
    Io(#[from] std::io::Error),

    #[error("JSON error: {0}")]
    Json(#[from] serde_json::Error),

    #[error("SQLite error: {0}")]
    Sqlite(#[from] rusqlite::Error),

    #[error("validation error: {0}")]
    Validation(String),

    #[error("unsafe path rejected: {0}")]
    UnsafePath(String),

    #[error("lock timeout: {0}")]
    LockTimeout(String),

    #[error("credential blob too large: {len} bytes exceeds {max}-byte WinCred limit")]
    CredentialTooLarge { len: usize, max: usize },

    #[error("credential vault error: {0}")]
    Vault(String),

    #[error("single-instance error: {0}")]
    Instance(String),

    #[error("ledger verification mismatch: {0}")]
    LedgerVerification(String),
}

pub type CoreResult<T> = Result<T, CoreError>;
