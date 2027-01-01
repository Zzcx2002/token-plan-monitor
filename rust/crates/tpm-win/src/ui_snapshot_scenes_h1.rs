#![forbid(unsafe_code)]

//! Wave H1 Stage 2 diff-only UI snapshot scenes (`§2.3`, 4 new scenes; `178 -> 182` total).
//! Zero real tokens, credentials, or user data.

use std::path::PathBuf;
use std::sync::Arc;

use tpm_core::hookup::probe_auth::{HookupProbeAuthResponse, HookupProbeAuthStatus};

use crate::main_window::settings::page_hookup_confirm::{
    HookupApplyConfirmState, HookupConfirmState,
};
use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{
    render_main_window_snapshot_with_opts, MainSnapshotParams, SidebarSnapshotOpts,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{AgentPhase, AgentRowView, ViewState};
use crate::state_dashboard::{DashboardDensity, PaletteId};
use crate::state_m3::{AgentGroupView, MainTab};
use crate::surfaces::snapshot_hooks::render_island_snapshot;
use crate::ui_snapshot_scenes::SnapshotScene;
use crate::ui_snapshot_scenes_r11::r11_rich_state;

fn h1_hookup_hint_and_401_state() -> SettingsState {
    let mut st = SettingsState {
        prefers_reduced_motion: true,
        hookup_cli: "claude".to_string(),
        hookup_provider: "bailian".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_api_mode: "anthropic_messages".to_string(),
        hookup_auth_style: "api_key".to_string(),
        hookup_model: "qwen3-coder-plus".to_string(),
        hookup_base_url: "https://coding.dashscope.aliyuncs.com/apps/anthropic".to_string(),
        hookup_key_row_collapsed: false,
        hookup_probe_auth_result: Some(HookupProbeAuthResponse {
            status: HookupProbeAuthStatus::AuthFailed,
            http_status: Some(401),
            endpoint_probed: Some("https://coding.dashscope.aliyuncs.com/apps/anthropic/models".to_string()),
            latency_ms: Some(142),
            message_zh: "鉴权失败（HTTP 401）：已阻止写入，本地配置未修改（0 B）。请核对当前套餐密钥池前缀（sk-sp-...）。".to_string(),
        }),
        ..SettingsState::default()
    };
    st.hookup_batch.selected_clis.insert("claude".to_string());
    st.hookup_batch.selection_initialized = true;
    st
}

fn h1_confirm_state() -> SettingsState {
    let mut st = SettingsState {
        prefers_reduced_motion: true,
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_scope_override: "coding_plan".to_string(),
        ..SettingsState::default()
    };
    st.hookup_confirm = Some(HookupConfirmState::Apply(Box::new(
        HookupApplyConfirmState {
            cli_target: "claude",
            cli_label: "Claude Code",
            resolved_path: PathBuf::from("C:\\demo\\.claude\\settings.json"),
            will_create: false,
            expected_digest: String::new(),
            expected_auth_digest: None,
            expected_models_digest: None,
            protocol_label: "Anthropic",
            canonical_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
            billing_attribution: "套餐抵扣",
            old_model: Some("ark-code-prev".to_string()),
            new_model: "ark-code-latest".to_string(),
            masked_key: "ab12...9f0e".to_string(),
            key_source_note: "已存推理密钥",
            backup_policy: "写入前自动备份",
            is_personal_data_auth: true,
            out_of_allowlist: false,
            base_url_verified: true,
            hard_blocked_reason: None,
            interactive_checked: true,
            out_of_allowlist_checked: false,
            unofficial_domain_checked: false,
            in_progress: false,
            eff_provider: "volcengine".to_string(),
            eff_api_mode: "anthropic_messages".to_string(),
            eff_auth_style: "api_key".to_string(),
            eff_env_key: String::new(),
            eff_reasoning_effort: String::new(),
            eff_subagent_model: String::new(),
            eff_auto_mode_model: String::new(),
            eff_openclaw_agent_id: tpm_core::hookup::openclaw_cli::DEFAULT_OPENCLAW_AGENT_ID
                .to_string(),
            save_inference_key: false,
        },
    )));
    st
}

fn h1_island_orca_state(dark_base: &ViewState) -> ViewState {
    let mut st = r11_rich_state(dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    let orca_row = AgentRowView {
        title: "Orca · 巡检任务".to_string(),
        brand_id: "codex".to_string(),
        phase: AgentPhase::Running,
        status_text: "执行中".to_string(),
        is_subagent: false,
        is_last_child: false,
        elapsed_label: "01:42".to_string(),
        subagent_count: 0,
        subagent_kind: String::new(),
        elapsed_base_secs: Some(102),
        is_orca: true,
        is_bot: false,
        source: "orca_session".to_string(),
        workspace: Some("token-plan-monitor".to_string()),
        remote_host: None,
    };
    st.agents = vec![orca_row.clone()];
    if let Some(m3) = st.m3.as_mut() {
        let m = Arc::make_mut(m3);
        m.agent_groups = vec![AgentGroupView {
            id: "h1-orca-g1".to_string(),
            parent: orca_row,
            subagents: Vec::new(),
            collapsed_phase: AgentPhase::Running,
            raw_status: "执行中".to_string(),
            waiting_for_subagents: false,
            is_orphan: false,
        }];
        m.island_group_keys = vec!["h1-orca-g1".to_string()];
    }
    st
}

pub(crate) fn push_h1_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // 1. island_expanded_dark.png (10.0dp / 40x15dp "Orca" pill unclipped)
    let isl_base = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/h1_island_expanded_orca/dark/100pct".to_string(),
        surface: "island",
        variant: "h1_island_expanded_orca",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let st = h1_island_orca_state(&isl_base);
            render_island_snapshot(&st, renderer, true, true, false, 100)
        }),
    });

    // 2 & 3. settings_hookup_key_pool_hint_{light,dark}.png
    for (is_dark, base) in [(false, light_base), (true, dark_base.clone())] {
        let theme = if is_dark { "dark" } else { "light" };
        out.push(SnapshotScene {
            id: format!("main/h1_hookup_key_pool_hint_and_401/{theme}/100pct"),
            surface: "main",
            variant: "h1_hookup_key_pool_hint_and_401",
            theme,
            dpi_pct: 100,
            render: Box::new(move |renderer| {
                let st = r11_rich_state(&base, is_dark, PaletteId::Blue, DashboardDensity::Bento);
                let ov = OverviewTabState::default();
                let tk = TokensTabState::default();
                let mut hs = HistoryTabState::default();
                let set = h1_hookup_hint_and_401_state();
                let frame = render_main_window_snapshot_with_opts(
                    MainSnapshotParams {
                        state: &st,
                        tab: MainTab::Hookup,
                        w_dp: 960.0,
                        h_dp: 720.0,
                        dpi_pct: 100,
                        scroll_y: 120.0,
                        overview: &ov,
                        tokens: &tk,
                        history: &mut hs,
                        settings: &set,
                    },
                    SidebarSnapshotOpts::default(),
                    renderer,
                )?;
                Ok((960.0, 720.0, frame))
            }),
        });
    }

    // 4. main_focus_ring_and_confirm_dark.png (real 2.0dp focus ring, NO permanent Cancel ring)
    out.push(SnapshotScene {
        id: "main/h1_hookup_focus_ring_and_confirm/dark/100pct".to_string(),
        surface: "main",
        variant: "h1_hookup_focus_ring_and_confirm",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let st = r11_rich_state(&dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
            let ov = OverviewTabState::default();
            let tk = TokensTabState::default();
            let mut hs = HistoryTabState::default();
            let set = h1_confirm_state();
            let frame = render_main_window_snapshot_with_opts(
                MainSnapshotParams {
                    state: &st,
                    tab: MainTab::Hookup,
                    w_dp: 960.0,
                    h_dp: 680.0,
                    dpi_pct: 100,
                    scroll_y: 0.0,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut hs,
                    settings: &set,
                },
                SidebarSnapshotOpts {
                    focus_content_idx: Some(2),
                    ..SidebarSnapshotOpts::default()
                },
                renderer,
            )?;
            Ok((960.0, 680.0, frame))
        }),
    });
}
