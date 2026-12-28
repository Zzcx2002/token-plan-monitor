#![forbid(unsafe_code)]

//! Direct provider endpoint presets, official domain allowlist, MiMo `tp-` key
//! guard, and metered proxy fill rules (parity with `core/hookup_presets.py`).

use std::collections::{HashMap, HashSet};

use serde::{Deserialize, Serialize};

use crate::error::{CoreError, CoreResult};
use crate::hookup::targets::{get_hookup_target, GENERIC_HOOKUP_TARGET_IDS};
use crate::hookup::url_util::{
    metered_proxy_anthropic_url, metered_proxy_openai_url, split_url, MIMO_TOKEN_PLAN_HOSTS,
};
use crate::providers::{get_provider, PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const AK_SK_INFERENCE_KEY_HINT: &str = "监控 AK/SK 与推理 Key 独立，请确认下方 API Key";
pub const MIMO_REUSE_CHECKBOX_LABEL: &str =
    "复用已保存的 Token Plan 监控 Key（tp-…，仅限官方域名）";

pub fn hookup_to_metered_provider(provider: &str) -> &str {
    match provider {
        PROVIDER_VOLCENGINE => "volcengine_metered",
        PROVIDER_BAILIAN => "bailian_metered",
        PROVIDER_XIAOMI_MIMO => PROVIDER_XIAOMI_MIMO,
        other => other,
    }
}

pub fn metered_to_hookup_provider(metered_provider: &str) -> Option<&'static str> {
    match metered_provider {
        "volcengine_metered" => Some(PROVIDER_VOLCENGINE),
        "bailian_metered" => Some(PROVIDER_BAILIAN),
        PROVIDER_XIAOMI_MIMO => Some(PROVIDER_XIAOMI_MIMO),
        _ => None,
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct MeteredSourceInfo {
    pub account_id: String,
    pub provider: String,
    pub label: String,
    #[serde(default = "default_true")]
    pub enabled: bool,
    #[serde(default)]
    pub proxy_inject_key: bool,
    #[serde(default)]
    pub allow_unauthenticated_passthrough: bool,
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HookupSourceOption {
    pub source_id: String,
    pub kind: String,
    pub label: String,
    #[serde(default)]
    pub provider: String,
    #[serde(default)]
    pub account_id: String,
    #[serde(default)]
    pub account_label: String,
    #[serde(default)]
    pub region: String,
    #[serde(default)]
    pub plan_type: String,
    #[serde(default)]
    pub icon_id: Option<String>,
    #[serde(default)]
    pub metered_info: Option<MeteredSourceInfo>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct HookupPreset {
    pub target_id: String,
    pub provider: String,
    pub account_id: String,
    pub account_label: String,
    pub region: String,
    pub plan_type: String,
    pub base_url: String,
    pub wire_api: String,
    pub api_mode: String,
    pub auth_style: String,
    pub api_key: String,
    pub is_metered_proxy: bool,
    pub supports_mimo_key_reuse: bool,
    pub key_hint: String,
    pub feedback_message: String,
    pub feedback_tone: String,
}

/// Strict official MiMo Token Plan domain guard (matches `is_mimo_official_token_plan_url`).
/// Rejects HTTP, whitespace/control chars, query/fragment, userinfo, explicit ports, and non-official hosts.
pub fn is_mimo_official_token_plan_url(base_url: &str) -> bool {
    if base_url.is_empty()
        || base_url
            .chars()
            .any(|ch| ch.is_whitespace() || (ch as u32) < 0x20 || (ch as u32) == 0x7F)
        || base_url.contains('?')
        || base_url.contains('#')
    {
        return false;
    }
    let Ok(p) = split_url(base_url) else {
        return false;
    };
    p.scheme == "https"
        && p.query.is_empty()
        && p.fragment.is_empty()
        && !p.has_userinfo
        && p.port.is_none()
        && p.hostname
            .as_deref()
            .is_some_and(|h| MIMO_TOKEN_PLAN_HOSTS.contains(&h))
}

/// MiMo Token Plan key guard: permits non-empty keys that do NOT start with pay-as-you-go `sk-`.
pub fn is_reusable_mimo_monitor_key(secret: Option<&str>) -> bool {
    let clean = secret.unwrap_or("").trim();
    !clean.is_empty() && !clean.to_ascii_lowercase().starts_with("sk-")
}

pub fn mimo_reuse_confirm_line(account_label: &str, base_url: &str) -> String {
    let host = split_url(base_url.trim())
        .ok()
        .and_then(|p| p.hostname)
        .unwrap_or_default();
    let label = if account_label.is_empty() {
        "小米 MiMo"
    } else {
        account_label
    };
    format!("凭据来源：复用账号「{label}」已保存的 Token Plan 监控 Key（仅限官方域名 {host}）")
}

pub fn metered_proxy_url_for_target(
    target_id: &str,
    port: u16,
    account_id: &str,
    api_mode: &str,
) -> CoreResult<String> {
    if get_hookup_target(target_id)?.is_anthropic_mode(api_mode) {
        metered_proxy_anthropic_url(port, account_id)
    } else {
        metered_proxy_openai_url(port, account_id)
    }
}

/// Resolve metered proxy fill preset (matches `resolve_metered_proxy_fill`).
#[allow(clippy::too_many_arguments)]
pub fn resolve_metered_proxy_fill(
    target_id: &str,
    provider: &str,
    accounts: &[MeteredSourceInfo],
    proxy_running: bool,
    proxy_port: Option<u16>,
    proxy_token: &str,
    preferred_account_id: Option<&str>,
    api_mode: &str,
    has_existing_key: bool,
) -> CoreResult<HookupPreset> {
    let Some(port) = proxy_port.filter(|&p| proxy_running && p > 0) else {
        return Ok(HookupPreset {
            target_id: target_id.to_string(),
            provider: provider.to_string(),
            is_metered_proxy: true,
            feedback_message: "本地计量代理未运行，请先在「按量」页签开启".to_string(),
            feedback_tone: "warning".to_string(),
            ..Default::default()
        });
    };
    if accounts.is_empty() {
        return Ok(HookupPreset {
            target_id: target_id.to_string(),
            provider: provider.to_string(),
            is_metered_proxy: true,
            feedback_message: "暂无可用的按量账号".to_string(),
            feedback_tone: "warning".to_string(),
            ..Default::default()
        });
    }
    let mapped = hookup_to_metered_provider(provider);
    let acct = preferred_account_id
        .and_then(|pref| accounts.iter().find(|a| a.account_id == pref))
        .or_else(|| accounts.iter().find(|a| a.provider == mapped && a.enabled))
        .or_else(|| accounts.iter().find(|a| a.provider == mapped))
        .or_else(|| accounts.iter().find(|a| a.enabled))
        .unwrap_or(&accounts[0]);

    let (url, auth) = if target_id == "claude" {
        (metered_proxy_anthropic_url(port, &acct.account_id)?, "")
    } else if target_id == "codex" {
        (metered_proxy_openai_url(port, &acct.account_id)?, "bearer")
    } else {
        (
            metered_proxy_url_for_target(target_id, port, &acct.account_id, api_mode)?,
            "api_key",
        )
    };
    let tok = proxy_token.trim();
    let head = format!("已填入本地代理：{}（{url}）", acct.label);
    let (api_key, msg, tone) = if acct.proxy_inject_key {
        if !tok.is_empty() {
            (
                tok.to_string(),
                format!("{head}（已填入本地代理令牌）"),
                "ok",
            )
        } else {
            (
                String::new(),
                format!("{head}，但代理令牌尚未就绪，直接请求可能返回 401"),
                "warning",
            )
        }
    } else if acct.allow_unauthenticated_passthrough {
        if has_existing_key {
            (String::new(), format!("{head}（透传模式）"), "ok")
        } else {
            (
                String::new(),
                format!("{head}（透传模式），请填写上游 API Key（否则将返回 401）"),
                "warning",
            )
        }
    } else {
        (
            String::new(),
            format!("{head}，当前账号未开启密钥注入且禁用透传，未携带有效密钥将返回 401"),
            "warning",
        )
    };

    Ok(HookupPreset {
        target_id: target_id.to_string(),
        provider: metered_to_hookup_provider(&acct.provider)
            .unwrap_or(provider)
            .to_string(),
        account_id: acct.account_id.clone(),
        account_label: acct.label.clone(),
        base_url: url,
        auth_style: if api_key.is_empty() {
            String::new()
        } else {
            auth.to_string()
        },
        api_key,
        is_metered_proxy: true,
        feedback_message: msg,
        feedback_tone: tone.to_string(),
        ..Default::default()
    })
}

/// Derive a direct-provider or metered-proxy preset for a target CLI
/// (matches `core/hookup_presets.py::derive_hookup_preset`).
#[allow(clippy::too_many_arguments)]
pub fn derive_hookup_preset(
    target_id: &str,
    option: &HookupSourceOption,
    api_mode: &str,
    proxy_running: bool,
    proxy_port: Option<u16>,
    proxy_token: &str,
    has_existing_key: bool,
) -> CoreResult<HookupPreset> {
    if option.kind == "metered_proxy" {
        let slice = option.metered_info.as_ref().map(std::slice::from_ref);
        return resolve_metered_proxy_fill(
            target_id,
            &option.provider,
            slice.unwrap_or(&[]),
            proxy_running,
            proxy_port,
            proxy_token,
            Some(&option.account_id),
            api_mode,
            has_existing_key,
        );
    }
    if option.kind != "plan" || option.provider.is_empty() {
        return Ok(HookupPreset {
            target_id: target_id.to_string(),
            provider: option.provider.clone(),
            feedback_tone: "ok".to_string(),
            ..Default::default()
        });
    }
    let spec = get_provider(&option.provider).map_err(|e| CoreError::Validation(e.message))?;
    let region = if option.region.is_empty() {
        spec.default_region.to_string()
    } else {
        option.region.clone()
    };
    let pt = option.plan_type.clone();
    let (url, wire, mode) = if target_id == "codex" {
        (
            spec.default_codex_base_url(&region, &pt),
            spec.default_codex_wire_api(&pt).to_string(),
            api_mode.to_string(),
        )
    } else if GENERIC_HOOKUP_TARGET_IDS.contains(&target_id) {
        let target = get_hookup_target(target_id)?;
        let resolved_mode = if api_mode.is_empty() {
            target.default_api_mode.to_string()
        } else {
            api_mode.to_string()
        };
        let url = if target.is_anthropic_mode(&resolved_mode) {
            spec.default_claude_base_url(&region, &pt)
        } else {
            spec.default_openai_base_url(&region, &pt)
        };
        (url, String::new(), resolved_mode)
    } else {
        (
            spec.default_claude_base_url(&region, &pt),
            String::new(),
            api_mode.to_string(),
        )
    };
    let is_mimo = option.provider == PROVIDER_XIAOMI_MIMO;
    Ok(HookupPreset {
        target_id: target_id.to_string(),
        provider: option.provider.clone(),
        account_id: option.account_id.clone(),
        account_label: if option.account_label.is_empty() {
            spec.label.to_string()
        } else {
            option.account_label.clone()
        },
        region,
        plan_type: pt,
        supports_mimo_key_reuse: is_mimo && is_mimo_official_token_plan_url(&url),
        base_url: url,
        wire_api: wire,
        api_mode: mode,
        key_hint: if is_mimo {
            String::new()
        } else {
            AK_SK_INFERENCE_KEY_HINT.to_string()
        },
        feedback_tone: "ok".to_string(),
        ..Default::default()
    })
}

/// Disambiguate duplicate display titles while preserving 1:1 ordering
/// (matches `core/plan_presentation.py::disambiguate_titles`).
pub fn disambiguate_titles(titles: &[String], hints: Option<&[String]>) -> Vec<String> {
    let mut counts: HashMap<&str, usize> = HashMap::new();
    for t in titles {
        *counts.entry(t.as_str()).or_insert(0) += 1;
    }
    if counts.values().all(|&c| c == 1) {
        return titles.to_vec();
    }
    let norm_hints: Vec<&str> = (0..titles.len())
        .map(|i| {
            hints
                .and_then(|hs| hs.get(i))
                .map(|s| s.trim())
                .unwrap_or("")
        })
        .collect();
    let mut hint_counts: HashMap<(&str, &str), usize> = HashMap::new();
    for (t, &h) in titles.iter().zip(&norm_hints) {
        if counts.get(t.as_str()).copied().unwrap_or(0) > 1 && !h.is_empty() {
            *hint_counts.entry((t.as_str(), h)).or_insert(0) += 1;
        }
    }
    let mut used: HashSet<String> = counts
        .iter()
        .filter(|(_, &c)| c == 1)
        .map(|(&t, _)| t.to_string())
        .collect();
    let mut out = Vec::with_capacity(titles.len());
    let mut dup_idx: HashMap<&str, usize> = HashMap::new();
    for (t, &h) in titles.iter().zip(&norm_hints) {
        if counts.get(t.as_str()).copied().unwrap_or(0) == 1 {
            out.push(t.clone());
            continue;
        }
        let idx = {
            let e = dup_idx.entry(t.as_str()).or_insert(0);
            *e += 1;
            *e
        };
        let mut cand = if !h.is_empty() && hint_counts.get(&(t.as_str(), h)).copied() == Some(1) {
            format!("{t} ({h})")
        } else if !h.is_empty() || hints.is_some() {
            format!("{t} #{idx}")
        } else if idx == 1 {
            t.clone()
        } else {
            format!("{t} #{idx}")
        };
        let mut n = idx.max(2);
        while used.contains(&cand) {
            cand = format!("{t} #{n}");
            n += 1;
        }
        used.insert(cand.clone());
        out.push(cand);
    }
    out
}
