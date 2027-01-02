//! Canonical full-`ViewState` and failing-vault helpers for `tests_v2_dto`.

use std::collections::BTreeMap;
use std::path::Path;
use std::sync::Arc;

use tpm_core::decimal::parse_decimal_str;
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::runtime::state::{
    AgentPhase, AgentRowView, MeteredAccountView, PlanAccountView, ViewState, WindowQuotaView,
};
use tpm_core::runtime::state_dashboard::{
    DailyModelSourceCell, DashboardDensity, DashboardUiPrefs, DashboardViewData, HeatmapDayCell,
    HeatmapTier, HourlyModelSourceCell, HourlyPointView, MiniSparkline, ModelDictEntry, PaletteId,
    SourceDictEntry,
};
use tpm_core::runtime::state_load::load_live_view_state_with_default_idle;
use tpm_core::runtime::state_m3::{
    AgentGroupView, HistoryCycle, HistorySample, HistoryViewData, M3ViewData, MeteredHistoryPoint,
    MeteredModelRowView, SparklineBucket, TokenDims, TokenModelRow, TokenStatsViewData,
};
use tpm_core::vault::SecretBackend;

pub(super) struct FailingSecretBackend;

impl SecretBackend for FailingSecretBackend {
    fn get_password(&self, _: &str) -> CoreResult<Option<String>> {
        Err(CoreError::Vault("mock vault read failure".into()))
    }
    fn set_password(&self, _: &str, _: &str) -> CoreResult<()> {
        Err(CoreError::Vault("mock vault write failure".into()))
    }
    fn delete_password(&self, _: &str) -> CoreResult<bool> {
        Err(CoreError::Vault("mock vault delete failure".into()))
    }
}

pub(super) fn full_dims() -> TokenDims {
    TokenDims {
        input: 150_000,
        cache_write: 30_000,
        pure_output: 70_000,
        reasoning: 20_000,
        cache_read: 350_000,
    }
}

pub(super) fn full_view_state(dir: &Path) -> CoreResult<ViewState> {
    let dec = |s: &str| parse_decimal_str(s, "fixture");
    let mut st = (*load_live_view_state_with_default_idle(dir, false, false)).clone();
    let dims = full_dims();
    st.accounts = vec![
        PlanAccountView {
            id: "volc-main".into(),
            name: "Volc Coding".into(),
            brand_id: "volcengine".into(),
            tone: "ok".into(),
            plan_name: Some("Coding Plan Pro".into()),
            plan_tier: Some("Pro".into()),
            plan_tier_source: Some("user".into()),
            updated_hint: Some("12-30 14:32".into()),
            windows: vec![WindowQuotaView {
                label: "5h".into(),
                used_percent: 32.5,
                tone: "ok".into(),
                risk: "ok".into(),
                threshold_percent: 15.0,
                reset_label: "2h 14m".into(),
                quota: Some(200.0),
                used: Some(65.0),
                burn_rate_pct_per_hour: Some(12.5),
                eta_seconds: Some(14_400),
                time_progress: Some(0.45),
            }],
            ..Default::default()
        },
        PlanAccountView {
            id: "qwen-warn".into(),
            name: "Qwen Backup".into(),
            brand_id: "bailian".into(),
            tone: "warning".into(),
            last_error: Some("504 timeout".into()),
            is_stale: true,
            stale_hint: Some("展示缓存配额".into()),
            windows: vec![WindowQuotaView {
                label: "5h".into(),
                used_percent: 82.0,
                tone: "warning".into(),
                risk: "warn".into(),
                threshold_percent: 10.0,
                reset_label: "待确认".into(),
                ..Default::default()
            }],
            ..Default::default()
        },
    ];
    st.metered.enabled = true;
    st.metered.today_cost = dec("18.64")?;
    st.metered.month_cost = dec("245.80")?;
    st.metered.usd_to_cny_rate = Some(dec("7.25")?);
    st.metered.today_tokens = 620_000;
    st.metered.today_dims = dims;
    st.metered.live_tok_s = 42.5;
    st.metered.accounts = vec![MeteredAccountView {
        name: "DeepSeek API".into(),
        brand_id: "deepseek".into(),
        today_cost: dec("18.64")?,
        today_tokens: 620_000,
        live_tok_s: 42.5,
        balance: Some(dec("128.50")?),
        balance_alert: false,
        points_balance: Some(dec("1200")?),
        is_estimated: false,
    }];
    let parent = AgentRowView {
        title: "Claude Code · canonical".into(),
        workspace: Some("token-plan-monitor".into()),
        brand_id: "claude_code".into(),
        phase: AgentPhase::Running,
        status_text: "执行中".into(),
        elapsed_label: "2m14s".into(),
        subagent_count: 1,
        elapsed_base_secs: Some(134),
        is_orca: true,
        is_bot: true,
        source: "orca_session".into(),
        remote_host: Some("MacBook-Air".into()),
        ..Default::default()
    };
    let sub = AgentRowView {
        title: "Codex · verifier".into(),
        workspace: Some("token-plan-monitor".into()),
        brand_id: "codex".into(),
        phase: AgentPhase::WaitingApproval,
        status_text: "等待审批".into(),
        is_subagent: true,
        is_last_child: true,
        elapsed_label: "48s".into(),
        subagent_kind: "执行".into(),
        elapsed_base_secs: Some(48),
        is_orca: true,
        source: "hook".into(),
        remote_host: Some("MacBook-Air".into()),
        ..Default::default()
    };
    st.agents = vec![parent.clone(), sub.clone()];
    st.agent_overflow = 1;
    let model = TokenModelRow {
        model_key: "claude-opus-4-6".into(),
        display_name: "Claude Opus 4.6".into(),
        brand_id: "claude_code".into(),
        source_id: "claude_code".into(),
        source_label: "Claude Code".into(),
        requests: 42,
        recent_epoch: 1_767_076_320,
        active_live: true,
        dims,
    };
    let pt = MeteredHistoryPoint {
        bucket: "12-30".into(),
        is_official: true,
        cost: 18.64,
        cost_dec: dec("18.64")?,
        dims,
        cache_rate_pct: 56.5,
    };
    let mut by_acc = BTreeMap::new();
    by_acc.insert("m-ds".into(), vec![pt.clone()]);
    let mut dash = DashboardViewData {
        ui_prefs: DashboardUiPrefs {
            density: DashboardDensity::Classic,
            palette: PaletteId::Teal,
        },
        earliest_day: Some((2026, 12, 10)),
        model_dict: vec![ModelDictEntry {
            model_key: "claude-opus-4-6".into(),
            display_name: "Claude Opus 4.6".into(),
            brand_id: "claude_code".into(),
        }],
        source_dict: vec![SourceDictEntry {
            source_id: "claude_code".into(),
            label: "Claude Code".into(),
        }],
        daily_cells: vec![DailyModelSourceCell {
            day_offset: 0,
            source_idx: 0,
            model_idx: 0,
            requests: 42,
            dims,
            cost_f64: 18.64,
            cache_saved_f64: 4.2,
        }],
        hourly_cells: vec![HourlyModelSourceCell {
            hour: 14,
            source_idx: 0,
            model_idx: 0,
            requests: 42,
            dims,
            cost_f64: 18.64,
            cache_saved_f64: 4.2,
        }],
        ..Default::default()
    };
    dash.hero.effective_daily_budget = Some(dec("50.00")?);
    dash.hero.today_cost = dec("18.64")?;
    dash.hero.today_cache_saved = dec("4.20")?;
    dash.hero.daily_budget_pct = Some(37.28);
    dash.hero.lowest_remaining_pct = Some(18.0);
    dash.windows[0].dims = dims;
    dash.windows[0].tokens_delta_pct = Some(12.4);
    dash.windows[0].cost_delta_pct = Some(8.6);
    dash.windows[0].cache_hit_delta_pct = Some(2.3);
    dash.windows[0].active_models_delta_pct = Some(1.0);
    dash.windows[0].spark_tokens = MiniSparkline::from_raw(&[0.4, 1.0]);
    dash.today_hourly[0] = HourlyPointView {
        dims,
        cost: dec("18.64")?,
        cache_saved: dec("4.20")?,
        requests: 42,
    };
    dash.heatmap[0] = HeatmapDayCell {
        ymd: (2026, 12, 30),
        total_tokens: 620_000,
        cost_f64: 18.64,
        requests: 42,
        tier: HeatmapTier::Level3,
    };
    st.m3 = Some(Arc::new(M3ViewData {
        agent_groups: vec![AgentGroupView {
            id: "grp-canon-0".into(),
            parent,
            collapsed_phase: AgentPhase::WaitingApproval,
            raw_status: "running".into(),
            waiting_for_subagents: true,
            subagents: vec![sub],
            is_orphan: false,
        }],
        island_group_keys: vec!["grp-canon-0".into()],
        agent_summary_text: "1 主 · 1 子待审批".into(),
        agent_summary_tone: "warning".into(),
        metered_models: vec![MeteredModelRowView {
            model_key: "claude-opus-4-6".into(),
            display_name: "Claude Opus 4.6".into(),
            brand_id: "claude_code".into(),
            cost: dec("18.64")?,
            tokens: 620_000,
            share_pct: 100.0,
        }],
        token_stats: TokenStatsViewData {
            models: vec![model.clone()],
            models_by_range: [vec![model], Vec::new(), Vec::new(), Vec::new()],
            has_windowed_models: true,
            delta_tokens: 14_820,
            buckets: vec![SparklineBucket {
                label: "12-30".into(),
                dims,
                by_model: vec![("claude-opus-4-6".into(), 620_000)],
            }],
        },
        history: HistoryViewData {
            currency_symbol: "¥".into(),
            cycles: vec![HistoryCycle {
                account_id: Some("volc-main".into()),
                samples: vec![HistorySample {
                    timestamp_label: "12-30".into(),
                    x_norm: 1.0,
                    remaining_pct: 67.5,
                    used_pct: 32.5,
                    absolute_label: Some("65 / 200 次".into()),
                }],
            }],
            reset_marks_x: vec![0.4],
            threshold_pct: 15.0,
            metered_points: vec![pt],
            metered_points_by_account: by_acc,
            metered_account_options: vec![("m-ds".into(), "DeepSeek API".into())],
            daily_budget: Some(50.0),
            unit_label: "次".into(),
        },
        proxy_error: Some("port 18765 busy".into()),
        dashboard: dash,
    }));
    Ok(st)
}
