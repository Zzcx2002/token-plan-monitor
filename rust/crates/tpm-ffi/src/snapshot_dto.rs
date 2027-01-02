#![forbid(unsafe_code)]

//! Direct-stream strongly-typed JSON DTO serializer for `tpm_runtime_snapshot_json`
//! (`DC-4`, `D1-P1-03`). Zero `serde_json::json!()` / `Value` DOM intermediates on the
//! snapshot hot path, zero `serde::Serialize` on `tpm-core::runtime`, and zero secret leaks.

use std::sync::atomic::Ordering;
use std::sync::Arc;

use serde_json::Value;
use tpm_core::__serde::Serialize;
use tpm_core::runtime::alerts::AlertNotification;
use tpm_core::runtime::state::{
    AgentPhase, AgentRowView, CardMeteredMode, CardPlanMode, CardStyle, CardTabMode,
    MeteredAccountView, PlanAccountView, ViewState, WindowQuotaView,
};
use tpm_core::runtime::state_load::load_live_view_state_with_default_idle;
use tpm_core::runtime::state_m3::AgentGroupView;
use tpm_core::schema::agents::AgentsFile;
use tpm_core::schema::config::{AppearancePreferences, PlanAccountConfig, WidgetFile};

use crate::dispatch_agents::{
    scan_snapshot_dto, update_report_dto, AgentUpdateReportDto, InstallScanDto,
};
use crate::runtime_state::CachedPlanVaultStatus;
use crate::snapshot_dashboard_dto::{finite_opt_f64, m3_dto, M3ViewDto};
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
    windows: Vec<WindowQuotaDto<'a>>,
    last_error: Option<&'a str>,
    is_stale: bool,
    stale_hint: Option<&'a str>,
    updated_hint: Option<&'a str>,
    vault_saved: bool,
    vault_masked_suffix: Option<&'a str>,
    vault_ak_masked_suffix: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    vault_error_zh: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    plan_name: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    plan_tier: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    plan_tier_source: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct MeteredAccountDto<'a> {
    name: &'a str,
    brand_id: &'a str,
    today_cost: String,
    today_tokens: u64,
    live_tok_s: f64,
    balance: Option<String>,
    balance_alert: bool,
    points_balance: Option<String>,
    is_estimated: bool,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct MeteredVaultStatusDto<'a> {
    account_id: &'a str,
    provider: &'a str,
    label: &'a str,
    enabled: bool,
    vault_saved: bool,
    vault_masked_suffix: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    vault_error_zh: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct MeteredTodayDimsDto {
    input: u64,
    output: u64,
    cache_read: u64,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct MeteredSummaryDto<'a> {
    enabled: bool,
    today_cost: String,
    month_cost: String,
    currency_symbol: &'a str,
    currency_code: &'a str,
    usd_to_cny_rate: Option<String>,
    is_estimated: bool,
    today_tokens: u64,
    today_dims: MeteredTodayDimsDto,
    live_tok_s: f64,
    accounts: Vec<MeteredAccountDto<'a>>,
    vault_status: Vec<MeteredVaultStatusDto<'a>>,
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
pub(crate) struct AgentGroupDto<'a> {
    id: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    title: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    workspace: Option<&'a str>,
    parent: AgentRowDto<'a>,
    collapsed_phase: &'static str,
    raw_status: &'a str,
    display_status: String,
    waiting_for_subagents: bool,
    subagents: Vec<AgentRowDto<'a>>,
    is_orphan: bool,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct ProxyStatusDto<'a> {
    enabled: bool,
    port: u16,
    error: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct AlertNotificationDto<'a> {
    dedup_key: &'a str,
    title: &'a str,
    body: &'a str,
    warning: bool,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct SnapshotRootDto<'a> {
    abi_version: u32,
    revision: u64,
    scope_hash: String,
    data_dir: String,
    running: bool,
    updated_label: &'a str,
    is_refreshing: bool,
    theme_pref: &'a str,
    system_is_dark: bool,
    effective_is_dark: bool,
    card_style: &'static str,
    card_plan_mode: &'static str,
    card_metered_mode: &'static str,
    card_tab_mode: &'static str,
    top_most: bool,
    agent_enabled: bool,
    agent_show_island: bool,
    agent_show_on_card: bool,
    agent_island_show_idle: bool,
    accounts: Vec<PlanAccountDto<'a>>,
    active_plan_index: usize,
    metered: MeteredSummaryDto<'a>,
    agents: Vec<AgentRowDto<'a>>,
    agent_overflow: usize,
    m3: Option<M3ViewDto<'a>>,
    proxy_status: ProxyStatusDto<'a>,
    pending_alerts: Vec<AlertNotificationDto<'a>>,
    appearance: &'a AppearancePreferences,
    widget: &'a WidgetFile,
    agents_config: &'a AgentsFile,
    config_accounts: &'a [PlanAccountConfig],
    #[serde(skip_serializing_if = "Option::is_none")]
    config_settings: Option<&'a Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    metered_prefs: Option<&'a Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    vault_error_zh: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    prefs_warning_zh: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    installed_agents_scan: Option<InstallScanDto<'a>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    agent_updates: Option<AgentUpdateReportDto<'a>>,
}

pub(crate) fn non_empty_opt(s: Option<&str>) -> Option<&str> {
    s.filter(|x| !x.is_empty())
}

fn window_dto(w: &WindowQuotaView) -> WindowQuotaDto<'_> {
    WindowQuotaDto {
        label: &w.label,
        used_percent: w.used_percent,
        tone: &w.tone,
        risk: &w.risk,
        threshold_percent: w.threshold_percent,
        reset_label: &w.reset_label,
        quota: finite_opt_f64(w.quota),
        used: finite_opt_f64(w.used),
        burn_rate_pct_per_hour: finite_opt_f64(w.burn_rate_pct_per_hour),
        eta_seconds: w.eta_seconds,
        time_progress: finite_opt_f64(w.time_progress),
    }
}

fn plan_account_dto<'a>(
    a: &'a PlanAccountView,
    vault_status: Option<&'a CachedPlanVaultStatus>,
) -> PlanAccountDto<'a> {
    let (saved, masked_suffix, ak_masked_suffix, vault_error_zh) = match vault_status {
        Some(st) => (
            st.saved,
            st.masked_suffix.as_deref(),
            st.ak_masked_suffix.as_deref(),
            st.error_zh.as_deref(),
        ),
        None => (false, None, None, None),
    };
    PlanAccountDto {
        id: &a.id,
        name: &a.name,
        brand_id: &a.brand_id,
        tone: &a.tone,
        windows: a.windows.iter().map(window_dto).collect(),
        last_error: a.last_error.as_deref(),
        is_stale: a.is_stale,
        stale_hint: a.stale_hint.as_deref(),
        updated_hint: a.updated_hint.as_deref(),
        vault_saved: saved,
        vault_masked_suffix: masked_suffix,
        vault_ak_masked_suffix: ak_masked_suffix,
        vault_error_zh,
        plan_name: non_empty_opt(a.plan_name.as_deref()),
        plan_tier: non_empty_opt(a.plan_tier.as_deref()),
        plan_tier_source: non_empty_opt(a.plan_tier_source.as_deref()),
    }
}

fn metered_account_dto(a: &MeteredAccountView) -> MeteredAccountDto<'_> {
    MeteredAccountDto {
        name: &a.name,
        brand_id: &a.brand_id,
        today_cost: a.today_cost.to_string(),
        today_tokens: a.today_tokens,
        live_tok_s: a.live_tok_s,
        balance: a.balance.map(|d| d.to_string()),
        balance_alert: a.balance_alert,
        points_balance: a.points_balance.map(|d| d.to_string()),
        is_estimated: a.is_estimated,
    }
}

fn agent_row_dto(r: &AgentRowView) -> AgentRowDto<'_> {
    AgentRowDto {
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
    }
}

pub(crate) fn agent_group_dto(g: &AgentGroupView) -> AgentGroupDto<'_> {
    AgentGroupDto {
        id: &g.id,
        title: non_empty_opt(Some(g.parent.title.as_str())),
        workspace: non_empty_opt(g.parent.workspace.as_deref()),
        parent: agent_row_dto(&g.parent),
        collapsed_phase: phase_slug(g.collapsed_phase),
        raw_status: &g.raw_status,
        display_status: g.display_status(),
        waiting_for_subagents: g.waiting_for_subagents,
        subagents: g.subagents.iter().map(agent_row_dto).collect(),
        is_orphan: g.is_orphan,
    }
}

pub(crate) fn build_snapshot_json(rt: &TpmRuntime) -> String {
    let scope = tpm_core::paths::scope_hash(&rt.data_dir).unwrap_or_default();
    let rev = rt.revision.load(Ordering::Acquire);
    let running = rt.collector.lock().ok().is_some_and(|g| g.is_some());
    let state_arc: Arc<ViewState> = rt
        .current_state
        .lock()
        .ok()
        .and_then(|g| g.clone())
        .unwrap_or_else(|| load_live_view_state_with_default_idle(&rt.data_dir, false, false));
    let state: &ViewState = state_arc.as_ref();
    let meta = rt.get_or_build_meta_cache();

    let plan_accounts = state
        .accounts
        .iter()
        .map(|acc| plan_account_dto(acc, meta.plan_vault.get(&acc.id)))
        .collect();
    let metered_presence = meta
        .metered_prefs
        .accounts
        .iter()
        .map(|a| {
            let st = meta.metered_vault.get(&a.account_id);
            MeteredVaultStatusDto {
                account_id: &a.account_id,
                provider: &a.provider,
                label: &a.label,
                enabled: a.enabled,
                vault_saved: st.is_some_and(|s| s.saved),
                vault_masked_suffix: st.and_then(|s| s.masked_suffix.as_deref()),
                vault_error_zh: st.and_then(|s| s.error_zh.as_deref()),
            }
        })
        .collect();

    let proxy_error = rt.last_proxy_error.lock().ok().and_then(|g| g.clone());
    let pending_alerts_owned: Vec<AlertNotification> = rt
        .pending_alerts
        .lock()
        .ok()
        .map(|g| g.clone())
        .unwrap_or_default();
    let pending_alerts = pending_alerts_owned
        .iter()
        .map(|a| AlertNotificationDto {
            dedup_key: &a.dedup_key,
            title: &a.title,
            body: &a.body,
            warning: a.warning,
        })
        .collect();

    let scan_owned = rt.last_agent_scan.lock().ok().and_then(|g| g.clone());
    let updates_owned = rt.last_agent_updates.lock().ok().and_then(|g| g.clone());

    let root = SnapshotRootDto {
        abi_version: TPM_FFI_ABI_VERSION,
        revision: rev,
        scope_hash: scope,
        data_dir: rt.data_dir.display().to_string(),
        running,
        updated_label: &state.updated_label,
        is_refreshing: state.is_refreshing,
        theme_pref: &state.theme_pref,
        system_is_dark: state.system_is_dark,
        effective_is_dark: state.effective_is_dark(),
        card_style: card_style_slug(state.card_style),
        card_plan_mode: card_plan_mode_slug(state.card_plan_mode),
        card_metered_mode: card_metered_mode_slug(state.card_metered_mode),
        card_tab_mode: card_tab_mode_slug(state.card_tab_mode),
        top_most: state.top_most,
        agent_enabled: state.agent_enabled,
        agent_show_island: state.agent_show_island,
        agent_show_on_card: state.agent_show_on_card,
        agent_island_show_idle: state.agent_island_show_idle,
        accounts: plan_accounts,
        active_plan_index: state.active_plan_index,
        metered: MeteredSummaryDto {
            enabled: state.metered.enabled,
            today_cost: state.metered.today_cost.to_string(),
            month_cost: state.metered.month_cost.to_string(),
            currency_symbol: &state.metered.currency_symbol,
            currency_code: &state.metered.currency_code,
            usd_to_cny_rate: state.metered.usd_to_cny_rate.map(|d| d.to_string()),
            is_estimated: state.metered.is_estimated,
            today_tokens: state.metered.today_tokens,
            today_dims: MeteredTodayDimsDto {
                input: state
                    .metered
                    .today_dims
                    .input
                    .saturating_add(state.metered.today_dims.cache_write),
                output: state
                    .metered
                    .today_dims
                    .pure_output
                    .saturating_add(state.metered.today_dims.reasoning),
                cache_read: state.metered.today_dims.cache_read,
            },
            live_tok_s: state.metered.live_tok_s,
            accounts: state
                .metered
                .accounts
                .iter()
                .map(metered_account_dto)
                .collect(),
            vault_status: metered_presence,
        },
        agents: state.agents.iter().map(agent_row_dto).collect(),
        agent_overflow: state.agent_overflow,
        m3: state.m3.as_deref().map(m3_dto),
        proxy_status: ProxyStatusDto {
            enabled: meta.metered_prefs.proxy.enabled,
            port: meta.metered_prefs.proxy.port,
            error: proxy_error.as_deref(),
        },
        pending_alerts,
        appearance: &meta.appearance,
        widget: &meta.widget,
        agents_config: &meta.agents_file,
        config_accounts: &meta.cfg.settings.accounts,
        config_settings: meta.config_settings.as_ref(),
        metered_prefs: meta.metered_prefs_value.as_ref(),
        vault_error_zh: meta.first_vault_error.as_deref(),
        prefs_warning_zh: meta.prefs_warning_zh.as_deref(),
        installed_agents_scan: scan_owned.as_ref().map(scan_snapshot_dto),
        agent_updates: updates_owned.as_ref().map(update_report_dto),
    };
    serde_json::to_string(&root).unwrap_or_else(|_| "{}".to_string())
}
