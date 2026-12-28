#![forbid(unsafe_code)]

//! URL splitting/validation helpers with exact parity to Python `urllib.parse.urlsplit`
//! and `core/claude_code.py` / `core/codex_cli.py` host recognition.

use std::path::{Path, PathBuf};

use crate::error::{CoreError, CoreResult};
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const MIMO_TOKEN_PLAN_HOSTS: &[&str] = &[
    "token-plan-cn.xiaomimimo.com",
    "token-plan-sgp.xiaomimimo.com",
    "token-plan-ams.xiaomimimo.com",
];

pub const VOLCENGINE_OPENAPI_EXACT_HOST: &str = "open.volcengineapi.com";
pub const BAILIAN_TOKEN_INTL_EXACT_HOST: &str = "token-plan.maas.qianwenaiapi.com";
pub const BAILIAN_CODING_HOSTS: &[&str] = &[
    "coding.dashscope.aliyuncs.com",
    "coding-intl.dashscope.aliyuncs.com",
];
pub const DEEPSEEK_OFFICIAL_HOST: &str = "api.deepseek.com";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UrlParts {
    pub scheme: String,
    pub netloc: String,
    pub hostname: Option<String>,
    pub port: Option<u16>,
    pub has_userinfo: bool,
    pub path: String,
    pub query: String,
    pub fragment: String,
}

/// Split a URL mirroring Python's `urllib.parse.urlsplit` (including validating port).
pub fn split_url(raw: &str) -> Result<UrlParts, String> {
    let (scheme, rest) = match raw.find("://") {
        Some(idx) => {
            let s = &raw[..idx];
            if s.is_empty()
                || !s
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'+' | b'-' | b'.'))
            {
                return Err("invalid URL scheme".to_string());
            }
            (s.to_ascii_lowercase(), &raw[idx + 3..])
        }
        None => return Err("URL missing scheme".to_string()),
    };

    let (before_frag, fragment) = match rest.find('#') {
        Some(idx) => (&rest[..idx], rest[idx + 1..].to_string()),
        None => (rest, String::new()),
    };
    let (before_query, query) = match before_frag.find('?') {
        Some(idx) => (&before_frag[..idx], before_frag[idx + 1..].to_string()),
        None => (before_frag, String::new()),
    };
    let (netloc, path) = match before_query.find('/') {
        Some(idx) => (&before_query[..idx], before_query[idx..].to_string()),
        None => (before_query, String::new()),
    };

    let has_userinfo = netloc.contains('@');
    let hostport = match netloc.rsplit_once('@') {
        Some((_, hp)) => hp,
        None => netloc,
    };

    let (hostname, port) = if hostport.is_empty() {
        (None, None)
    } else if let Some(after_open) = hostport.strip_prefix('[') {
        let Some(close_idx) = after_open.find(']') else {
            return Err("unclosed IPv6 literal".to_string());
        };
        let host = after_open[..close_idx].to_ascii_lowercase();
        let tail = &after_open[close_idx + 1..];
        let port = if tail.is_empty() {
            None
        } else if let Some(p_str) = tail.strip_prefix(':') {
            if p_str.is_empty() {
                None
            } else {
                Some(parse_u16_port(p_str)?)
            }
        } else {
            return Err("invalid IPv6 port".to_string());
        };
        (if host.is_empty() { None } else { Some(host) }, port)
    } else if let Some((h, p_str)) = hostport.rsplit_once(':') {
        if h.contains(':') {
            return Err("invalid unbracketed IPv6".to_string());
        }
        let port = if p_str.is_empty() {
            None
        } else {
            Some(parse_u16_port(p_str)?)
        };
        let host = h.to_ascii_lowercase();
        (if host.is_empty() { None } else { Some(host) }, port)
    } else {
        (Some(hostport.to_ascii_lowercase()), None)
    };

    Ok(UrlParts {
        scheme,
        netloc: netloc.to_string(),
        hostname,
        port,
        has_userinfo,
        path,
        query,
        fragment,
    })
}

fn parse_u16_port(raw: &str) -> Result<u16, String> {
    if !raw.bytes().all(|b| b.is_ascii_digit()) {
        return Err(format!("invalid port: {raw}"));
    }
    raw.parse::<u16>()
        .map_err(|_| format!("port out of range: {raw}"))
}

pub fn unsplit_url(scheme: &str, netloc: &str, path: &str, query: &str, fragment: &str) -> String {
    let mut out = format!("{scheme}://{netloc}{path}");
    if !query.is_empty() {
        out.push('?');
        out.push_str(query);
    }
    if !fragment.is_empty() {
        out.push('#');
        out.push_str(fragment);
    }
    out
}

/// Transport checks matching `core/claude_code.py::url_transport_error`.
pub fn url_transport_error(parsed: &UrlParts) -> Option<&'static str> {
    let host = parsed.hostname.as_deref().unwrap_or("");
    let is_local_http =
        parsed.scheme == "http" && matches!(host, "localhost" | "127.0.0.1" | "::1");
    if parsed.scheme != "https" && !is_local_http {
        return Some("Base URL 必须使用 https（本机调试可用 http://localhost）");
    }
    if parsed.has_userinfo {
        return Some("Base URL 不能包含用户名或密码（形如 https://user:pass@host）");
    }
    None
}

/// Validate and split an HTTPS (or localhost HTTP) Base URL
/// (exact parity with `core/claude_code.py::parse_validated_base_url`).
pub fn parse_validated_base_url(raw: &str) -> CoreResult<(String, UrlParts)> {
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return Err(CoreError::Validation("Base URL 不能为空".to_string()));
    }
    if trimmed
        .chars()
        .any(|ch| ch.is_whitespace() || (ch as u32) < 32 || (ch as u32) == 127)
    {
        return Err(CoreError::Validation(
            "Base URL 不能包含空格或控制字符".to_string(),
        ));
    }
    let parsed = split_url(trimmed)
        .map_err(|_| CoreError::Validation("Base URL 格式或端口无效".to_string()))?;
    if let Some(err) = url_transport_error(&parsed) {
        return Err(CoreError::Validation(err.to_string()));
    }
    if !parsed.query.is_empty()
        || !parsed.fragment.is_empty()
        || trimmed.contains('?')
        || trimmed.contains('#')
    {
        return Err(CoreError::Validation(
            "Base URL 不能包含查询参数或锚点".to_string(),
        ));
    }
    if parsed.hostname.as_deref().unwrap_or("").is_empty() {
        return Err(CoreError::Validation("Base URL 缺少主机名".to_string()));
    }
    Ok((trimmed.to_string(), parsed))
}

pub fn provider_for_base_url(base_url: &str) -> Option<&'static str> {
    let parsed = split_url(base_url).ok()?;
    let host = parsed.hostname.as_deref()?;
    if host.is_empty() {
        return None;
    }
    if host.ends_with(".volces.com")
        && (host.starts_with("ark.") || host == "ark.cn-beijing.volces.com")
    {
        return Some(PROVIDER_VOLCENGINE);
    }
    if (host.ends_with(".aliyuncs.com") || host.ends_with(".qianwenaiapi.com"))
        && (host.starts_with("token-plan.")
            || host.starts_with("dashscope.")
            || host.starts_with("dashscope-")
            || host.starts_with("coding.")
            || host.starts_with("coding-")
            || host.contains(".dashscope.")
            || host.contains(".maas."))
    {
        return Some(PROVIDER_BAILIAN);
    }
    if MIMO_TOKEN_PLAN_HOSTS.contains(&host) {
        return Some(PROVIDER_XIAOMI_MIMO);
    }
    None
}

pub fn codex_provider_for_base_url(base_url: &str) -> Option<&'static str> {
    if let Some(p) = provider_for_base_url(base_url) {
        return Some(p);
    }
    let parsed = split_url(base_url).ok()?;
    if parsed.hostname.as_deref() == Some("api.xiaomimimo.com") {
        return Some(PROVIDER_XIAOMI_MIMO);
    }
    None
}

pub fn metered_proxy_anthropic_url(port: u16, account_id: &str) -> CoreResult<String> {
    if port < 1024 {
        return Err(CoreError::Validation("本地代理端口无效".to_string()));
    }
    let clean = account_id.trim();
    if clean.is_empty() {
        return Err(CoreError::Validation("按量账号 ID 不能为空".to_string()));
    }
    Ok(format!("http://127.0.0.1:{port}/p/{clean}/anthropic"))
}

pub fn metered_proxy_openai_url(port: u16, account_id: &str) -> CoreResult<String> {
    if port < 1024 {
        return Err(CoreError::Validation("本地代理端口无效".to_string()));
    }
    let clean = account_id.trim();
    if clean.is_empty() {
        return Err(CoreError::Validation("按量账号 ID 不能为空".to_string()));
    }
    Ok(format!("http://127.0.0.1:{port}/p/{clean}/v1"))
}

pub fn is_valid_env_key(s: &str) -> bool {
    let bytes = s.as_bytes();
    if bytes.is_empty() || bytes.len() > 64 {
        return false;
    }
    let first_ok = bytes[0].is_ascii_alphabetic() || bytes[0] == b'_';
    let rest_ok = bytes[1..]
        .iter()
        .all(|b| b.is_ascii_alphanumeric() || *b == b'_');
    first_ok && rest_ok
}

const OFFICIAL_HOOKUP_DOMAINS: &[&str] = &[
    "volces.com",
    "aliyuncs.com",
    "qianwenaiapi.com",
    "xiaomimimo.com",
    "anthropic.com",
    "openai.com",
];

pub fn is_official_hookup_host(parsed: &UrlParts) -> bool {
    let host = parsed
        .hostname
        .as_deref()
        .unwrap_or("")
        .trim_end_matches('.');
    if matches!(host, "localhost" | "127.0.0.1" | "::1") {
        return matches!(parsed.scheme.as_str(), "http" | "https");
    }
    parsed.scheme == "https"
        && OFFICIAL_HOOKUP_DOMAINS
            .iter()
            .any(|d| host == *d || host.ends_with(&format!(".{d}")))
}

/// Defense-in-depth guard: reject unverified non-official remote Base URLs in core writers.
pub fn require_verified_base_url(
    raw_base_url: &str,
    base_url_verified: bool,
    cli_label: &str,
) -> CoreResult<()> {
    if base_url_verified {
        return Ok(());
    }
    let (_, parsed) = parse_validated_base_url(raw_base_url)?;
    if is_official_hookup_host(&parsed) {
        return Ok(());
    }
    Err(CoreError::Validation(format!(
        "{cli_label} 拒绝写入未经确认的非官方 Base URL：{raw_base_url}"
    )))
}

/// Validate a cloud region label (e.g. `cn-beijing`, `ap-southeast-1`).
pub fn is_valid_cloud_region_label(region: &str) -> bool {
    let bytes = region.as_bytes();
    if !(4..=32).contains(&bytes.len()) {
        return false;
    }
    bytes[0].is_ascii_lowercase()
        && bytes[1].is_ascii_lowercase()
        && bytes[2] == b'-'
        && *bytes.last().unwrap_or(&b'-') != b'-'
        && bytes[3..]
            .iter()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || *b == b'-')
}

/// Normalize at most one trailing dot on a hostname, rejecting `..` / multi-dot suffixes.
pub(crate) fn normalize_single_trailing_dot(host: &str) -> Option<String> {
    let trimmed = host.trim();
    if trimmed.is_empty() || trimmed.ends_with("..") {
        return None;
    }
    let clean = trimmed.strip_suffix('.').unwrap_or(trimmed);
    if clean.is_empty() || clean.contains("..") {
        return None;
    }
    Some(clean.to_ascii_lowercase())
}

/// Return true only for exact `ark.<valid_region>.volces.com` hosts.
pub fn is_exact_volc_ark_host(host: &str) -> bool {
    let Some(clean) = normalize_single_trailing_dot(host) else {
        return false;
    };
    let mut parts = clean.split('.');
    match (
        parts.next(),
        parts.next(),
        parts.next(),
        parts.next(),
        parts.next(),
    ) {
        (Some("ark"), Some(region), Some("volces"), Some("com"), None) => {
            is_valid_cloud_region_label(region)
        }
        _ => false,
    }
}

/// Return true only for the two exact Bailian Coding Plan hosts.
pub fn is_exact_bailian_coding_host(host: &str) -> bool {
    let Some(clean) = normalize_single_trailing_dot(host) else {
        return false;
    };
    BAILIAN_CODING_HOSTS.contains(&clean.as_str())
}

/// Return true only for exact Bailian Token Plan hosts (CN region pattern or intl exact host).
pub fn is_exact_bailian_token_host(host: &str) -> bool {
    let Some(clean) = normalize_single_trailing_dot(host) else {
        return false;
    };
    if clean == BAILIAN_TOKEN_INTL_EXACT_HOST {
        return true;
    }
    let mut parts = clean.split('.');
    match (
        parts.next(),
        parts.next(),
        parts.next(),
        parts.next(),
        parts.next(),
        parts.next(),
    ) {
        (Some("token-plan"), Some(region), Some("maas"), Some("aliyuncs"), Some("com"), None) => {
            is_valid_cloud_region_label(region)
        }
        _ => false,
    }
}

/// Strict remote official host check (HTTPS, no userinfo, port 443/default, no wildcards).
pub fn is_exact_official_remote_host(parsed: &UrlParts) -> bool {
    if parsed.scheme != "https" || parsed.has_userinfo || !parsed.port.is_none_or(|p| p == 443) {
        return false;
    }
    let Some(host) = parsed
        .hostname
        .as_deref()
        .and_then(normalize_single_trailing_dot)
    else {
        return false;
    };
    host == VOLCENGINE_OPENAPI_EXACT_HOST
        || is_exact_volc_ark_host(&host)
        || is_exact_bailian_coding_host(&host)
        || is_exact_bailian_token_host(&host)
        || MIMO_TOKEN_PLAN_HOSTS.contains(&host.as_str())
        || host == DEEPSEEK_OFFICIAL_HOST
        || host == "api.anthropic.com"
        || host == "api.openai.com"
}

/// Expand a leading `~`, `~/`, or `~\` against `home`.
pub(crate) fn expand_tilde(raw: &str, home: &Path) -> PathBuf {
    if raw == "~" {
        home.to_path_buf()
    } else if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\")) {
        home.join(rest)
    } else {
        PathBuf::from(raw)
    }
}

pub(crate) fn non_empty_trimmed(opt: Option<&str>) -> Option<&str> {
    opt.map(str::trim).filter(|s| !s.is_empty())
}

pub(crate) fn validate_hookup_file_path(path: &Path, label: &str) -> CoreResult<()> {
    let raw = path.as_os_str().to_string_lossy();
    let missing = raw.is_empty()
        || raw.ends_with('/')
        || raw.ends_with('\\')
        || path
            .file_name()
            .and_then(|s| s.to_str())
            .is_none_or(|n| n.trim().is_empty());
    if missing {
        return Err(CoreError::Validation(format!("{label} 路径无效")));
    }
    crate::atomic_io::guard_safe_config_path(path)?;
    if std::fs::symlink_metadata(path).is_ok_and(|m| m.is_dir()) {
        return Err(CoreError::Validation(format!("{label} 路径不能是目录")));
    }
    Ok(())
}

pub(crate) fn validate_hookup_api_key(raw: &str) -> CoreResult<String> {
    let k = raw.trim();
    if k.is_empty() {
        return Err(CoreError::Validation("API Key 不能为空".into()));
    }
    if raw.contains(['\r', '\n']) || k.bytes().any(|b| !(33..=126).contains(&b)) {
        return Err(CoreError::Validation(
            "API Key 包含空白、换行或非 ASCII 非法字符".into(),
        ));
    }
    Ok(k.to_string())
}

pub(crate) fn validate_managed_provider_id(pid: &str, prefix: &str, label: &str) -> CoreResult<()> {
    let ok = !pid.is_empty()
        && pid.len() <= 64
        && !pid.starts_with("account:")
        && pid.starts_with(prefix)
        && pid
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.'));
    if !ok {
        return Err(CoreError::Validation(format!(
            "无效的 {label} 服务商标识：{pid}"
        )));
    }
    Ok(())
}

pub(crate) fn read_hookup_utf8_cas(
    path: &Path,
    label: &str,
    expected: Option<&str>,
) -> CoreResult<(Option<Vec<u8>>, String, String)> {
    validate_hookup_file_path(path, label)?;
    if !path.exists() {
        if expected.is_some_and(|e| !e.is_empty()) {
            return Err(CoreError::Validation(format!(
                "{label} 刚刚被其他程序修改，请重新确认后再操作"
            )));
        }
        return Ok((None, String::new(), String::new()));
    }
    let raw = crate::atomic_io::read_file_bounded(path, crate::atomic_io::MAX_CONFIG_FILE_BYTES)?;
    let text = std::str::from_utf8(&raw)
        .map_err(|_| CoreError::Validation(format!("{label} 不是有效 UTF-8 文本")))?
        .strip_prefix('\u{feff}')
        .map(ToString::to_string)
        .unwrap_or_else(|| String::from_utf8_lossy(&raw).into_owned());
    let digest = crate::providers::signing::sha256_hex(&raw);
    if expected.is_some_and(|e| e != digest) {
        return Err(CoreError::Validation(format!(
            "{label} 刚刚被其他程序修改，请重新确认后再操作"
        )));
    }
    Ok((Some(raw), text, digest))
}
