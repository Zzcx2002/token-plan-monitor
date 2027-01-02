#![forbid(unsafe_code)]

//! Settings Tab **`Agent 接入`** — Plan-First 3-Zone responsive 9-CLI architecture (`D-48`/`D-49`/`D-51`):
//! - Zone 1: Single Inset Grouped source-plan card (source, compact account control,
//!   compliance lock + `"套餐抵扣"` pill, unified model selector, collapsible vault key row).
//! - Zone 2 & 3: Delegated to `page_hookup_targets` (2-col >=580dp / 1-col <580dp grid,
//!   default-collapsed inline drawer, `D-49` ZCode block, unified primary CTA).
//! - Bottom: Collapsed read-only closed-source IDE copy guide (`D-40`).

use tiny_skia::PixmapMut;
use tpm_core::hookup::matrix::VOLC_AGENT_OVERAGE_NOTICE;
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::controls::{
    draw_action_button, draw_segmented_bar, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    draw_badge_pill, draw_checkbox, draw_edit_field, draw_vault_edit_field, vault_edit_extra_h,
    BadgeTone, VaultEditMeta,
};
use crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind;
#[cfg(test)]
pub use crate::main_window::settings::hookup_probe::cli_capabilities;
pub use crate::main_window::settings::hookup_probe::HOOKUP_PROVIDERS;
use crate::main_window::settings::hookup_probe::{
    hookup_zone1_picker_height, render_hookup_context_pickers_inner,
};
use crate::main_window::settings::page_hookup_banners::{
    draw_hookup_top_banners, draw_key_pool_hint_banner, draw_probe_auth_block_banner,
    hookup_key_placeholder, hookup_key_pool_hint, inline_banner_height, is_current_palette_hc,
};
use crate::main_window::settings::page_hookup_confirm::render_hookup_confirm_card_with_vp;
use crate::main_window::settings::page_hookup_confirm_draw::{
    alert_strip_height, draw_alert_strip,
};
use crate::main_window::settings::page_hookup_ide::render_closed_ide_section;
use crate::main_window::settings::page_hookup_models::{
    catalog_meta_height, draw_catalog_meta_and_dropdown,
};
use crate::main_window::settings::page_hookup_targets::render_hookup_targets_and_cta;
use crate::main_window::settings::surface_chrome::{draw_inset_hairline, draw_settings_group_card};
use crate::main_window::settings::vault_status::{
    ClearSecretTarget, HOOKUP_MIMO_ISOLATION_HINT, HOOKUP_SAVE_KEY_CHECKBOX_LABEL,
};
use crate::main_window::settings::{
    SettingsState, EDIT_HOOK_BASE_URL, EDIT_HOOK_KEY, EDIT_HOOK_MODEL,
};
use crate::main_window::sidebar_layout::{responsive_column, HOOKUP_MAX_W_DP};
use crate::render::canvas::{rgb_color, stroke_rounded_rect};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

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
    let (origin_x, content_w) = responsive_column(origin_x, content_w, HOOKUP_MAX_W_DP);
    let mut y = start_y;

    // Inline replacement confirmation card (hides all native EDIT controls to avoid bleed).
    if let Some(confirm) = st.hookup_confirm.as_ref() {
        let vp_h = (viewport_bot - viewport_top).max(120.0);
        y += render_hookup_confirm_card_with_vp(
            pm,
            texts,
            hits,
            confirm,
            st.probe_auth_blocking_message(),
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

    y += draw_hookup_top_banners(
        pm, texts, hits, st, icons, is_dark, origin_x, y, content_w, scale, palette,
    );

    // Zone 1: Single Inset Grouped Source-Plan Card
    let ix = origin_x + 14.0;
    let iw = (content_w - 28.0).max(180.0);
    let is_plan = st.hookup_source_kind == "plan";
    let is_proxy = st.hookup_source_kind == "proxy";
    let is_mimo = st.hookup_provider == "xiaomi_mimo";
    let show_save_opt = !is_proxy;
    let show_overage_slot = is_plan
        && st.hookup_provider == "volcengine"
        && resolve_plan_scope_kind(st).is_some_and(|s| s.is_volc_agent());
    let picker_h = if is_plan {
        hookup_zone1_picker_height(st)
    } else {
        30.0
    };
    let overage_h = if show_overage_slot {
        alert_strip_height(iw, VOLC_AGENT_OVERAGE_NOTICE) + 8.0
    } else {
        0.0
    };
    let row2_h = if is_plan {
        30.0
    } else {
        53.0 + if st.field_error(EDIT_HOOK_BASE_URL).is_some() {
            20.0
        } else {
            0.0
        }
    };
    let meta_h = catalog_meta_height(st);
    let model_err = if st.field_error(EDIT_HOOK_MODEL).is_some() {
        20.0
    } else {
        0.0
    };
    let hook_saved = st.vault_status.hookup_key.saved && !is_proxy;
    let hook_armed = matches!(
        st.vault_status.pending_clear_slot,
        Some(
            ClearSecretTarget::HookupPlanInference { .. } | ClearSecretTarget::HookupManual { .. }
        )
    );
    let key_hint = hookup_key_pool_hint(st);
    let key_hint_h = inline_banner_height(iw, &key_hint);
    let probe_err = st.probe_auth_blocking_message();
    let probe_err_h = probe_err.map_or(0.0, |m| inline_banner_height(iw, m) + 6.0);
    let key_section_h = if st.hookup_key_row_collapsed {
        24.0
    } else {
        24.0 + 53.0
            + vault_edit_extra_h(hook_saved && st.hookup_api_key.is_empty(), hook_armed)
            + if st.field_error(EDIT_HOOK_KEY).is_some() {
                20.0
            } else {
                0.0
            }
            + key_hint_h
            + 6.0
            + probe_err_h
            + if show_save_opt { 24.0 } else { 0.0 }
            + if is_mimo && show_save_opt { 16.0 } else { 0.0 }
    };
    let z1_h = 12.0
        + 32.0
        + picker_h
        + 6.0
        + row2_h
        + overage_h
        + 10.0
        + 53.0
        + model_err
        + meta_h
        + 4.0
        + key_section_h
        + 10.0;

    let z1_top = y;
    draw_settings_group_card(
        pm, origin_x, z1_top, content_w, z1_h, false, scale, is_dark, palette,
    );
    let pulse_t = st.success_pulse_t();
    if pulse_t > 0.01 {
        let base_rgb = parse_hex_rgb(palette.border).unwrap_or((100, 110, 130));
        let ok_rgb = parse_hex_rgb(palette.success).unwrap_or((16, 185, 129));
        stroke_rounded_rect(
            pm,
            origin_x * scale,
            z1_top * scale,
            content_w * scale,
            z1_h * scale,
            12.0 * scale,
            2.0,
            rgb_color(mix_rgb(base_rgb, ok_rgb, pulse_t), (220.0 * pulse_t) as u8),
        );
    }

    let mut fy = z1_top + 10.0;
    // Row 1: source segmented
    push_text(
        texts,
        "配置来源",
        ix,
        fy + 5.0,
        62.0,
        16.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    let src_items = [
        (
            "官方套餐账号",
            HitAction::SettingsSelectHookupSource("plan".to_string()),
        ),
        (
            "本地计量代理",
            HitAction::SettingsSelectHookupSource("proxy".to_string()),
        ),
        (
            "自定义",
            HitAction::SettingsSelectHookupSource("manual".to_string()),
        ),
    ];
    let src_idx = match st.hookup_source_kind.as_str() {
        "proxy" => 1,
        "manual" => 2,
        _ => 0,
    };
    draw_segmented_bar(
        pm,
        texts,
        hits,
        ix + 64.0,
        fy,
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
    fy += 32.0;

    if is_plan {
        fy += render_hookup_context_pickers_inner(
            pm, texts, hits, st, icons, is_dark, ix, fy, iw, false, scale, palette,
        );
    } else {
        push_text(
            texts,
            "服务商",
            ix,
            fy + 4.0,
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
        draw_segmented_bar(
            pm,
            texts,
            hits,
            ix + 64.0,
            fy,
            (iw - 64.0).max(160.0),
            24.0,
            12.0,
            scale,
            &prov_items,
            prov_idx,
            None,
            icons.map(|pool| (pool, is_dark, prov_icon_ids.as_slice())),
            palette,
        );
        fy += 30.0;
    }

    draw_inset_hairline(pm, origin_x, fy + 1.0, content_w, 14.0, scale, palette);
    fy += 6.0;

    // Row 2: compliance lock + "套餐抵扣" pill (plan) OR editable Base URL (manual/proxy)
    if is_plan {
        let bw = draw_badge_pill(
            pm,
            texts,
            ix,
            fy + 2.0,
            "套餐抵扣",
            BadgeTone::Success,
            scale,
            palette,
        );
        let url_hint = if st.hookup_base_url.trim().is_empty() {
            "官方套餐专属端点（防误落按量计费地址）".to_string()
        } else if st.hookup_provider == "volcengine" {
            format!("{} · 已防误落 /api/v3", st.hookup_base_url.trim())
        } else {
            format!("{} · 官方套餐专属端点", st.hookup_base_url.trim())
        };
        push_text(
            texts,
            fit_dp(&url_hint, (iw - bw - 10.0).max(80.0), 11.0),
            ix + bw + 8.0,
            fy + 6.0,
            (iw - bw - 10.0).max(80.0),
            16.0,
            TextRole::Numeric,
            11.0,
            palette.muted,
        );
        fy += 30.0;
    } else {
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
    }

    if show_overage_slot {
        fy += draw_alert_strip(
            pm,
            texts,
            ix,
            fy,
            iw,
            VOLC_AGENT_OVERAGE_NOTICE,
            false,
            scale,
            palette,
        ) + 8.0;
    }

    draw_inset_hairline(pm, origin_x, fy + 1.0, content_w, 14.0, scale, palette);
    fy += 10.0;

    // Row 3: unified default model selector
    let dd_w = 64.0;
    let ref_w = 78.0;
    let model_w = (iw - dd_w - ref_w - 12.0).max(120.0);
    let model_h = draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_HOOK_MODEL,
        "统一默认模型 ID（未微调 Agent 均继承）",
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
    if st.hookup_models_in_flight {
        crate::main_window::render_ctx::RenderCtx::new(pm, texts, hits, scale, palette)
            .draw_disabled_button(
                [ix + model_w + dd_w + 12.0, fy + 18.0, ref_w, 29.0],
                "刷新中…",
            );
    } else {
        draw_action_button(
            pm,
            texts,
            hits,
            ix + model_w + dd_w + 12.0,
            fy + 18.0,
            ref_w,
            29.0,
            scale,
            "刷新模型",
            false,
            HitAction::SettingsFetchHookupModels,
            palette,
        );
    }
    fy += model_h;
    let dd_prog = st.dropdown_progress();
    let dd_animating = dd_prog > 0.0 && dd_prog < 1.0;
    fy += draw_catalog_meta_and_dropdown(
        pm, texts, hits, st, icons, is_dark, ix, fy, iw, scale, palette,
    );
    let _dd_defer = crate::main_window::tokens_share::SectionEditDeferGuard::enter_if(dd_animating);
    fy += 4.0;

    // Collapsible Vault Key row (`D-51`)
    crate::render::icons::draw_chevron_rotated(
        pm,
        (ix + 6.0) * scale,
        (fy + 10.0) * scale,
        10.0 * scale,
        if st.hookup_key_row_collapsed {
            0.0
        } else {
            90.0
        },
        crate::render::canvas::hex_color(palette.muted, 255),
    );
    let key_hdr = if st.hookup_key_row_collapsed {
        "凭据库密钥（展开填写或管理已保存密钥）"
    } else {
        "凭据库密钥"
    };
    push_text(
        texts,
        key_hdr,
        ix + 14.0,
        fy + 2.0,
        (iw - 14.0).max(80.0),
        16.0,
        TextRole::BodyBold,
        11.0,
        palette.muted,
    );
    hits.push(HitRegion {
        x: ix,
        y: fy,
        w: iw,
        h: 22.0,
        action: HitAction::SettingsToggleHookupKeyRow,
        tooltip: None,
    });
    fy += 24.0;

    if !st.hookup_key_row_collapsed {
        let key_meta = VaultEditMeta {
            saved: hook_saved,
            masked_hint: st.vault_status.hookup_key.masked_hint.as_deref(),
            clear_slot_kind: hook_saved.then_some(2),
            clear_armed: hook_armed,
            vault_error_zh: st.vault_status.hookup_key.error_zh.as_deref(),
        };
        fy += draw_vault_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_HOOK_KEY,
            "推理 API Key（仅存 Windows 凭据库，零明文落盘）",
            &st.hookup_api_key,
            hookup_key_placeholder(st),
            key_meta,
            ix,
            fy,
            iw,
            st.is_revealed(EDIT_HOOK_KEY),
            st.field_error(EDIT_HOOK_KEY),
            st.shake_for(EDIT_HOOK_KEY),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        let is_hc = is_current_palette_hc();
        fy += draw_key_pool_hint_banner(pm, texts, ix, fy, iw, &key_hint, is_dark, is_hc, scale)
            + 6.0;
        if let Some(msg) = probe_err {
            fy += draw_probe_auth_block_banner(pm, texts, ix, fy, iw, msg, is_dark, is_hc, scale)
                + 6.0;
        }
        if show_save_opt {
            fy += draw_checkbox(
                pm,
                texts,
                hits,
                ix,
                fy,
                iw,
                HOOKUP_SAVE_KEY_CHECKBOX_LABEL,
                st.hookup_save_inference_key,
                HitAction::SettingsToggleHookupSaveInferenceKey,
                scale,
                palette,
            );
            if is_mimo {
                push_text(
                    texts,
                    HOOKUP_MIMO_ISOLATION_HINT,
                    ix + 22.0,
                    fy,
                    (iw - 22.0).max(120.0),
                    15.0,
                    TextRole::Body,
                    11.0,
                    palette.muted,
                );
            }
        }
    }

    y = z1_top + z1_h + 12.0;

    // Zone 2 & Zone 3: Responsive 9-CLI grid + drawer + unified primary CTA
    y += render_hookup_targets_and_cta(
        pm,
        texts,
        hits,
        edits,
        st,
        icons,
        is_dark,
        origin_x,
        y,
        content_w,
        viewport_top,
        viewport_bot,
        scale,
        palette,
    ) + 10.0;

    // Bottom collapsed closed-source IDE copy guide (`D-40`).
    y += render_closed_ide_section(
        pm, texts, hits, st, icons, is_dark, origin_x, y, content_w, scale, palette,
    );
    y - start_y + 12.0
}
