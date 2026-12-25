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

/// Concatenate two slices without emitting `core::fmt` landing pads.
#[inline(never)]
pub(crate) fn join2(a: &str, b: &str) -> String {
    let mut s = String::with_capacity(a.len() + b.len());
    s.push_str(a);
    s.push_str(b);
    s
}

/// Concatenate three slices without emitting `core::fmt` landing pads.
#[inline(never)]
pub(crate) fn join3(a: &str, b: &str, c: &str) -> String {
    let mut s = String::with_capacity(a.len() + b.len() + c.len());
    s.push_str(a);
    s.push_str(b);
    s.push_str(c);
    s
}

/// Append a base-10 `u64` without `core::fmt`.
#[inline(never)]
pub(crate) fn push_u64(out: &mut String, mut n: u64) {
    let mut buf = [0u8; 20];
    let mut i = buf.len();
    loop {
        i -= 1;
        buf[i] = b'0' + (n % 10) as u8;
        n /= 10;
        if n == 0 {
            break;
        }
    }
    for &b in &buf[i..] {
        out.push(b as char);
    }
}

/// Append a zero-padded 2-digit decimal (`00..99`) without `core::fmt`.
#[inline(never)]
pub(crate) fn push_u64_2(out: &mut String, n: u64) {
    let v = n % 100;
    out.push((b'0' + (v / 10) as u8) as char);
    out.push((b'0' + (v % 10) as u8) as char);
}

/// Format `{n}{suffix}` without `core::fmt`.
#[inline(never)]
pub(crate) fn fmt_count_suffix(n: u64, suffix: &str) -> String {
    let mut s = String::with_capacity(12 + suffix.len());
    push_u64(&mut s, n);
    s.push_str(suffix);
    s
}

/// Format `{a}{mid}{b}{suffix}` without `core::fmt`.
#[inline(never)]
pub(crate) fn fmt_pair_counts(a: u64, mid: &str, b: u64, suffix: &str) -> String {
    let mut s = String::with_capacity(16 + mid.len() + suffix.len());
    push_u64(&mut s, a);
    s.push_str(mid);
    push_u64(&mut s, b);
    s.push_str(suffix);
    s
}
