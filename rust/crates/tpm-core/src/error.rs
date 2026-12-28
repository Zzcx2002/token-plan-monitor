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

const ALLOWED_ENV_VARS: &[&str] = &[
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
];

const RAW_ERROR_PREFIXES: &[&str] = &[
    "validation error:",
    "unsafe path rejected:",
    "lock timeout:",
    "i/o error:",
    "json error:",
    "sqlite error:",
    "credential vault error:",
    "single-instance error:",
    "ledger verification mismatch:",
    "error:",
];

const SLUG_ZH_MAP: &[(&str, &str)] = &[
    ("api_mode", "接口协议"),
    ("reasoning_effort", "推理强度"),
    ("wire_api", "协议模式"),
    ("model_provider", "服务商标识"),
    ("agent_id", "代理标识"),
    ("auth_style", "认证方式"),
    ("base_url", "接口地址"),
    ("api_key", "推理密钥"),
    ("env_key", "环境变量"),
];

fn is_ascii_word(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_'
}

fn is_path_or_config_segment(seg: &str) -> bool {
    let lower = seg.to_ascii_lowercase();
    seg.contains('/')
        || seg.contains('\\')
        || seg.starts_with("~/")
        || lower.ends_with(".json")
        || lower.ends_with(".toml")
        || lower.ends_with(".yaml")
        || lower.ends_with(".env")
}

fn sanitize_slug_tokens(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0usize;
    while i < bytes.len() {
        if !bytes[i].is_ascii_alphabetic() || (i > 0 && is_ascii_word(bytes[i - 1])) {
            let next = if bytes[i].is_ascii() {
                i + 1
            } else {
                let mut k = i + 1;
                while k < bytes.len() && !text.is_char_boundary(k) {
                    k += 1;
                }
                k
            };
            out.push_str(&text[i..next]);
            i = next;
            continue;
        }
        let start = i;
        while i < bytes.len() && is_ascii_word(bytes[i]) {
            i += 1;
        }
        let tok = &text[start..i];
        let Some(us) = tok.find('_') else {
            out.push_str(tok);
            continue;
        };
        if us == 0 || us + 1 >= tok.len() {
            out.push_str(tok);
            continue;
        }
        let is_flag = start >= 2 && &bytes[start - 2..start] == b"--";
        let seg_start = text[..start]
            .rmatch_indices(|c: char| {
                c.is_whitespace()
                    || matches!(
                        c,
                        '(' | ')'
                            | '（'
                            | '）'
                            | '，'
                            | '。'
                            | '：'
                            | '；'
                            | '、'
                            | '"'
                            | '\''
                            | ','
                            | ';'
                    )
            })
            .next()
            .map_or(0, |(p, m)| p + m.len());
        let seg_end = text[i..]
            .find(|c: char| {
                c.is_whitespace()
                    || matches!(
                        c,
                        '(' | ')'
                            | '（'
                            | '）'
                            | '，'
                            | '。'
                            | '：'
                            | '；'
                            | '、'
                            | '"'
                            | '\''
                            | ','
                            | ';'
                    )
            })
            .map_or(text.len(), |p| i + p);
        let seg = &text[seg_start..seg_end];
        if is_flag
            || ALLOWED_ENV_VARS.contains(&tok)
            || is_path_or_config_segment(seg)
            || seg.starts_with("--")
        {
            out.push_str(tok);
        } else if let Some((_, zh)) = SLUG_ZH_MAP.iter().find(|(k, _)| *k == tok) {
            out.push_str(zh);
        } else {
            out.push_str(&tok.replace('_', "-"));
        }
    }
    out
}

fn sanitize_user_zh_message(raw: &str) -> String {
    let mut s = raw.trim();
    loop {
        let lower = s.to_ascii_lowercase();
        let mut stripped = None;
        for prefix in RAW_ERROR_PREFIXES {
            if lower.starts_with(prefix) {
                stripped = Some(s[prefix.len()..].trim());
                break;
            }
        }
        match stripped {
            Some(rest) => s = rest,
            None => break,
        }
    }
    let lower = s.to_ascii_lowercase();
    if lower.contains("refusing symlink") {
        return "检测到不安全的符号链接或路径，已拒绝操作".to_string();
    }
    if lower.contains("timed out waiting for advisory lock") {
        return "配置文件锁等待超时，请稍后重试".to_string();
    }
    if lower.contains("exceeds maximum allowed size") {
        return "配置文件体积超出安全上限，已拒绝读取".to_string();
    }
    if lower.contains("path has no parent") || lower.contains("invalid filename") {
        return "配置文件路径无效，请检查后重试".to_string();
    }
    let cleaned = sanitize_slug_tokens(s).trim().to_string();
    if cleaned.is_empty() {
        "操作失败，请检查配置后重试".to_string()
    } else {
        cleaned
    }
}

impl CoreError {
    /// Controlled Simplified Chinese error string for UI banners/notices (leaves `Display` intact).
    #[inline(never)]
    pub fn to_user_zh(&self) -> String {
        match self {
            Self::Validation(msg) => sanitize_user_zh_message(msg),
            Self::UnsafePath(_) => "检测到不安全的符号链接或路径，已拒绝操作".to_string(),
            Self::LockTimeout(_) => "配置文件锁等待超时，请稍后重试".to_string(),
            Self::Io(_) => "读写配置文件失败，请检查文件权限后重试".to_string(),
            Self::Json(_) => "配置文件 JSON 格式无效，请检查并修正后重试".to_string(),
            Self::Sqlite(_) => "本地数据库读写失败，请稍后重试".to_string(),
            Self::CredentialTooLarge { .. } => {
                "凭据内容超过 Windows 凭据管理器长度上限".to_string()
            }
            Self::Vault(_) => "访问 Windows 凭据管理器失败，请检查系统凭据状态".to_string(),
            Self::Instance(_) => "实例状态检查失败，请稍后重试".to_string(),
            Self::LedgerVerification(_) => "本地账本校验不一致，请重新刷新数据".to_string(),
        }
    }
}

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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn to_user_zh_covers_all_variants_and_sanitizes_validation_messages() -> Result<(), String> {
        let Err(json_err) = serde_json::from_str::<serde_json::Value>("{") else {
            return Err("expected json parse error".to_string());
        };
        let cases = [
            CoreError::Validation("validation error: 参数错误".into()),
            CoreError::UnsafePath("refusing symlink: C:\\x".into()),
            CoreError::LockTimeout("timed out waiting for advisory lock".into()),
            CoreError::Io(std::io::Error::new(
                std::io::ErrorKind::PermissionDenied,
                "access denied",
            )),
            CoreError::Json(json_err),
            CoreError::Sqlite(rusqlite::Error::InvalidQuery),
            CoreError::CredentialTooLarge {
                len: 3000,
                max: 2560,
            },
            CoreError::Vault("secret-leak".into()),
            CoreError::Instance("mutex failed".into()),
            CoreError::LedgerVerification("hash mismatch".into()),
        ];
        for err in cases {
            let zh = err.to_user_zh();
            assert!(!zh.is_empty());
            for bad in [
                "validation error",
                "unsafe path",
                "lock timeout",
                "I/O error",
                "JSON error",
                "refusing symlink",
                "secret-leak",
                "access denied",
            ] {
                assert!(!zh.contains(bad), "leaked `{bad}` in `{zh}`");
            }
        }
        assert_eq!(
            CoreError::Validation("unsafe path rejected: refusing symlink: x".into()).to_user_zh(),
            "检测到不安全的符号链接或路径，已拒绝操作"
        );
        assert_eq!(
            CoreError::Validation("timed out waiting for advisory lock: x".into()).to_user_zh(),
            "配置文件锁等待超时，请稍后重试"
        );
        let slug = CoreError::Validation(
            "api_mode reasoning_effort wire_api model_provider agent_id unknown_tok".into(),
        )
        .to_user_zh();
        assert_eq!(
            slug,
            "接口协议 推理强度 协议模式 服务商标识 代理标识 unknown-tok"
        );
        let kept =
            CoreError::Validation("请检查 HTTPS_PROXY 与 auth_profiles.json".into()).to_user_zh();
        assert!(kept.contains("HTTPS_PROXY") && kept.contains("auth_profiles.json"));
        let zcode_msg = crate::hookup::zcode_probe::ZCODE_RUNNING_BLOCK_MSG;
        assert_eq!(
            CoreError::Validation(zcode_msg.into()).to_user_zh(),
            zcode_msg
        );
        assert_eq!(
            CoreError::Validation("检测到 bad_slug）请检查".into()).to_user_zh(),
            "检测到 bad-slug）请检查"
        );
        let path_zh =
            CoreError::Validation("无法读取 C:\\Users\\张\u{3000}三\\my_dir\\settings.json".into())
                .to_user_zh();
        assert!(path_zh.contains("无法读取") && path_zh.contains("settings.json"));
        let nbsp_zh = CoreError::Validation("错误\u{00A0}api_mode".into()).to_user_zh();
        assert_eq!(nbsp_zh, "错误\u{00A0}接口协议");
        assert!(!nbsp_zh.contains('_'));
        assert_eq!(
            CoreError::Validation(
                "file C:\\x\\settings.json exceeds maximum allowed size of 16777216 bytes".into()
            )
            .to_user_zh(),
            "配置文件体积超出安全上限，已拒绝读取"
        );
        assert_eq!(
            CoreError::Validation("path has no parent: /".into()).to_user_zh(),
            "配置文件路径无效，请检查后重试"
        );
        assert_eq!(
            CoreError::Validation("invalid filename: ..".into()).to_user_zh(),
            "配置文件路径无效，请检查后重试"
        );
        Ok(())
    }
}
