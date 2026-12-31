#![forbid(unsafe_code)]

//! Immutable JSON DTO serializer for `tpm_runtime_snapshot_json`.
//! Strictly isolated in `tpm-ffi` (never derived on `tpm-core::runtime` structs)
//! and never emits plaintext credentials from the vault.

use std::sync::atomic::Ordering;

use serde_json::{json, Value};
use tpm_core::__serde::Serialize;
use tpm_core::hookup::diff_preview::mask_secret_for_display;
use tpm_core::runtime::state::{
    AgentPhase, AgentRowView, CardMeteredMode, CardPlanMode, CardStyle, CardTabMode,
    MeteredAccountView, PlanAccountView, ViewState, WindowQuotaView,
};
use tpm_core::runtime::state_load::load_live_view_state_with_default_idle;
use tpm_core::runtime::state_m3::{AgentGroupView, M3ViewData};
use tpm_core::schema::agents::AgentsFile;
use tpm_core::schema::config::{AppearancePreferences, ConfigFile, WidgetFile};
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::read_json_value;
use tpm_core::vault::{CredentialVault, SecretBackend};

use crate::{TpmRuntime, TPM_FFI_ABI_VERSION};

fn phase_slug(phase: AgentPhase) -> &'static str {
    match phase {
        AgentPhase::Running => "running",
        AgentPhase::WaitingApproval => "waiting_approval",
        AgentPhase::Waiting => "waiting",
        AgentPhase::Completed => "completed",
        AgentPhase::Error => "error",
        AgentPhase::Idle => "idle",
    }
}

fn card_style_slug(s: CardStyle) -> &'static str {
    match s {
        CardStyle::Bar => "default",
        CardStyle::Ring => "ring",
    }
}

fn card_plan_mode_slug(m: CardPlanMode) -> &'static str {
    match m {
        CardPlanMode::Single => "single",
        CardPlanMode::Stacked => "stacked",
    }
}

fn card_metered_mode_slug(m: CardMeteredMode) -> &'static str {
    match m {
        CardMeteredMode::Summary => "summary",
        CardMeteredMode::Stacked => "stacked",
    }
}

fn card_tab_mode_slug(m: CardTabMode) -> &'static str {
    match m {
        CardTabMode::Plans => "plans",
        CardTabMode::Metered => "metered",
    }
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct WindowQuotaDto<'a> {
    label: &'a str,
    used_percent: f64,
    tone: &'a str,
    risk: &'a str,
    threshold_percent: f64,
    reset_label: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    quota: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    used: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    burn_rate_pct_per_hour: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    eta_seconds: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    time_progress: Option<f64>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct PlanAccountDto<'a> {
    id: &'a str,
    name: &'a str,
    brand_id: &'a str,
    tone: &'a str,
    windows: Vec<Value>,
    last_error: Option<&'a str>,
    is_stale: bool,
    stale_hint: Option<&'a str>,
    updated_hint: Option<&'a str>,
    vault_saved: bool,
    vault_masked_suffix: Option<&'a str>,
    vault_ak_masked_suffix: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    plan_name: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    plan_tier: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    plan_tier_source: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct AgentRowDto<'a> {
    #[serde(skip_serializing_if = "Option::is_none")]
    title: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    workspace: Option<&'a str>,
    brand_id: &'a str,
    phase: &'static str,
    status_text: &'a str,
    is_subagent: bool,
    is_last_child: bool,
    elapsed_label: &'a str,
    subagent_count: usize,
    subagent_kind: &'a str,
    elapsed_base_secs: Option<u64>,
    is_orca: bool,
    is_bot: bool,
    source: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    remote_host: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct AgentGroupDto<'a> {
    id: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    title: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    workspace: Option<&'a str>,
    parent: Value,
    collapsed_phase: &'static str,
    raw_status: &'a str,
    display_status: String,
    waiting_for_subagents: bool,
    subagents: Vec<Value>,
    is_orphan: bool,
}

fn finite_opt(v: Option<f64>) -> Option<f64> {
    v.filter(|x| x.is_finite())
}

fn non_empty_opt(s: Option<&str>) -> Option<&str> {
    s.filter(|x| !x.is_empty())
}

pub(crate) fn window_json(w: &WindowQuotaView) -> Value {
    let dto = WindowQuotaDto {
        label: &w.label,
        used_percent: w.used_percent,
        tone: &w.tone,
        risk: &w.risk,
        threshold_percent: w.threshold_percent,
        reset_label: &w.reset_label,
        quota: finite_opt(w.quota),
        used: finite_opt(w.used),
        burn_rate_pct_per_hour: finite_opt(w.burn_rate_pct_per_hour),
        eta_seconds: w.eta_seconds,
        time_progress: finite_opt(w.time_progress),
    };
    serde_json::to_value(dto).unwrap_or_else(|_| json!({}))
}

pub(crate) fn plan_account_json(
    a: &PlanAccountView,
    vault_status: Option<(bool, Option<String>, Option<String>)>,
) -> Value {
    let (saved, masked_suffix, ak_masked_suffix) = vault_status.unwrap_or((false, None, None));
    let dto = PlanAccountDto {
        id: &a.id,
        name: &a.name,
        brand_id: &a.brand_id,
        tone: &a.tone,
        windows: a.windows.iter().map(window_json).collect(),
        last_error: a.last_error.as_deref(),
        is_stale: a.is_stale,
        stale_hint: a.stale_hint.as_deref(),
        updated_hint: a.updated_hint.as_deref(),
        vault_saved: saved,
        vault_masked_suffix: masked_suffix.as_deref(),
        vault_ak_masked_suffix: ak_masked_suffix.as_deref(),
        plan_name: non_empty_opt(a.plan_name.as_deref()),
        plan_tier: non_empty_opt(a.plan_tier.as_deref()),
        plan_tier_source: non_empty_opt(a.plan_tier_source.as_deref()),
    };
    serde_json::to_value(dto).unwrap_or_else(|_| json!({}))
}

fn metered_account_json(a: &MeteredAccountView) -> Value {
    json!({
        "name": a.name,
        "brand_id": a.brand_id,
        "today_cost": a.today_cost.to_string(),
        "today_tokens": a.today_tokens,
        "live_tok_s": a.live_tok_s,
        "balance": a.balance.map(|d| d.to_string()),
        "balance_alert": a.balance_alert,
        "points_balance": a.points_balance.map(|d| d.to_string()),
        "is_estimated": a.is_estimated,
    })
}

pub(crate) fn agent_row_json(r: &AgentRowView) -> Value {
    let dto = AgentRowDto {
        title: non_empty_opt(Some(r.title.as_str())),
        workspace: non_empty_opt(r.workspace.as_deref()),
        brand_id: &r.brand_id,
        phase: phase_slug(r.phase),
        status_text: &r.status_text,
        is_subagent: r.is_subagent,
        is_last_child: r.is_last_child,
        elapsed_label: &r.elapsed_label,
        subagent_count: r.subagent_count,
        subagent_kind: &r.subagent_kind,
        elapsed_base_secs: r.elapsed_base_secs,
        is_orca: r.is_orca,
        is_bot: r.is_bot,
        source: &r.source,
        remote_host: non_empty_opt(r.remote_host.as_deref()),
    };
    serde_json::to_value(dto).unwrap_or_else(|_| json!({}))
}

pub(crate) fn agent_group_json(g: &AgentGroupView) -> Value {
    let dto = AgentGroupDto {
        id: &g.id,
        title: non_empty_opt(Some(g.parent.title.as_str())),
        workspace: non_empty_opt(g.parent.workspace.as_deref()),
        parent: agent_row_json(&g.parent),
        collapsed_phase: phase_slug(g.collapsed_phase),
        raw_status: &g.raw_status,
        display_status: g.display_status(),
        waiting_for_subagents: g.waiting_for_subagents,
        subagents: g.subagents.iter().map(agent_row_json).collect(),
        is_orphan: g.is_orphan,
    };
    serde_json::to_value(dto).unwrap_or_else(|_| json!({}))
}

fn m3_json(m3: &M3ViewData) -> Value {
    let ts = &m3.token_stats;
    // Strict D-28 3-category display fields only: input, output, cache_read.
    let models: Vec<Value> = m3
        .metered_models
        .iter()
        .map(|m| {
            json!({
                "model_key": m.model_key,
                "display_name": m.display_name,
                "brand_id": m.brand_id,
                "cost": m.cost.to_string(),
                "tokens": m.tokens,
                "share_pct": m.share_pct,
            })
        })
        .collect();
    let history_points: Vec<Value> = m3
        .history
        .metered_points
        .iter()
        .map(|p| {
            json!({
                "bucket": p.bucket,
                "is_official": p.is_official,
                "cost": p.cost_dec.to_string(),
                "tokens": p.dims.total(),
                "cache_rate_pct": p.cache_rate_pct,
                "dims": {
                    "input": p.dims.input,
                    "output": p.dims.total_output(),
                    "cache_read": p.dims.cache_read,
                },
            })
        })
        .collect();
    let plan_cycles: Vec<Value> = m3
        .history
        .cycles
        .iter()
        .map(|c| {
            json!({
                "account_id": c.account_id,
                "samples": c.samples.iter().map(|s| json!({
                    "timestamp_label": s.timestamp_label,
                    "x_norm": s.x_norm,
                    "remaining_pct": s.remaining_pct,
                    "used_pct": s.used_pct,
                    "absolute_label": s.absolute_label,
                })).collect::<Vec<_>>(),
            })
        })
        .collect();
    let model_row_json = |m: &tpm_core::runtime::state_m3::TokenModelRow| {
        json!({
            "model_key": m.model_key,
            "display_name": m.display_name,
            "brand_id": m.brand_id,
            "source_id": m.source_id,
            "source_label": m.source_label,
            "requests": m.requests,
            "recent_epoch": m.recent_epoch,
            "active_live": m.active_live,
            "dims": {
                "input": m.dims.input,
                "output": m.dims.total_output(),
                "cache_read": m.dims.cache_read,
                "total": m.dims.total(),
            },
        })
    };
    json!({
        "agent_groups": m3.agent_groups.iter().map(agent_group_json).collect::<Vec<_>>(),
        "island_group_keys": m3.island_group_keys,
        "agent_summary_text": m3.agent_summary_text,
        "agent_summary_tone": m3.agent_summary_tone,
        "metered_models": models,
        "token_stats": {
            "models": ts.models.iter().map(model_row_json).collect::<Vec<_>>(),
            "models_by_range": ts.models_by_range.iter().map(|list| list.iter().map(model_row_json).collect::<Vec<_>>()).collect::<Vec<_>>(),
            "has_windowed_models": ts.has_windowed_models,
            "delta_tokens": ts.delta_tokens,
            "buckets": ts.buckets.iter().map(|b| json!({
                "label": b.label,
                "dims": {
                    "input": b.dims.input,
                    "output": b.dims.total_output(),
                    "cache_read": b.dims.cache_read,
                },
            })).collect::<Vec<_>>(),
        },
        "history": {
            "currency_symbol": m3.history.currency_symbol,
            "cycles": plan_cycles,
            "reset_marks_x": m3.history.reset_marks_x,
            "threshold_pct": m3.history.threshold_pct,
            "metered_points": history_points,
            "metered_account_options": m3.history.metered_account_options,
            "daily_budget": m3.history.daily_budget,
        },
        "proxy_error": m3.proxy_error,
    })
}

fn plan_vault_presence(
    backend: &dyn SecretBackend,
    provider: &str,
    account_id: &str,
) -> (bool, Option<String>, Option<String>) {
    if matches!(provider.trim(), "antigravity" | "codex") {
        return (false, None, None);
    }
    let cv = CredentialVault::new(backend);
    match cv.load_plan_credentials(provider, Some(account_id)) {
        Ok(Some(creds)) => {
            let sk = mask_secret_for_display(&creds.secret_access_key);
            let ak = if provider.trim() == "xiaomi_mimo" {
                None
            } else {
                let m = mask_secret_for_display(&creds.access_key_id);
                (!m.is_empty()).then_some(m)
            };
            (true, (!sk.is_empty()).then_some(sk), ak)
        }
        _ => (false, None, None),
    }
}

fn metered_vault_presence(backend: &dyn SecretBackend, account_id: &str) -> (bool, Option<String>) {
    let cv = CredentialVault::new(backend);
    match cv.load_metered_secret(account_id, "api_key") {
        Ok(Some(val)) => {
            let m = mask_secret_for_display(&val);
            (true, (!m.is_empty()).then_some(m))
        }
        _ => (false, None),
    }
}

pub(crate) fn build_snapshot_json(rt: &TpmRuntime) -> String {
    let scope = tpm_core::paths::scope_hash(&rt.data_dir).unwrap_or_default();
    let rev = rt.revision.load(Ordering::Acquire);
    let running = rt.collector.lock().ok().is_some_and(|g| g.is_some());
    let state: ViewState = rt
        .current_state
        .lock()
        .ok()
        .and_then(|g| g.as_ref().map(|a| (**a).clone()))
        .unwrap_or_else(|| {
            (*load_live_view_state_with_default_idle(&rt.data_dir, false, false)).clone()
        });

    let cfg = read_json_value(&rt.data_dir.join("config.json"))
        .ok()
        .flatten()
        .map(|v| ConfigFile::from_json_tolerant(&v))
        .unwrap_or_default();
    let appearance = read_json_value(&rt.data_dir.join("appearance.json"))
        .ok()
        .flatten()
        .map(|v| AppearancePreferences::from_json_tolerant(&v))
        .unwrap_or_default();
    let agents_file = read_json_value(&rt.data_dir.join("agents.json"))
        .ok()
        .flatten()
        .map(|v| AgentsFile::from_json_with_migration(&v).0)
        .unwrap_or_default();
    let widget = read_json_value(&rt.data_dir.join("widget.json"))
        .ok()
        .flatten()
        .map(|v| WidgetFile::from_json_tolerant(&v))
        .unwrap_or_default();
    let metered_prefs = read_json_value(&rt.data_dir.join("metered.json"))
        .ok()
        .flatten()
        .map(|v| MeteredPreferences::from_json_tolerant(&v))
        .unwrap_or_default();

    let mut plan_accounts_json = Vec::with_capacity(state.accounts.len());
    for acc in &state.accounts {
        let cfg_acc = cfg
            .settings
            .accounts
            .iter()
            .find(|c| c.account_id == acc.id);
        let status =
            cfg_acc.map(|c| plan_vault_presence(rt.vault.as_ref(), &c.provider, &c.account_id));
        plan_accounts_json.push(plan_account_json(acc, status));
    }

    let metered_presence: Vec<Value> = metered_prefs
        .accounts
        .iter()
        .map(|a| {
            let (saved, masked) = metered_vault_presence(rt.vault.as_ref(), &a.account_id);
            json!({
                "account_id": a.account_id,
                "provider": a.provider,
                "label": a.label,
                "enabled": a.enabled,
                "vault_saved": saved,
                "vault_masked_suffix": masked,
            })
        })
        .collect();

    let proxy_error = rt.last_proxy_error.lock().ok().and_then(|g| g.clone());
    let pending_alerts: Vec<Value> = rt
        .pending_alerts
        .lock()
        .ok()
        .map(|g| {
            g.iter()
                .map(|a| {
                    json!({
                        "dedup_key": a.dedup_key,
                        "title": a.title,
                        "body": a.body,
                        "warning": a.warning,
                    })
                })
                .collect()
        })
        .unwrap_or_default();

    let mut payload = json!({
        "abi_version": TPM_FFI_ABI_VERSION,
        "revision": rev,
        "scope_hash": scope,
        "data_dir": rt.data_dir.display().to_string(),
        "running": running,
        "updated_label": state.updated_label,
        "is_refreshing": state.is_refreshing,
        "theme_pref": state.theme_pref,
        "system_is_dark": state.system_is_dark,
        "effective_is_dark": state.effective_is_dark(),
        "card_style": card_style_slug(state.card_style),
        "card_plan_mode": card_plan_mode_slug(state.card_plan_mode),
        "card_metered_mode": card_metered_mode_slug(state.card_metered_mode),
        "card_tab_mode": card_tab_mode_slug(state.card_tab_mode),
        "top_most": state.top_most,
        "agent_enabled": state.agent_enabled,
        "agent_show_island": state.agent_show_island,
        "agent_show_on_card": state.agent_show_on_card,
        "agent_island_show_idle": state.agent_island_show_idle,
        "accounts": plan_accounts_json,
        "active_plan_index": state.active_plan_index,
        "metered": {
            "enabled": state.metered.enabled,
            "today_cost": state.metered.today_cost.to_string(),
            "month_cost": state.metered.month_cost.to_string(),
            "currency_symbol": state.metered.currency_symbol,
            "currency_code": state.metered.currency_code,
            "usd_to_cny_rate": state.metered.usd_to_cny_rate.map(|d| d.to_string()),
            "is_estimated": state.metered.is_estimated,
            "today_tokens": state.metered.today_tokens,
            "today_dims": {
                "input": state.metered.today_dims.input,
                "output": state.metered.today_dims.pure_output.saturating_add(state.metered.today_dims.reasoning),
                "cache_read": state.metered.today_dims.cache_read,
            },
            "live_tok_s": state.metered.live_tok_s,
            "accounts": state.metered.accounts.iter().map(metered_account_json).collect::<Vec<_>>(),
            "vault_status": metered_presence,
        },
        "agents": state.agents.iter().map(agent_row_json).collect::<Vec<_>>(),
        "agent_overflow": state.agent_overflow,
        "m3": state.m3.as_deref().map(m3_json),
        "proxy_status": {
            "enabled": metered_prefs.proxy.enabled,
            "port": metered_prefs.proxy.port,
            "error": proxy_error,
        },
        "pending_alerts": pending_alerts,
        "appearance": appearance,
        "widget": widget,
        "agents_config": agents_file,
        "config_accounts": cfg.settings.accounts,
    });
    if let Some(obj) = payload.as_object_mut() {
        if let Ok(guard) = rt.last_agent_scan.lock() {
            if let Some(ref scan) = *guard {
                obj.insert(
                    "installed_agents_scan".to_string(),
                    crate::dispatch_agents::scan_snapshot_value(scan),
                );
            }
        }
        if let Ok(guard) = rt.last_agent_updates.lock() {
            if let Some(ref upd) = *guard {
                obj.insert(
                    "agent_updates".to_string(),
                    crate::dispatch_agents::update_report_value(upd),
                );
            }
        }
    }
    payload.to_string()
}
