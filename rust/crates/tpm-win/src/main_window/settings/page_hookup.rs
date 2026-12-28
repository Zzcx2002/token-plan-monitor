#![forbid(unsafe_code)]

//! Settings Page 5 — **`Agent 接入` (`claude`)**:
//! - Full-width 5-CLI switcher (`Claude Code` / `Codex` / `Hermes` / `OpenClaw` / `OpenCode`)
//! - L1 core form title row with right-aligned status badge + uninstalled path notice
//! - In-flow `批量同步多端` card + honest 3-state top undo/auto-rollback banner
//! - Compliance Slot 1/2/3, inline live model dropdown, inline confirm card (zero `EDIT` bleed).

use tiny_skia::PixmapMut;
use tpm_core::hookup::matrix::{PLAN_AGREEMENT_REQUIRED_NOTICE, VOLC_AGENT_OVERAGE_NOTICE};
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::controls::{
    draw_action_button, draw_segmented_bar, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    badge_pill_width, draw_badge_pill, draw_edit_field, draw_feedback_banner,
};
use crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind;
use crate::main_window::settings::page_hookup_batch::{
    badge_tone_for_status, draw_hookup_batch_banner, effective_batch_selected_count,
    render_hookup_batch_card,
};
use crate::main_window::settings::page_hookup_confirm::render_hookup_confirm_card_with_vp;
use crate::main_window::settings::page_hookup_confirm_draw::{
    alert_strip_height, draw_alert_strip,
};
use crate::main_window::settings::page_hookup_ide::render_closed_ide_section;
use crate::main_window::settings::page_hookup_models::{
    catalog_meta_height, defer_shifted_edits_during_dd_anim, draw_catalog_meta_and_dropdown,
    draw_mimo_reuse_controls,
};
use crate::main_window::settings::surface_chrome::{draw_inset_hairline, draw_settings_group_card};
use crate::main_window::settings::{
    SettingsState, EDIT_HOOK_BASE_URL, EDIT_HOOK_KEY, EDIT_HOOK_MODEL,
};
use crate::render::canvas::{rgb_color, stroke_rounded_rect};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

pub use crate::main_window::settings::hookup_probe::{
    cli_capabilities, HOOKUP_CLIS, HOOKUP_PROVIDERS,
};

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn render_hookup_page(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    icons: Option<&crate::render::brand_icons::BrandIconPool>,
    is_dark: bool,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_top: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let mut y = start_y;
    let caps = cli_capabilities(&st.hookup_cli);

    // Full-width 5-CLI switcher (`bar_w = content_w`, zero clipping at 760dp and 600dp).
    let cli_labels: Vec<(&str, HitAction)> = HOOKUP_CLIS
        .iter()
        .map(|(id, lbl)| (*lbl, HitAction::SettingsSelectHookupCli((*id).to_string())))
        .collect();
    let cli_brands: Vec<&str> = HOOKUP_CLIS
        .iter()
        .map(|(id, _)| if *id == "claude" { "claude_code" } else { *id })
        .collect();
    let cli_idx = HOOKUP_CLIS
        .iter()
        .position(|(id, _)| *id == st.hookup_cli)
        .unwrap_or(0);
    let cli_icon_ctx = icons.map(|pool| (pool, is_dark, cli_brands.as_slice()));
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x,
        y,
        content_w,
        30.0,
        15.0,
        scale,
        &cli_labels,
        cli_idx,
        None,
        cli_icon_ctx,
        palette,
    );
    y += 40.0;

    // Inline replacement confirmation card (hides all native EDIT controls to avoid bleed).
    if let Some(confirm) = st.hookup_confirm.as_ref() {
        let vp_h = (viewport_bot - viewport_top).max(120.0);
        y += render_hookup_confirm_card_with_vp(
            pm,
            texts,
            hits,
            confirm,
            icons,
            is_dark,
            origin_x,
            y,
            content_w,
            Some(vp_h),
            scale,
            palette,
        );
        return y - start_y + 12.0;
    }

    if st.hookup_batch.banner.is_some() {
        y += draw_hookup_batch_banner(
            pm, texts, hits, st, icons, is_dark, origin_x, y, content_w, scale, palette,
        ) + if st.hookup_feedback.is_some() {
            8.0
        } else {
            10.0
        };
    }
    if let Some((msg, is_err)) = st.hookup_feedback.as_ref() {
        y += draw_feedback_banner(
            pm, texts, origin_x, y, content_w, msg, *is_err, scale, palette,
        ) + 10.0;
    }

    // Compliance Slot 3: inline read-only guidance when `plan_agreement_required` is detected.
    if st.hookup_plan_agreement_required {
        y += draw_alert_strip(
            pm,
            texts,
            origin_x,
            y,
            content_w,
            PLAN_AGREEMENT_REQUIRED_NOTICE,
            false,
            scale,
            palette,
        ) + 10.0;
    }

    // HookupSourceBar (Row 1 provider + Row 2 "配置来源" + optional key hint + Slot 1 overage)
    let is_mimo = st.hookup_provider == "xiaomi_mimo";
    let is_proxy = st.hookup_source_kind == "proxy";
    let show_plan_inf_opt = st.hookup_source_kind == "plan"
        && matches!(st.hookup_provider.as_str(), "volcengine" | "bailian");
    let show_overage_slot = st.hookup_source_kind == "plan"
        && st.hookup_provider == "volcengine"
        && resolve_plan_scope_kind(st).is_some_and(|s| s.is_volc_agent());
    let ix = origin_x + 14.0;
    let iw = content_w - 28.0;
    let mut sb_h = if is_mimo || show_plan_inf_opt {
        104.0
    } else {
        76.0
    };
    let overage_h = if show_overage_slot {
        let h = alert_strip_height(iw, VOLC_AGENT_OVERAGE_NOTICE);
        sb_h += h + 10.0;
        h
    } else {
        0.0
    };
    draw_settings_group_card(
        pm, origin_x, y, content_w, sb_h, false, scale, is_dark, palette,
    );
    draw_inset_hairline(pm, origin_x, y + 39.0, content_w, 14.0, scale, palette);
    push_text(
        texts,
        "服务商",
        ix,
        y + 14.0,
        62.0,
        16.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    let prov_items: Vec<(&str, HitAction)> = HOOKUP_PROVIDERS
        .iter()
        .map(|(id, lbl)| {
            (
                *lbl,
                HitAction::SettingsSelectHookupProvider((*id).to_string()),
            )
        })
        .collect();
    let prov_idx = HOOKUP_PROVIDERS
        .iter()
        .position(|(id, _)| *id == st.hookup_provider)
        .unwrap_or(0);
    let prov_icon_ids: Vec<&str> = HOOKUP_PROVIDERS
        .iter()
        .map(|(id, _)| {
            if *id == "custom" {
                "openai_compatible"
            } else {
                *id
            }
        })
        .collect();
    let prov_icon_ctx = icons.map(|pool| (pool, is_dark, prov_icon_ids.as_slice()));
    draw_segmented_bar(
        pm,
        texts,
        hits,
        ix + 64.0,
        y + 10.0,
        (iw - 64.0).max(160.0),
        26.0,
        13.0,
        scale,
        &prov_items,
        prov_idx,
        None,
        prov_icon_ctx,
        palette,
    );
    push_text(
        texts,
        "配置来源",
        ix,
        y + 46.0,
        62.0,
        16.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    let src_items = [
        (
            "手动填写",
            HitAction::SettingsSelectHookupSource("manual".to_string()),
        ),
        (
            "套餐账号",
            HitAction::SettingsSelectHookupSource("plan".to_string()),
        ),
        (
            "本地代理",
            HitAction::SettingsSelectHookupSource("proxy".to_string()),
        ),
    ];
    let src_idx = match st.hookup_source_kind.as_str() {
        "plan" => 1,
        "proxy" => 2,
        _ => 0,
    };
    draw_segmented_bar(
        pm,
        texts,
        hits,
        ix + 64.0,
        y + 42.0,
        (iw - 64.0).max(160.0),
        26.0,
        13.0,
        scale,
        &src_items,
        src_idx,
        None,
        None,
        palette,
    );
    draw_mimo_reuse_controls(
        pm, texts, hits, st, ix, y, iw, is_mimo, is_proxy, scale, palette,
    );
    // Compliance Slot 1: read-only amber-bordered Volcengine Agent Plan overage notice (zero toggle!).
    if show_overage_slot {
        draw_alert_strip(
            pm,
            texts,
            ix,
            y + sb_h - overage_h - 6.0,
            iw,
            VOLC_AGENT_OVERAGE_NOTICE,
            false,
            scale,
            palette,
        );
    }
    y += sb_h + 8.0;

    y += crate::main_window::settings::hookup_probe::render_hookup_context_pickers(
        pm, texts, hits, st, origin_x, y, content_w, scale, palette,
    ) + 4.0;

    // L1 Core Hookup Form (title row with right-aligned status badge + 220ms emerald pulse).
    let form_y = y;
    let err_extra = [EDIT_HOOK_MODEL, EDIT_HOOK_KEY, EDIT_HOOK_BASE_URL]
        .iter()
        .filter(|id| st.field_error(**id).is_some())
        .count() as f32
        * 18.0;
    let meta_h = catalog_meta_height(st);
    let active_probe_path = st
        .hookup_batch
        .probe_for(&st.hookup_cli)
        .map(|p| p.resolved_path.display().to_string())
        .unwrap_or_default();
    let show_uninst_hint = st.hookup_status_badge == "未安装" && !active_probe_path.is_empty();
    let header_h = 30.0 + if show_uninst_hint { 18.0 } else { 0.0 };
    let form_h = 228.0 + header_h + err_extra + meta_h;
    draw_settings_group_card(
        pm, origin_x, form_y, content_w, form_h, false, scale, is_dark, palette,
    );
    let pulse_t = st.success_pulse_t();
    if pulse_t > 0.01 {
        let base_rgb = parse_hex_rgb(palette.border).unwrap_or((100, 110, 130));
        let ok_rgb = parse_hex_rgb(palette.success).unwrap_or((16, 185, 129));
        let col = rgb_color(mix_rgb(base_rgb, ok_rgb, pulse_t), (220.0 * pulse_t) as u8);
        stroke_rounded_rect(
            pm,
            origin_x * scale,
            form_y * scale,
            content_w * scale,
            form_h * scale,
            12.0 * scale,
            2.0,
            col,
        );
    }

    let mut fy = form_y + 10.0;
    let badge_w = badge_pill_width(&st.hookup_status_badge);
    push_text(
        texts,
        format!("{} 接入配置", caps.display_name),
        ix,
        fy + 2.0,
        (iw - badge_w - 10.0).max(120.0),
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    draw_badge_pill(
        pm,
        texts,
        ix + iw - badge_w,
        fy,
        &st.hookup_status_badge,
        badge_tone_for_status(&st.hookup_status_badge),
        scale,
        palette,
    );
    fy += 24.0;
    if show_uninst_hint {
        let hint = format!(
            "未检测到 {} · 写入将新建：{active_probe_path}",
            caps.display_name
        );
        push_text(
            texts,
            fit_dp(&hint, iw, 11.0),
            ix,
            fy,
            iw,
            15.0,
            TextRole::Numeric,
            11.0,
            palette.muted,
        );
        hits.push(HitRegion {
            x: ix,
            y: fy - 1.0,
            w: iw,
            h: 17.0,
            action: HitAction::None,
            tooltip: Some(vec![hint]),
        });
        fy += 18.0;
    }
    draw_inset_hairline(pm, origin_x, fy, content_w, 14.0, scale, palette);
    fy += 8.0;
    let dd_w = 72.0;
    let ref_w = 82.0;
    let model_w = (iw - dd_w - ref_w - 12.0).max(120.0);
    let model_h = draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_HOOK_MODEL,
        "模型 ID（输入筛选或手动填自定义 ID）",
        &st.hookup_model,
        "例如：ark-code-latest / kimi-k2.5",
        ix,
        fy,
        model_w,
        false,
        false,
        st.field_error(EDIT_HOOK_MODEL),
        st.shake_for(EDIT_HOOK_MODEL),
        viewport_top,
        viewport_bot,
        scale,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        ix + model_w + 6.0,
        fy + 18.0,
        dd_w,
        29.0,
        scale,
        if st.hookup_model_dropdown_open {
            "收起"
        } else {
            "选择"
        },
        st.hookup_model_dropdown_open,
        HitAction::SettingsToggleHookupModelDropdown,
        palette,
    );
    let ref_action = if st.hookup_models_in_flight {
        HitAction::None
    } else {
        HitAction::SettingsFetchHookupModels
    };
    draw_action_button(
        pm,
        texts,
        hits,
        ix + model_w + dd_w + 12.0,
        fy + 18.0,
        ref_w,
        29.0,
        scale,
        if st.hookup_models_in_flight {
            "刷新中…"
        } else {
            "刷新模型"
        },
        false,
        ref_action,
        palette,
    );
    fy += model_h;
    let dd_prog = st.dropdown_progress();
    let dd_animating = dd_prog > 0.0 && dd_prog < 1.0;
    let _dd_defer = dd_animating
        .then(|| crate::main_window::tokens_share::SectionEditDeferGuard::enter("hookup:models"));
    fy += draw_catalog_meta_and_dropdown(
        pm, texts, hits, st, icons, is_dark, ix, fy, iw, scale, palette,
    );
    let edits_after_dd = edits.len();
    fy += draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_HOOK_KEY,
        "推理 API Key（仅传给预览确认，不写入 auth.json / .env / OAuth）",
        &st.hookup_api_key,
        if st.hookup_provider == "xiaomi_mimo" {
            "手动填写写入 CLI 的 tp-... 密钥"
        } else {
            "sk-..."
        },
        ix,
        fy,
        iw,
        true,
        st.is_revealed(EDIT_HOOK_KEY),
        st.field_error(EDIT_HOOK_KEY),
        st.shake_for(EDIT_HOOK_KEY),
        viewport_top,
        viewport_bot,
        scale,
        palette,
    );
    fy += draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_HOOK_BASE_URL,
        "Base URL",
        &st.hookup_base_url,
        "https://...",
        ix,
        fy,
        iw,
        false,
        false,
        st.field_error(EDIT_HOOK_BASE_URL),
        st.shake_for(EDIT_HOOK_BASE_URL),
        viewport_top,
        viewport_bot,
        scale,
        palette,
    );

    let single_is_primary = effective_batch_selected_count(st) < 2;
    draw_action_button(
        pm,
        texts,
        hits,
        ix,
        fy + 6.0,
        142.0,
        28.0,
        scale,
        caps.primary_btn,
        single_is_primary,
        HitAction::SettingsApplyHookup,
        palette,
    );
    if caps.has_restore {
        draw_action_button(
            pm,
            texts,
            hits,
            ix + 150.0,
            fy + 6.0,
            142.0,
            28.0,
            scale,
            caps.restore_btn,
            false,
            HitAction::SettingsRestoreHookup,
            palette,
        );
    }
    let dir_x = ix + if caps.has_restore { 300.0 } else { 150.0 };
    if dir_x + 96.0 <= ix + iw {
        draw_action_button(
            pm,
            texts,
            hits,
            dir_x,
            fy + 6.0,
            96.0,
            28.0,
            scale,
            "打开配置目录",
            false,
            HitAction::SettingsOpenHookupConfigDir,
            palette,
        );
    }
    y = form_y + form_h + 12.0;

    y += render_hookup_batch_card(
        pm, texts, hits, st, icons, is_dark, origin_x, y, content_w, scale, palette,
    ) + 12.0;

    y += crate::main_window::settings::page_hookup_adv::render_hookup_advanced_section(
        pm,
        texts,
        hits,
        edits,
        st,
        &caps,
        origin_x,
        y,
        content_w,
        viewport_top,
        viewport_bot,
        scale,
        palette,
    ) + 8.0;
    if dd_animating {
        defer_shifted_edits_during_dd_anim(
            texts,
            &mut edits[edits_after_dd..],
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
    }

    y += render_closed_ide_section(
        pm, texts, hits, st, icons, is_dark, origin_x, y, content_w, scale, palette,
    );

    y - start_y + 12.0
}
