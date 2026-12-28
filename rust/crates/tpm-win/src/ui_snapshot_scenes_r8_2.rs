#![forbid(unsafe_code)]

//! Wave R8-2B 8 new UI snapshot scenes (Light + Dark, expanding baseline `73 -> 81`):
//! - `#74/#75` `settings_r8_2_opencode_uninstalled` (`760x980dp @ 100%`)
//! - `#76/#77` `settings_r8_2_batch_confirm` (`760x620dp @ 100%`)
//! - `#78/#79` `settings_r8_2_batch_rollback` (`760x700dp @ 100%`)
//! - `#80/#81` `settings_r8_2_openclaw_slots_150pct` (`760x680dp @ 150%`)

use std::cell::Cell;
use std::collections::BTreeMap;
use std::path::PathBuf;

use tpm_core::hookup::batch::{BatchRollbackEntry, BatchRollbackJournal};
use tpm_core::hookup::catalog_parse::{CatalogModelEntry, ModelListSource};
use tpm_core::hookup::matrix::PlanScopeKind;
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::settings::hookup_batch_state::{
    BatchBannerKind, BatchBannerRow, BatchCliProbe, BatchRowOutcomeKind, HookupBatchBanner,
};
use crate::main_window::settings::page_hookup_confirm::{
    HookupBatchConfirmRow, HookupBatchConfirmState, HookupConfirmState,
};
use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{render_main_window_snapshot, MainSnapshotParams};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::ui_snapshot_scenes::SnapshotScene;

fn synthetic_probes() -> Vec<BatchCliProbe> {
    vec![
        BatchCliProbe {
            cli_id: "claude",
            cli_label: "Claude Code",
            installed: true,
            resolved_path: PathBuf::from("C:\\Users\\demo\\.claude\\settings.json"),
            status_badge: "TPM 已接管".to_string(),
        },
        BatchCliProbe {
            cli_id: "codex",
            cli_label: "Codex",
            installed: true,
            resolved_path: PathBuf::from("C:\\Users\\demo\\.codex\\config.toml"),
            status_badge: "原生默认".to_string(),
        },
        BatchCliProbe {
            cli_id: "hermes",
            cli_label: "Hermes",
            installed: true,
            resolved_path: PathBuf::from("C:\\Users\\demo\\AppData\\Local\\hermes\\config.yaml"),
            status_badge: "已检测到配置".to_string(),
        },
        BatchCliProbe {
            cli_id: "openclaw",
            cli_label: "OpenClaw",
            installed: false,
            resolved_path: PathBuf::from("C:\\Users\\demo\\.openclaw\\openclaw.json"),
            status_badge: "未安装".to_string(),
        },
        BatchCliProbe {
            cli_id: "opencode",
            cli_label: "OpenCode",
            installed: false,
            resolved_path: PathBuf::from("C:\\Users\\demo\\.config\\opencode\\opencode.json"),
            status_badge: "未安装".to_string(),
        },
    ]
}

fn base_r8_2_settings() -> SettingsState {
    let mut st = SettingsState {
        prefers_reduced_motion: true,
        plan_accounts: vec![PlanAccountConfig {
            account_id: "volc-demo".to_string(),
            provider: "volcengine".to_string(),
            region: "cn-beijing".to_string(),
            label: "火山方舟".to_string(),
            enabled: true,
            plan_scope: "coding_plan".to_string(),
            extra: BTreeMap::new(),
        }],
        hookup_cli: "opencode".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("volc-demo".to_string()),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_api_mode: "openai-completions".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".to_string(),
        hookup_status_badge: "未安装".to_string(),
        ..SettingsState::default()
    };
    st.hookup_models_source = ModelListSource::LiveOnline;
    st.hookup_models_source_badge = ModelListSource::LiveOnline.badge_label();
    st.hookup_catalog_models = vec![CatalogModelEntry {
        id: "ark-code-latest".to_string(),
        label: "ark-code-latest".to_string(),
        lightweight: false,
        multiplier: Some(1.0),
    }];
    st.hookup_batch.apply_probes(synthetic_probes());
    st
}

fn batch_row(
    cli_target: &'static str,
    cli_label: &'static str,
    path: &str,
    will_create: bool,
    proto: &'static str,
    url: &str,
    old_model: Option<&str>,
) -> HookupBatchConfirmRow {
    HookupBatchConfirmRow {
        cli_target,
        cli_label,
        resolved_path: PathBuf::from(path),
        will_create,
        expected_digest: "deadbeef".to_string(),
        expected_auth_digest: None,
        expected_models_digest: None,
        protocol_label: proto,
        canonical_base_url: url.to_string(),
        old_model: old_model.map(ToString::to_string),
        new_model: "custom-next-model".to_string(),
        out_of_allowlist: true,
        hard_blocked_reason: None,
        eff_api_mode: "openai-completions".to_string(),
        eff_auth_style: "api_key".to_string(),
        eff_env_key: String::new(),
        eff_reasoning_effort: String::new(),
        eff_subagent_model: String::new(),
        eff_auto_mode_model: String::new(),
        eff_openclaw_agent_id: "default".to_string(),
    }
}

#[allow(clippy::too_many_arguments)]
fn push_r8_2_scene(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    base: ViewState,
    h_dp: f64,
    dpi_pct: u32,
    scroll_y: f32,
    build_settings: impl FnOnce() -> SettingsState + 'static,
) {
    let theme = if is_dark { "dark" } else { "light" };
    let w_dp = 760.0;
    out.push(SnapshotScene {
        id: format!("main/{variant}/{theme}/{dpi_pct}pct"),
        surface: "main",
        variant,
        theme,
        dpi_pct,
        render: Box::new(move |renderer| {
            let ov = OverviewTabState::default();
            let tk = TokensTabState::default();
            let mut ht = HistoryTabState::default();
            let cfg = build_settings();
            let frame = render_main_window_snapshot(
                MainSnapshotParams {
                    state: &base,
                    tab: MainTab::Hookup,
                    w_dp,
                    h_dp,
                    dpi_pct,
                    scroll_y,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut ht,
                    settings: &cfg,
                },
                renderer,
            )?;
            Ok((w_dp, h_dp, frame))
        }),
    });
}

/// Register the 8 Wave R8-2B scenes (`73 -> 81`).
pub(crate) fn push_r8_2_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    for (base, is_dark) in [(light_base, false), (dark_base, true)] {
        // #74/#75: OpenCode uninstalled state + full-width 5-CLI bar + batch card (`N=3`).
        push_r8_2_scene(
            out,
            "settings_r8_2_opencode_uninstalled",
            is_dark,
            base.clone(),
            980.0,
            100,
            0.0,
            base_r8_2_settings,
        );
        // #76/#77: 5-CLI batch confirm card + 148dp scroll well + D-38 + Slot 2 at 760x620dp.
        push_r8_2_scene(
            out,
            "settings_r8_2_batch_confirm",
            is_dark,
            base.clone(),
            620.0,
            100,
            0.0,
            || {
                let mut st = base_r8_2_settings();
                st.hookup_confirm = Some(HookupConfirmState::Batch(Box::new(
                    HookupBatchConfirmState {
                        plan_scope: PlanScopeKind::VolcCodingPersonal,
                        region: "cn-beijing".to_string(),
                        eff_provider: "volcengine".to_string(),
                        rows: vec![
                            batch_row(
                                "claude",
                                "Claude Code",
                                "C:\\Users\\demo\\.claude\\settings.json",
                                false,
                                "Anthropic",
                                "https://ark.cn-beijing.volces.com/api/coding",
                                Some("doubao-seed-code"),
                            ),
                            batch_row(
                                "codex",
                                "Codex",
                                "C:\\Users\\demo\\.codex\\config.toml",
                                false,
                                "OpenAI Responses",
                                "https://ark.cn-beijing.volces.com/api/coding/v3",
                                Some("ark-code-latest"),
                            ),
                            batch_row(
                                "hermes",
                                "Hermes",
                                "C:\\Users\\demo\\AppData\\Local\\hermes\\config.yaml",
                                false,
                                "OpenAI Chat",
                                "https://ark.cn-beijing.volces.com/api/coding/v3",
                                None,
                            ),
                            batch_row(
                                "openclaw",
                                "OpenClaw",
                                "C:\\Users\\demo\\.openclaw\\openclaw.json",
                                true,
                                "OpenAI Chat",
                                "https://ark.cn-beijing.volces.com/api/coding/v3",
                                None,
                            ),
                            batch_row(
                                "opencode",
                                "OpenCode",
                                "C:\\Users\\demo\\.config\\opencode\\opencode.json",
                                true,
                                "OpenAI Chat",
                                "https://ark.cn-beijing.volces.com/api/coding/v3",
                                None,
                            ),
                        ],
                        masked_key: "sk-a3•••9f2c".to_string(),
                        key_source_note: "当前输入密钥",
                        backup_policy: "写入前生成 .bak.<时间戳> 备份（保留最近 5 份）",
                        is_personal_data_auth: true,
                        any_out_of_allowlist: true,
                        base_url_verified: true,
                        hard_blocked_reason: None,
                        interactive_checked: false,
                        out_of_allowlist_checked: false,
                        unofficial_domain_checked: false,
                        in_progress: false,
                        save_inference_key: false,
                        scroll_y: 0.0,
                        well_max_scroll_dp: Cell::new(0.0),
                        well_rect_dp: Cell::new(None),
                    },
                )));
                st
            },
        );
        // #78/#79: Honest mid-batch reverse rollback amber banner + detail rows (NO undo button).
        push_r8_2_scene(
            out,
            "settings_r8_2_batch_rollback",
            is_dark,
            base.clone(),
            700.0,
            100,
            0.0,
            || {
                let mut st = base_r8_2_settings();
                st.hookup_cli = "claude".to_string();
                st.hookup_status_badge = "TPM 已接管".to_string();
                st.hookup_batch.journal = None;
                st.hookup_batch.banner = Some(HookupBatchBanner {
                    kind: BatchBannerKind::RolledBack {
                        failed_cli_label: "Hermes",
                        reason: "配置文件存在语法错误，已拒绝覆盖".to_string(),
                        reverted_count: 2,
                    },
                    rows: vec![
                        BatchBannerRow {
                            cli_target: "claude",
                            cli_label: "Claude Code",
                            kind: BatchRowOutcomeKind::RolledBack,
                            detail: "已自动回滚".to_string(),
                        },
                        BatchBannerRow {
                            cli_target: "codex",
                            cli_label: "Codex",
                            kind: BatchRowOutcomeKind::RolledBack,
                            detail: "已自动回滚".to_string(),
                        },
                        BatchBannerRow {
                            cli_target: "hermes",
                            cli_label: "Hermes",
                            kind: BatchRowOutcomeKind::Failed,
                            detail: "配置文件存在语法错误，已拒绝覆盖".to_string(),
                        },
                    ],
                });
                st
            },
        );
        // #80/#81: Full-success undo banner + P2-1 OpenClaw slot labels at 150% DPI.
        push_r8_2_scene(
            out,
            "settings_r8_2_openclaw_slots_150pct",
            is_dark,
            base,
            680.0,
            150,
            320.0,
            || {
                let mut st = base_r8_2_settings();
                st.hookup_cli = "openclaw".to_string();
                st.hookup_batch.expanded_drawer_cli = Some("openclaw".to_string());
                st.hookup_openclaw_agent_id = "default".to_string();
                st.hookup_status_badge = "TPM 已接管".to_string();
                st.hookup_save_inference_key = true;
                st.hookup_batch.journal = Some(BatchRollbackJournal {
                    plan_scope: PlanScopeKind::VolcCodingPersonal,
                    applied_at_secs: 1_700_000_000.0,
                    entries: ["claude", "codex", "openclaw"]
                        .into_iter()
                        .map(|cli| BatchRollbackEntry {
                            cli_target: cli.to_string(),
                            file_path: PathBuf::from(format!("C:\\Users\\demo\\{cli}.json")),
                            lock_path: PathBuf::from(format!("C:\\Users\\demo\\{cli}.json")),
                            backup_path: None,
                            existed_before: false,
                            pre_write_digest: String::new(),
                            post_write_digest: "abcd".to_string(),
                        })
                        .collect(),
                });
                st.hookup_batch.banner = Some(HookupBatchBanner {
                    kind: BatchBannerKind::Success { written_count: 3 },
                    rows: Vec::new(),
                });
                st
            },
        );
    }
}
