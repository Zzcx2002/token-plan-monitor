#![forbid(unsafe_code)]

//! Non-blocking single-shot draft connectivity probe for Settings Page 1 (`P0-7`/`B-07`/`B-08`).
//!
//! Security invariants:
//! - Rejects non-HTTPS, userinfo, loopback/private/link-local/metadata IPs, and disallowed hosts.
//! - Redacts all credential material from `Debug`, `Ok`, and `Err` messages.
//! - Relies on bounded HTTP timeouts (`WinHttpTransport` `5s`/`10s`; custom MiMo `4s`/`6s`) and monotonic generation checks.

use std::collections::HashSet;
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};
use std::thread;

use chrono::{DateTime, Utc};
use serde_json::Value;
use tpm_core::http::{HttpRequest, HttpTransport};
use tpm_core::providers::antigravity::AntigravityClient;
use tpm_core::providers::bailian_client::BailianClient;
use tpm_core::providers::codex::{CodexClient, CodexRpcSource};
use tpm_core::providers::mimo::XiaomiMiMoClient;
use tpm_core::providers::models::{Credentials, ProviderErrorDetail, ProviderResult};
use tpm_core::providers::volcengine::VolcengineClient;
use tpm_core::sys_win::process_spi::SpiProcessSampler;
use tpm_core::sys_win::winhttp::WinHttpTransport;
use tpm_core::vault::slots::guard_mimo_plan_key;
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

use crate::collector_live::{SliceAntigravityDiscovery, ANTIGRAVITY_EXES};
use crate::main_window::settings::security::{normalize_plan_scope, validate_plan_base_url};
use crate::main_window::settings::SettingsState;
use crate::win32_sys::tray_sys::post_wake_key;

/// Snapshot of draft/saved account inputs sent to the background connectivity thread.
#[derive(Clone, PartialEq, Eq)]
pub struct ConnectivityProbeRequest {
    pub provider: String,
    pub region: String,
    pub plan_scope: String,
    pub base_url: String,
    pub saved_account_id: Option<String>,
    pub draft_ak: String,
    pub draft_sk: String,
}

impl std::fmt::Debug for ConnectivityProbeRequest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("ConnectivityProbeRequest")
            .field("provider", &self.provider)
            .field("region", &self.region)
            .field("plan_scope", &self.plan_scope)
            .field("base_url", &self.base_url)
            .field("saved_account_id", &self.saved_account_id)
            .field("draft_ak", &"<redacted>")
            .field("draft_sk", &"<redacted>")
            .finish()
    }
}

/// Thread-safe monotonic mailbox for plan connectivity probe outcomes.
#[derive(Default)]
pub struct ConnectivityMailbox {
    entry: Mutex<Option<(u64, Result<String, String>)>>,
}

impl ConnectivityMailbox {
    pub fn push(&self, gen: u64, res: Result<String, String>) {
        if let Ok(mut g) = self.entry.lock() {
            if g.as_ref().is_none_or(|(prev, _)| gen >= *prev) {
                *g = Some((gen, res));
            }
        }
    }

    pub fn take(&self) -> Option<(u64, Result<String, String>)> {
        self.entry.lock().ok().and_then(|mut g| g.take())
    }

    pub fn has_pending(&self) -> bool {
        self.entry.lock().ok().is_some_and(|g| g.is_some())
    }
}

static GLOBAL_CONNECTIVITY_MAILBOX: OnceLock<ConnectivityMailbox> = OnceLock::new();

pub fn global_connectivity_mailbox() -> &'static ConnectivityMailbox {
    GLOBAL_CONNECTIVITY_MAILBOX.get_or_init(ConnectivityMailbox::default)
}

/// Scrub exact secrets and token-shaped substrings, and bound message length cleanly.
pub fn sanitize_connectivity_feedback(raw: &str, secrets: &[&str]) -> String {
    let mut s = raw.replace(['\r', '\n'], " ");
    for secret in secrets {
        let trimmed = secret.trim();
        if trimmed.len() >= 4 {
            s = s.replace(trimmed, "[REDACTED]");
        }
    }
    for prefix in ["sk-", "tp-", "ttp-", "AKLT", "LTAI"] {
        s = redact_prefixed_tokens(&s, prefix);
    }
    let mut out = String::new();
    for (i, ch) in s.chars().enumerate() {
        if i >= 139 {
            out.push('…');
            break;
        }
        out.push(ch);
    }
    out
}

fn redact_prefixed_tokens(input: &str, prefix: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut rest = input;
    while let Some(idx) = rest.find(prefix) {
        out.push_str(&rest[..idx]);
        let after = &rest[idx + prefix.len()..];
        let tok_len = after
            .bytes()
            .take_while(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
            .count();
        if tok_len >= 6 {
            out.push_str("[REDACTED]");
            rest = &after[tok_len..];
        } else {
            out.push_str(prefix);
            rest = after;
        }
    }
    out.push_str(rest);
    out
}

struct CodexSessionOnlyRpc;

impl CodexRpcSource for CodexSessionOnlyRpc {
    fn read_rate_limits(&self) -> ProviderResult<Value> {
        Err(ProviderErrorDetail::transient(
            "codex app-server rpc disabled in connectivity probe",
            None,
        ))
    }
}

fn mimo_region_from_url(url: &str) -> Option<&'static str> {
    let parsed = tpm_core::hookup::url_util::split_url(url).ok()?;
    match parsed.hostname.as_deref()? {
        "token-plan-cn.xiaomimimo.com" => Some("cn"),
        "token-plan-sgp.xiaomimimo.com" => Some("sgp"),
        "token-plan-ams.xiaomimimo.com" => Some("ams"),
        _ => None,
    }
}

fn resolve_creds_for_probe<F>(
    req: &ConnectivityProbeRequest,
    load_vault: F,
) -> Result<Credentials, String>
where
    F: FnOnce(&str, &str) -> Result<Option<Credentials>, String>,
{
    let ak = req.draft_ak.trim();
    let sk = req.draft_sk.trim();
    match req.provider.as_str() {
        "volcengine" | "bailian" => {
            if ak.is_empty() && !sk.is_empty() {
                return Err("填写 Secret Access Key 时必须同时填写 Access Key ID".to_string());
            }
            if !ak.is_empty() && sk.is_empty() {
                return Err("填写 Access Key ID 时必须同时填写 Secret Access Key".to_string());
            }
            if !ak.is_empty() {
                return Credentials::new(ak, sk).map_err(|e| e.to_string());
            }
        }
        "xiaomi_mimo" => {
            if !ak.is_empty() {
                guard_mimo_plan_key(ak).map_err(|e| e.to_string())?;
                return Credentials::new("token_plan", ak).map_err(|e| e.to_string());
            }
        }
        _ => return Err("暂不支持测试该服务商连通性".to_string()),
    }
    let Some(id) = req.saved_account_id.as_deref() else {
        return Err("请先填写凭据再测试连通性。".to_string());
    };
    load_vault(&req.provider, id)?
        .ok_or_else(|| "未在 Windows 凭据管理器中找到已保存凭据，请重新填写。".to_string())
}

#[inline(never)]
fn probe_ok_msg(prefix: &str, snaps: &[tpm_core::providers::UsageSnapshot]) -> String {
    let n: usize = snaps.iter().map(|s| s.windows.len()).sum();
    let mut s = String::from(prefix);
    crate::render::layout_kit::push_u64_dec(&mut s, n as u64);
    s.push_str(" 个配额窗口）");
    s
}

#[inline(never)]
fn probe_err_msg(e: impl std::fmt::Display) -> String {
    crate::render::layout_kit::concat2("连通性测试失败：", &e.to_string())
}

/// Execute one bounded connectivity probe against draft or Vault credentials (`P0-7`/`B-07`/`B-08`).
#[inline(never)]
pub fn probe_plan_connectivity_via_transport<T, F>(
    req: &ConnectivityProbeRequest,
    transport: T,
    load_vault: F,
    now: DateTime<Utc>,
) -> Result<String, String>
where
    T: HttpTransport,
    F: FnOnce(&str, &str) -> Result<Option<Credentials>, String>,
{
    let mut vault_opt = Some(load_vault);
    let dyn_t = crate::collector_live::DynHttpTransport {
        inner: &transport,
        base: None,
    };
    probe_plan_connectivity_dyn(
        req,
        dyn_t,
        &mut |prov, id| match vault_opt.take() {
            Some(f) => f(prov, id),
            None => Err("duplicate vault lookup".to_string()),
        },
        now,
    )
}

type LoadVaultFn<'a> = &'a mut dyn FnMut(&str, &str) -> Result<Option<Credentials>, String>;

#[inline(never)]
fn probe_plan_connectivity_dyn(
    req: &ConnectivityProbeRequest,
    transport: crate::collector_live::DynHttpTransport<'_>,
    load_vault: LoadVaultFn<'_>,
    now: DateTime<Utc>,
) -> Result<String, String> {
    let validated_url = validate_plan_base_url(&req.provider, &req.base_url)?;
    let scope = normalize_plan_scope(&req.provider, &req.plan_scope)?;
    let mut loaded_ak = String::new();
    let mut loaded_sk = String::new();
    let result = match req.provider.as_str() {
        "antigravity" => {
            let mut spi = SpiProcessSampler::new();
            let targets: HashSet<String> =
                ANTIGRAVITY_EXES.iter().map(|s| (*s).to_string()).collect();
            let rows = spi
                .poll(&targets, Some(std::process::id()))
                .unwrap_or_default();
            AntigravityClient::new(transport, SliceAntigravityDiscovery(&rows))
                .query(now)
                .map(|_| "连通性正常：Antigravity 本地服务在线".to_string())
                .map_err(|_| "连通性测试失败：未检测到运行中的 Antigravity 本地服务".to_string())
        }
        "codex" => {
            let sessions_root = std::env::var_os("CODEX_HOME")
                .map(PathBuf::from)
                .or_else(|| {
                    std::env::var_os("USERPROFILE").map(|h| PathBuf::from(h).join(".codex"))
                })
                .map(|base| base.join("sessions"));
            CodexClient::new(CodexSessionOnlyRpc, sessions_root)
                .query(now)
                .map(|_| "连通性正常：Codex 本地会话用量可读".to_string())
                .map_err(|_| "连通性测试失败：未检测到 Codex 本地会话用量日志".to_string())
        }
        "volcengine" => {
            let creds = resolve_creds_for_probe(req, load_vault)?;
            loaded_ak = creds.access_key_id.clone();
            loaded_sk = creds.secret_access_key.clone();
            VolcengineClient::new(&req.region, creds, transport)
                .query_all(scope, true, now)
                .map(|snaps| probe_ok_msg("连通性正常：火山方舟（已获取 ", &snaps))
                .map_err(probe_err_msg)
        }
        "bailian" => {
            let creds = resolve_creds_for_probe(req, load_vault)?;
            loaded_ak = creds.access_key_id.clone();
            loaded_sk = creds.secret_access_key.clone();
            BailianClient::new(&req.region, creds, transport)
                .query_all(scope, true, now)
                .map(|snaps| probe_ok_msg("连通性正常：阿里云百炼（已获取 ", &snaps))
                .map_err(probe_err_msg)
        }
        "xiaomi_mimo" => {
            let creds = resolve_creds_for_probe(req, load_vault)?;
            loaded_ak = creds.access_key_id.clone();
            loaded_sk = creds.secret_access_key.clone();
            if let Some(ref url) = validated_url {
                if let Some(region) = mimo_region_from_url(url) {
                    XiaomiMiMoClient::new(region, Some(creds), transport)
                        .query_all(scope, now)
                        .map(|snaps| probe_ok_msg("连通性正常：小米 MiMo（已获取 ", &snaps))
                        .map_err(probe_err_msg)
                } else {
                    probe_custom_mimo_https(url, &creds.secret_access_key, transport.inner)
                }
            } else {
                XiaomiMiMoClient::new(&req.region, Some(creds), transport)
                    .query_all(scope, now)
                    .map(|snaps| probe_ok_msg("连通性正常：小米 MiMo（已获取 ", &snaps))
                    .map_err(probe_err_msg)
            }
        }
        _ => Err("暂不支持测试该服务商连通性".to_string()),
    };
    let secrets = [
        req.draft_ak.as_str(),
        req.draft_sk.as_str(),
        loaded_ak.as_str(),
        loaded_sk.as_str(),
    ];
    match result {
        Ok(msg) => Ok(sanitize_connectivity_feedback(&msg, &secrets)),
        Err(msg) => Err(sanitize_connectivity_feedback(&msg, &secrets)),
    }
}

#[inline(never)]
fn probe_custom_mimo_https(
    url: &str,
    api_key: &str,
    transport: &dyn HttpTransport,
) -> Result<String, String> {
    let req = HttpRequest::get(url)
        .with_header("Accept", "application/json")
        .with_header(
            "Authorization",
            crate::render::layout_kit::concat2("Bearer ", api_key.trim()),
        )
        .with_timeouts(4_000, 6_000)
        .with_max_response_bytes(64 * 1024);
    let resp = transport.send(&req).map_err(probe_err_msg)?;
    if (200..300).contains(&resp.status) {
        Ok("连通性正常：自定义端点响应成功".to_string())
    } else {
        let mut msg = String::from("连通性测试失败：接口返回 HTTP ");
        crate::render::layout_kit::push_u64_dec(&mut msg, u64::from(resp.status));
        Err(msg)
    }
}

/// Apply a connectivity outcome only if its generation matches the active form state.
pub fn apply_connectivity_result(
    st: &mut SettingsState,
    gen: u64,
    res: Result<String, String>,
) -> bool {
    if gen != st.acc_connectivity_gen {
        return false;
    }
    match res {
        Ok(msg) => st.status_feedback = Some((msg, false)),
        Err(msg) => st.status_feedback = Some((msg, true)),
    }
    true
}

/// Drain the global connectivity mailbox into `SettingsState` (safe seam for `app_dispatch.rs`).
pub fn drain_connectivity_results(st: &mut SettingsState) -> bool {
    if let Some((gen, res)) = global_connectivity_mailbox().take() {
        apply_connectivity_result(st, gen, res)
    } else {
        false
    }
}

/// Spawn a non-blocking single-shot connectivity probe thread posting `WM_APP_WAKE` on finish.
pub fn spawn_connectivity_test_async(
    gen: u64,
    req: ConnectivityProbeRequest,
    wake_hwnd_key: usize,
) {
    if wake_hwnd_key == 0 {
        return;
    }
    let _ = thread::Builder::new()
        .name("tpm-conn-test".to_string())
        .spawn(move || {
            let transport = WinHttpTransport::new();
            let res = probe_plan_connectivity_via_transport(
                &req,
                transport,
                |prov, id| {
                    let vault = CredentialVault::new(WinVaultKeyring::production());
                    match vault.load_plan_credentials(prov, Some(id)) {
                        Ok(Some(c)) => Credentials::new(&c.access_key_id, &c.secret_access_key)
                            .map(Some)
                            .map_err(|e| e.to_string()),
                        Ok(None) => Ok(None),
                        Err(e) => Err(e.to_string()),
                    }
                },
                Utc::now(),
            );
            global_connectivity_mailbox().push(gen, res);
            let _ = post_wake_key(wake_hwnd_key);
        });
}
