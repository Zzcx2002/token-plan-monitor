#![forbid(unsafe_code)]

//! Cryptographic request signers for Volcengine OpenAPI SigV4 (HMAC-SHA256)
//! and Alibaba Cloud Bailian OpenAPI V3 (ACS3-HMAC-SHA256).
//!
//! Deliberately keeps the two protocols separate: header ordering, canonicalization,
//! and key derivation differ (Volcengine derives `k_date/k_region/k_service/k_signing`
//! without an AWS prefix; Aliyun signs directly with `ACS3-HMAC-SHA256`, NEVER legacy POP SHA-1).

use std::collections::BTreeMap;
use std::fmt::Write as _;

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::providers::models::{ProviderErrorDetail, ProviderResult};

/// SHA-256 hex digest of an empty byte slice.
pub const EMPTY_BODY_SHA256: &str =
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

// --- Volcengine SigV4 constants ---
pub const VOLCENGINE_OPENAPI_HOST: &str = "open.volcengineapi.com";
pub const VOLCENGINE_API_VERSION: &str = "2024-01-01";
pub const VOLCENGINE_SERVICE: &str = "ark";
pub const VOLCENGINE_CONTENT_TYPE: &str = "application/json; charset=utf-8";
pub const VOLCENGINE_SIGNED_HEADERS: &str = "host;x-date;x-content-sha256;content-type";

// --- Alibaba Cloud ACS3-HMAC-SHA256 constants ---
pub const ALIYUN_ACS3_ALGORITHM: &str = "ACS3-HMAC-SHA256";
pub const ALIYUN_CONTENT_TYPE: &str = "application/json";
pub const ALIYUN_TOKEN_ACTION: &str = "GenerateCLIAccessToken";
pub const ALIYUN_TOKEN_API_VERSION: &str = "2026-02-10";
pub const ALIYUN_TOKEN_PATH: &str = "/modelstudio/cli/generateAccessToken";
pub const ALIYUN_CONSOLE_GATEWAY_PATH: &str = "/cli/api.json";
pub const ALIYUN_CONSOLE_GATEWAY_PRODUCT: &str = "sfm_bailian";
pub const ALIYUN_BSS_HOST: &str = "business.aliyuncs.com";
pub const ALIYUN_BSS_API_VERSION: &str = "2017-12-14";
pub const ALIYUN_OFFICIAL_HOSTS: &[&str] = &[
    "modelstudio.cn-beijing.aliyuncs.com",
    "bailian-cs.console.aliyun.com",
    "business.aliyuncs.com",
];

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SignedRequest {
    pub method: String,
    pub url: String,
    pub headers: BTreeMap<String, String>,
    pub body: Vec<u8>,
}

/// Lowercase hex SHA-256 digest.
pub fn sha256_hex(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    hex_lower(&digest)
}

/// RFC 2104 HMAC-SHA256 returning the raw 32-byte MAC.
pub fn hmac_sha256(key: &[u8], data: &[u8]) -> [u8; 32] {
    const BLOCK_SIZE: usize = 64;
    let mut k_block = [0u8; BLOCK_SIZE];
    if key.len() > BLOCK_SIZE {
        let hashed = Sha256::digest(key);
        k_block[..32].copy_from_slice(&hashed);
    } else {
        k_block[..key.len()].copy_from_slice(key);
    }

    let mut ipad = [0x36u8; BLOCK_SIZE];
    let mut opad = [0x5cu8; BLOCK_SIZE];
    for i in 0..BLOCK_SIZE {
        ipad[i] ^= k_block[i];
        opad[i] ^= k_block[i];
    }

    let mut inner = Sha256::new();
    inner.update(ipad);
    inner.update(data);
    let inner_hash = inner.finalize();

    let mut outer = Sha256::new();
    outer.update(opad);
    outer.update(inner_hash);
    let outer_hash = outer.finalize();

    let mut out = [0u8; 32];
    out.copy_from_slice(&outer_hash);
    out
}

pub fn hex_lower(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        let _ = write!(&mut out, "{b:02x}");
    }
    out
}

/// RFC 3986 strict URI encoding matching Python `urllib.parse.quote(v, safe="-_.~")`
/// and `urllib.parse.quote(v, safe="")` (both preserve `A-Za-z0-9-_.~`).
pub fn rfc3986_encode(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for byte in value.as_bytes() {
        let unreserved = byte.is_ascii_alphanumeric() || matches!(*byte, b'-' | b'_' | b'.' | b'~');
        if unreserved {
            out.push(*byte as char);
        } else {
            let _ = write!(&mut out, "%{byte:02X}");
        }
    }
    out
}

/// Canonical query string for Volcengine OpenAPI SigV4.
pub fn volcengine_canonical_query(
    action: &str,
    region: &str,
    version: &str,
    extra_query: Option<&BTreeMap<String, String>>,
) -> String {
    let mut items = BTreeMap::new();
    items.insert("Action".to_string(), action.to_string());
    items.insert("Region".to_string(), region.to_string());
    items.insert("Version".to_string(), version.to_string());
    if let Some(extra) = extra_query {
        for (k, v) in extra {
            if !v.is_empty() {
                items.insert(k.clone(), v.clone());
            }
        }
    }
    items
        .iter()
        .map(|(k, v)| format!("{}={}", rfc3986_encode(k), rfc3986_encode(v)))
        .collect::<Vec<_>>()
        .join("&")
}

/// Sign a Volcengine OpenAPI V4 HMAC-SHA256 request (exact parity with `volcengine_signer.py`).
#[allow(clippy::too_many_arguments)]
pub fn sign_volcengine_request(
    access_key_id: &str,
    secret_access_key: &str,
    action: &str,
    region: &str,
    now: DateTime<Utc>,
    service: &str,
    version: &str,
    body: &[u8],
    extra_query: Option<&BTreeMap<String, String>>,
) -> ProviderResult<SignedRequest> {
    if access_key_id.trim().is_empty() || secret_access_key.trim().is_empty() {
        return Err(ProviderErrorDetail::configuration("火山方舟 AK/SK 未配置"));
    }
    if action.trim().is_empty() || region.trim().is_empty() {
        return Err(ProviderErrorDetail::configuration(
            "OpenAPI Action 和 Region 不能为空",
        ));
    }

    let query = volcengine_canonical_query(action, region, version, extra_query);
    let x_date = now.format("%Y%m%dT%H%M%SZ").to_string();
    let short_date = now.format("%Y%m%d").to_string();
    let content_hash = sha256_hex(body);

    let canonical_headers = format!(
        "host:{VOLCENGINE_OPENAPI_HOST}\n\
         x-date:{x_date}\n\
         x-content-sha256:{content_hash}\n\
         content-type:{VOLCENGINE_CONTENT_TYPE}\n"
    );
    let canonical_request = format!(
        "POST\n/\n{query}\n{canonical_headers}\n{VOLCENGINE_SIGNED_HEADERS}\n{content_hash}"
    );
    let credential_scope = format!("{short_date}/{region}/{service}/request");
    let string_to_sign = format!(
        "HMAC-SHA256\n{x_date}\n{credential_scope}\n{}",
        sha256_hex(canonical_request.as_bytes())
    );

    let k_date = hmac_sha256(secret_access_key.as_bytes(), short_date.as_bytes());
    let k_region = hmac_sha256(&k_date, region.as_bytes());
    let k_service = hmac_sha256(&k_region, service.as_bytes());
    let k_signing = hmac_sha256(&k_service, b"request");
    let signature = hex_lower(&hmac_sha256(&k_signing, string_to_sign.as_bytes()));

    let authorization = format!(
        "HMAC-SHA256 Credential={access_key_id}/{credential_scope}, \
         SignedHeaders={VOLCENGINE_SIGNED_HEADERS}, Signature={signature}"
    );
    let mut headers = BTreeMap::new();
    headers.insert("Host".to_string(), VOLCENGINE_OPENAPI_HOST.to_string());
    headers.insert("X-Date".to_string(), x_date);
    headers.insert("X-Content-Sha256".to_string(), content_hash);
    headers.insert(
        "Content-Type".to_string(),
        VOLCENGINE_CONTENT_TYPE.to_string(),
    );
    headers.insert("Authorization".to_string(), authorization);

    Ok(SignedRequest {
        method: "POST".to_string(),
        url: format!("https://{VOLCENGINE_OPENAPI_HOST}/?{query}"),
        headers,
        body: body.to_vec(),
    })
}

/// Canonical query string for Alibaba Cloud ACS3-HMAC-SHA256.
pub fn aliyun_canonical_query(params: Option<&BTreeMap<String, String>>) -> String {
    let Some(map) = params else {
        return String::new();
    };
    map.iter()
        .filter(|(_, v)| !v.is_empty())
        .map(|(k, v)| format!("{}={}", rfc3986_encode(k), rfc3986_encode(v)))
        .collect::<Vec<_>>()
        .join("&")
}

/// Sign an Alibaba Cloud OpenAPI V3 (`ACS3-HMAC-SHA256`) request
/// (exact parity with `aliyun_signer.py`).
#[allow(clippy::too_many_arguments)]
pub fn sign_aliyun_acs3_request(
    access_key_id: &str,
    secret_access_key: &str,
    host: &str,
    path: &str,
    action: &str,
    version: &str,
    body: &[u8],
    query: &str,
    method: &str,
    security_token: Option<&str>,
    now: DateTime<Utc>,
    nonce: &str,
) -> ProviderResult<SignedRequest> {
    if access_key_id.trim().is_empty() || secret_access_key.trim().is_empty() {
        return Err(ProviderErrorDetail::configuration(
            "阿里云百炼 AK/SK 未配置",
        ));
    }
    for (name, val) in [
        ("host", host),
        ("path", path),
        ("action", action),
        ("version", version),
    ] {
        if val.trim().is_empty() {
            return Err(ProviderErrorDetail::configuration(format!(
                "OpenAPI {name} 不能为空"
            )));
        }
    }

    let x_acs_date = now.format("%Y-%m-%dT%H:%M:%SZ").to_string();
    let content_hash = sha256_hex(body);

    let mut headers = BTreeMap::new();
    headers.insert("host".to_string(), host.to_string());
    headers.insert("content-type".to_string(), ALIYUN_CONTENT_TYPE.to_string());
    headers.insert("x-acs-action".to_string(), action.to_string());
    headers.insert("x-acs-version".to_string(), version.to_string());
    headers.insert("x-acs-date".to_string(), x_acs_date);
    headers.insert("x-acs-signature-nonce".to_string(), nonce.to_string());
    headers.insert("x-acs-content-sha256".to_string(), content_hash.clone());
    if let Some(tok) = security_token.filter(|s| !s.is_empty()) {
        headers.insert("x-acs-security-token".to_string(), tok.to_string());
    }

    let signed_headers = headers.keys().cloned().collect::<Vec<_>>().join(";");
    let mut canonical_headers = String::new();
    for (k, v) in &headers {
        let _ = writeln!(&mut canonical_headers, "{k}:{v}");
    }
    let canonical_request =
        format!("{method}\n{path}\n{query}\n{canonical_headers}\n{signed_headers}\n{content_hash}");
    let string_to_sign = format!(
        "{ALIYUN_ACS3_ALGORITHM}\n{}",
        sha256_hex(canonical_request.as_bytes())
    );
    let signature = hex_lower(&hmac_sha256(
        secret_access_key.as_bytes(),
        string_to_sign.as_bytes(),
    ));

    headers.insert(
        "authorization".to_string(),
        format!(
            "{ALIYUN_ACS3_ALGORITHM} Credential={access_key_id},\
             SignedHeaders={signed_headers},Signature={signature}"
        ),
    );
    let url = if query.is_empty() {
        format!("https://{host}{path}")
    } else {
        format!("https://{host}{path}?{query}")
    };

    Ok(SignedRequest {
        method: method.to_string(),
        url,
        headers,
        body: body.to_vec(),
    })
}

pub fn model_studio_host(region: &str) -> ProviderResult<&'static str> {
    match region {
        "cn-beijing" => Ok("modelstudio.cn-beijing.aliyuncs.com"),
        other => Err(ProviderErrorDetail::configuration(format!(
            "阿里云百炼不支持 {other} 地域"
        ))),
    }
}

pub fn console_gateway(region: &str) -> ProviderResult<(&'static str, String)> {
    match region {
        "cn-beijing" => Ok((
            "BroadScopeAspnGateway",
            format!("https://bailian-cs.console.aliyun.com{ALIYUN_CONSOLE_GATEWAY_PATH}"),
        )),
        other => Err(ProviderErrorDetail::configuration(format!(
            "阿里云百炼不支持 {other} 地域"
        ))),
    }
}
