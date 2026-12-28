#![forbid(unsafe_code)]

//! Wave R10B-3 tests for `P1-1` atomic bottom clipping and `P2-1` Zone 3 zero-change copy.

use std::cell::Cell;
use std::collections::BTreeMap;
use std::path::PathBuf;

use tiny_skia::Pixmap;
use tpm_core::hookup::batch::BATCH_CLI_ORDER;
use tpm_core::hookup::matrix::PlanScopeKind;
use tpm_core::hookup::targets::HOOKUP_TARGETS;
use tpm_core::presentation::{DARK_PALETTE, LIGHT_PALETTE};
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::controls::{HitAction, HitRegion, TextBufItem};
use crate::main_window::settings::hookup_batch_state::BatchCliProbe;
use crate::main_window::settings::page_hookup::render_hookup_page;
use crate::main_window::settings::page_hookup_confirm::{
    HookupBatchConfirmRow, HookupBatchConfirmState, HookupConfirmState,
};
use crate::main_window::settings::SettingsState;
use crate::win32_sys::edit_host::EditFieldSpec;

const EXPECTED_ZERO_CHANGE: &str = "未勾选的 Agent 配置文件逐字节零修改（SHA-256 不变）";

fn sample_probes() -> Vec<BatchCliProbe> {
    BATCH_CLI_ORDER
        .iter()
        .map(|&id| BatchCliProbe {
            cli_id: id,
            cli_label: HOOKUP_TARGETS
                .iter()
                .find(|t| t.id == id)
                .map_or(id, |t| t.display_name),
            installed: true,
            resolved_path: PathBuf::from(format!(r"C:\mock\{id}\config.json")),
            status_badge: "原生默认".to_string(),
        })
        .collect()
}

fn base_state() -> SettingsState {
    let mut st = SettingsState {
        hookup_source_kind: "plan".to_string(),
        hookup_provider: "bailian".to_string(),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_plan_account_id: Some("bl-1".to_string()),
        hookup_model: "qwen3-coder-plus".to_string(),
        hookup_base_url: "https://coding.dashscope.aliyuncs.com/apps/anthropic".to_string(),
        plan_accounts: vec![PlanAccountConfig {
            account_id: "bl-1".to_string(),
            provider: "bailian".to_string(),
            region: String::new(),
            label: "百炼测试".to_string(),
            enabled: true,
            plan_scope: "coding_plan".to_string(),
            extra: BTreeMap::new(),
        }],
        ..SettingsState::default()
    };
    st.hookup_batch.cli_probes = Some(sample_probes());
    st.hookup_batch.selection_initialized = true;
    st.hookup_batch.selected_clis.insert("hermes".to_string());
    st.hookup_batch.selected_clis.insert("codex".to_string());
    st
}

fn render_with_vp(
    st: &SettingsState,
    w: f32,
    vp_bot: f32,
    is_dark: bool,
) -> (
    f32,
    Vec<TextBufItem>,
    Vec<HitRegion>,
    Vec<EditFieldSpec>,
    Pixmap,
) {
    let mut pm = Pixmap::new((w as u32 + 120).max(400), 1600)
        .unwrap_or_else(|| unreachable!("static pixmap"));
    let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
    let palette = if is_dark {
        &DARK_PALETTE
    } else {
        &LIGHT_PALETTE
    };
    let h = render_hookup_page(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &mut edits,
        st,
        None,
        is_dark,
        16.0,
        16.0,
        w,
        0.0,
        vp_bot,
        1.0,
        palette,
    );
    (h, texts, hits, edits, pm)
}

#[test]
fn p1_1_atomic_bottom_clip_preserves_content_h_and_emits_zero_orphans() {
    let st = base_state();

    // (a) Wide 2-col layout: slice through Row 3 (OpenCode/Kimi Code -> indices 4/5) and Row 2 (Hermes/OpenClaw).
    let (full_h_wide, _, full_hits_wide, _, _) = render_with_vp(&st, 704.0, 2400.0, true);
    let mut row_ys_wide: Vec<f32> = full_hits_wide
        .iter()
        .filter(|h| matches!(h.action, HitAction::SettingsToggleBatchCli(_)))
        .map(|h| h.y)
        .collect();
    row_ys_wide.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    row_ys_wide.dedup_by(|a, b| (*a - *b).abs() < 1.0);
    assert!(row_ys_wide.len() >= 4);
    let row3_y = row_ys_wide[2];
    for cut_off in [20.0_f32, 46.0_f32, 51.0_f32] {
        let vp_bot = row3_y + cut_off;
        let (sliced_h, texts, hits, _, pm) = render_with_vp(&st, 704.0, vp_bot, true);
        assert!(
            (sliced_h - full_h_wide).abs() < 0.01,
            "content_h changed on cut {cut_off}: {sliced_h} vs {full_h_wide}"
        );
        for h in hits.iter().filter(|h| {
            matches!(
                h.action,
                HitAction::SettingsToggleBatchCli(_) | HitAction::SettingsToggleTargetDrawer(_)
            )
        }) {
            assert!(
                h.y + h.h <= vp_bot + 0.01,
                "orphaned hit {:?} at y={}..{} > vp_bot={}",
                h.action,
                h.y,
                h.y + h.h,
                vp_bot
            );
        }
        assert!(
            !texts.iter().any(|t| t.text.contains("OpenCode")),
            "partially clipped Row 3 text leaked at cut {cut_off}"
        );
        // Verify sliced band contains only uniform outer card fill (no checkbox/icon/badge pixels).
        let base_px = pm.pixel(200, (row3_y + 2.0) as u32);
        let bg = pm.pixel(40, (row3_y + 2.0) as u32);
        assert_eq!(
            base_px, bg,
            "unexpected pixel drawn in clipped Row 3 band at cut {cut_off}"
        );
    }

    // (b) Narrow 1-col min-width layout: slice through Row 2 (Codex).
    for is_dark in [true, false] {
        let (full_h_minw, _, full_hits_minw, _, _) = render_with_vp(&st, 552.0, 2400.0, is_dark);
        let mut row_ys_minw: Vec<f32> = full_hits_minw
            .iter()
            .filter(|h| matches!(h.action, HitAction::SettingsToggleBatchCli(_)))
            .map(|h| h.y)
            .collect();
        row_ys_minw.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        row_ys_minw.dedup_by(|a, b| (*a - *b).abs() < 1.0);
        assert!(row_ys_minw.len() >= 5);
        let row2_y = row_ys_minw[1];
        for cut_off in [18.0_f32, 40.0_f32, 50.0_f32] {
            let vp_bot = row2_y + cut_off;
            let (sliced_h, texts, hits, _, _) = render_with_vp(&st, 552.0, vp_bot, is_dark);
            assert!(
                (sliced_h - full_h_minw).abs() < 0.01,
                "minw dark={is_dark} content_h changed: {sliced_h} vs {full_h_minw}"
            );
            for h in hits.iter().filter(|h| {
                matches!(
                    h.action,
                    HitAction::SettingsToggleBatchCli(_) | HitAction::SettingsToggleTargetDrawer(_)
                )
            }) {
                assert!(
                    h.y + h.h <= vp_bot + 0.01,
                    "minw dark={is_dark} orphaned hit {:?} > vp_bot={}",
                    h.action,
                    vp_bot
                );
            }
            assert!(
                !texts.iter().any(|t| t.text.contains("Codex")),
                "minw dark={is_dark} leaked clipped Row 2 Codex text at cut {cut_off}"
            );
        }
    }
}

#[test]
fn p2_1_batch_confirm_renders_unselected_zero_change_copy_and_passes_gate9() {
    for is_dark in [true, false] {
        let mut st = base_state();
        st.hookup_confirm = Some(HookupConfirmState::Batch(Box::new(
            HookupBatchConfirmState {
                plan_scope: PlanScopeKind::VolcCodingPersonal,
                region: "cn-beijing".to_string(),
                eff_provider: "volcengine".to_string(),
                rows: vec![HookupBatchConfirmRow {
                    cli_target: "claude",
                    cli_label: "Claude Code",
                    resolved_path: PathBuf::from(r"C:\mock\.claude\settings.json"),
                    will_create: false,
                    expected_digest: "deadbeef".to_string(),
                    expected_auth_digest: None,
                    expected_models_digest: None,
                    protocol_label: "Anthropic",
                    canonical_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
                    old_model: Some("doubao-seed-code".to_string()),
                    new_model: "ark-code-latest".to_string(),
                    out_of_allowlist: false,
                    hard_blocked_reason: None,
                    eff_api_mode: "anthropic-messages".to_string(),
                    eff_auth_style: "api_key".to_string(),
                    eff_env_key: String::new(),
                    eff_reasoning_effort: String::new(),
                    eff_subagent_model: String::new(),
                    eff_auto_mode_model: String::new(),
                    eff_openclaw_agent_id: "default".to_string(),
                }],
                masked_key: "sk-a3•••9f2c".to_string(),
                key_source_note: "当前输入密钥",
                backup_policy: "写入前生成备份",
                is_personal_data_auth: true,
                any_out_of_allowlist: false,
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
        let (_, texts, _, _, _) = render_with_vp(&st, 672.0, 1200.0, is_dark);
        let found = texts
            .iter()
            .find(|t| t.text.contains(EXPECTED_ZERO_CHANGE))
            .map(|t| t.text.as_str());
        assert!(
            found.is_some(),
            "dark={is_dark} missing zero-change copy in batch confirm"
        );
        if let Some(txt) = found {
            assert!(!txt.contains('_') && !txt.contains('→'));
            assert_eq!(
                crate::gate9_display_text_tests::check_display_text(txt, false),
                None
            );
        }
    }
}
