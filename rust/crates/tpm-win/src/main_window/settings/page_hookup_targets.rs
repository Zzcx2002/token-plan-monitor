#![forbid(unsafe_code)]

//! Plan-First Zone 2 (responsive 9-CLI multi-select grid + default-collapsed inline
//! `"微调/还原"` drawer + `D-49` ZCode running block) and Zone 3 unified primary CTA.

#[path = "page_hookup_drawer.rs"]
mod page_hookup_drawer;
use self::page_hookup_drawer::{
    drawer_estimated_height, render_target_drawer, render_zcode_warning_strip,
};
use tiny_skia::PixmapMut;
use tpm_core::hookup::batch::BATCH_CLI_ORDER;
use tpm_core::hookup::matrix::lookup_plan_cli_route;
use tpm_core::hookup::targets::CliTarget;
use tpm_core::hookup::zcode_probe::ZCODE_RUNNING_BLOCK_MSG;
use tpm_core::presentation::brand::canonical_brand_icon_id;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, estimate_text_width_dp, fit_dp, push_text, push_text_centered, HitAction,
    HitRegion, TextBufItem,
};
use crate::main_window::settings::apply_hookup_batch::is_cli_route_supported_for_batch;
use crate::main_window::settings::components::{badge_pill_width, draw_badge_pill, BadgeTone};
use crate::main_window::settings::hookup_batch_state::CliDrawerOverride;
use crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind;
use crate::main_window::settings::hookup_probe::{cli_capabilities, friendly_api_mode};
use crate::main_window::settings::page_hookup_confirm_draw::wrap_zh_lines_dp;
use crate::main_window::settings::surface_chrome::{draw_inset_hairline, draw_settings_group_card};
use crate::main_window::settings::SettingsState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

const CARD_H_DP: f32 = 52.0;
const CARD_GAP_DP: f32 = 10.0;
const ROW_GAP_DP: f32 = 8.0;

pub(super) fn badge_tone_for_status(badge: &str) -> BadgeTone {
    match badge {
        "TPM 已接管" => BadgeTone::Success,
        "未安装" => BadgeTone::Muted,
        "无法读取" | "运行中" | "待官方规范核实" => BadgeTone::Warning,
        _ => BadgeTone::Info,
    }
}

pub(super) fn brand_key_for_cli(cli_id: &str) -> &str {
    CliTarget::from_id(cli_id)
        .map(|t| t.spec().brand_icon)
        .unwrap_or(cli_id)
}

/// Count checked CLIs eligible for apply in the current mode (`plan` checks route table).
pub(super) fn effective_batch_selected_count(st: &SettingsState) -> usize {
    BATCH_CLI_ORDER
        .iter()
        .filter(|id| {
            let sel = st.hookup_batch.selected_clis.contains(**id);
            if st.hookup_source_kind == "plan" {
                sel && is_cli_route_supported_for_batch(st, id)
            } else {
                sel
            }
        })
        .count()
}

fn single_selected_cli(st: &SettingsState) -> Option<&'static str> {
    let mut found = None;
    for &id in BATCH_CLI_ORDER {
        let ok = st.hookup_batch.selected_clis.contains(id)
            && (st.hookup_source_kind != "plan" || is_cli_route_supported_for_batch(st, id));
        if ok {
            if found.is_some() {
                return None;
            }
            found = Some(id);
        }
    }
    found
}

fn effective_protocol_tag(st: &SettingsState, cli_id: &str) -> &'static str {
    if cli_id == "claude" {
        return "Anthropic";
    }
    let ovr = st.hookup_batch.cli_overrides.get(cli_id);
    if let Some(m) = ovr.and_then(|o| o.api_mode.as_deref()) {
        return friendly_api_mode(m);
    }
    if let Some(scope) = resolve_plan_scope_kind(st) {
        if let Some(spec) = lookup_plan_cli_route(scope, cli_id) {
            return friendly_api_mode(spec.api_mode);
        }
    }
    let spec = CliTarget::from_id(cli_id).map(CliTarget::spec);
    spec.map_or("Chat", |s| friendly_api_mode(s.default_api_mode))
}

/// Render Zone 2 (responsive 9-CLI grid + inline drawer + `D-49` banner) and Zone 3 CTA.
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(crate) fn render_hookup_targets_and_cta(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    origin_x: f32,
    y: f32,
    content_w: f32,
    viewport_top: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let ix = origin_x + 14.0;
    let iw = (content_w - 28.0).max(180.0);
    let cols: usize = if content_w >= crate::main_window::sidebar_layout::HOOKUP_3COL_MIN_W_DP {
        3
    } else if content_w >= 580.0 {
        2
    } else {
        1
    };
    let col_w = (iw - CARD_GAP_DP * cols.saturating_sub(1) as f32) / cols as f32;
    let selected_n = effective_batch_selected_count(st);
    let total_n = BATCH_CLI_ORDER.len();
    let soft = SoftMainTokens::resolve(is_dark);

    let row_count = total_n.div_ceil(cols);
    let mut est_body_h =
        row_count as f32 * CARD_H_DP + (row_count.saturating_sub(1)) as f32 * ROW_GAP_DP;
    if st.hookup_batch.zcode_running {
        let zw = iw - 72.0 - 28.0;
        let zlines = wrap_zh_lines_dp(ZCODE_RUNNING_BLOCK_MSG, zw.max(120.0), 11.0);
        est_body_h += (zlines.len() as f32 * 15.0 + 16.0).max(38.0) + 8.0;
    }
    if let Some(ref dcli) = st.hookup_batch.expanded_drawer_cli {
        est_body_h += drawer_estimated_height(st, dcli, iw - 24.0) + 8.0;
    }
    let header_h = if content_w >= 580.0 { 42.0 } else { 66.0 };
    let card_h = header_h + 10.0 + est_body_h + 12.0 + 40.0 + 10.0;
    draw_settings_group_card(
        pm, origin_x, y, content_w, card_h, false, scale, is_dark, palette,
    );

    // Header row: title + dynamic "已选 n / total 项" + quick buttons
    let cnt_lbl = format!("已选 {selected_n} / {total_n} 项");
    let cnt_w = estimate_text_width_dp(&cnt_lbl, 11.0) + 4.0;
    push_text(
        texts,
        "选择要接入的 Agent",
        ix,
        y + 12.0,
        148.0,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    let (bx_start, by) = if content_w >= 580.0 {
        push_text(
            texts,
            cnt_lbl,
            ix + 148.0,
            y + 14.0,
            cnt_w,
            16.0,
            TextRole::Numeric,
            11.0,
            palette.muted,
        );
        (ix + iw - 208.0, y + 9.0)
    } else {
        push_text(
            texts,
            cnt_lbl,
            ix + iw - cnt_w,
            y + 14.0,
            cnt_w,
            16.0,
            TextRole::Numeric,
            11.0,
            palette.muted,
        );
        (ix, y + 36.0)
    };
    draw_action_button(
        pm,
        texts,
        hits,
        bx_start,
        by,
        80.0,
        24.0,
        scale,
        "仅选已安装",
        false,
        HitAction::SettingsBatchSelectInstalled,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        bx_start + 86.0,
        by,
        56.0,
        24.0,
        scale,
        "全选",
        false,
        HitAction::SettingsBatchSelectAll,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        bx_start + 148.0,
        by,
        56.0,
        24.0,
        scale,
        "清空",
        false,
        HitAction::SettingsBatchClearAll,
        palette,
    );
    draw_inset_hairline(pm, origin_x, y + header_h, content_w, 14.0, scale, palette);

    let mut gy = y + header_h + 10.0;
    for chunk in BATCH_CLI_ORDER.chunks(cols) {
        let mut row_has_zcode = false;
        let mut row_drawer: Option<&'static str> = None;
        for (cidx, &cli_id) in chunk.iter().enumerate() {
            if cli_id == "zcode" {
                row_has_zcode = true;
            }
            if st.hookup_batch.expanded_drawer_cli.as_deref() == Some(cli_id) {
                row_drawer = Some(cli_id);
            }
            let cx = ix + cidx as f32 * (col_w + CARD_GAP_DP);
            let caps = cli_capabilities(cli_id);
            let probe = st.hookup_batch.probe_for(cli_id);
            let is_zcode_blocked = cli_id == "zcode" && st.hookup_batch.zcode_running;
            let route_ok =
                st.hookup_source_kind != "plan" || is_cli_route_supported_for_batch(st, cli_id);
            let checked = route_ok && st.hookup_batch.selected_clis.contains(cli_id);
            let badge = if is_zcode_blocked {
                "运行中".to_string()
            } else {
                probe.map_or_else(|| "原生默认".to_string(), |p| p.status_badge.clone())
            };
            let proto = effective_protocol_tag(st, cli_id);
            let has_ovr = st
                .hookup_batch
                .cli_overrides
                .get(cli_id)
                .is_some_and(CliDrawerOverride::is_active);
            let drawer_open = row_drawer == Some(cli_id);

            let (bg_col, border_opt) = if is_zcode_blocked {
                (
                    hex_color(palette.status_warning_tint, 255),
                    Some(rgba_color(soft.warning_border)),
                )
            } else if checked {
                (
                    rgba_color(soft.selected_acc_bg),
                    Some(rgba_color(soft.selected_acc_border)),
                )
            } else {
                (rgba_color(soft.card_well_bg), None)
            };

            if gy + CARD_H_DP >= viewport_top - 4.0 && gy + CARD_H_DP <= viewport_bot {
                fill_rounded_rect(
                    pm,
                    cx * scale,
                    gy * scale,
                    col_w * scale,
                    CARD_H_DP * scale,
                    10.0 * scale,
                    bg_col,
                );
                if let Some(bd) = border_opt {
                    stroke_rounded_rect(
                        pm,
                        cx * scale,
                        gy * scale,
                        col_w * scale,
                        CARD_H_DP * scale,
                        10.0 * scale,
                        1.0,
                        bd,
                    );
                }
                // Upper row: 16dp checkbox + 16dp brand icon + name + › drawer toggle
                let bx = cx + 10.0;
                let by_chk = gy + 8.0;
                let (cb_fill, cb_bd) = if !route_ok {
                    (
                        hex_color(palette.well_inset, 255),
                        hex_color(palette.sec_btn_disabled_fg, 255),
                    )
                } else if checked {
                    (
                        hex_color(palette.button_top, 255),
                        hex_color(palette.accent, 255),
                    )
                } else {
                    (
                        hex_color(palette.field, 255),
                        rgba_color(soft.field_outline),
                    )
                };
                fill_rounded_rect(
                    pm,
                    bx * scale,
                    by_chk * scale,
                    16.0 * scale,
                    16.0 * scale,
                    4.0 * scale,
                    cb_fill,
                );
                stroke_rounded_rect(
                    pm,
                    bx * scale,
                    by_chk * scale,
                    16.0 * scale,
                    16.0 * scale,
                    4.0 * scale,
                    1.0,
                    cb_bd,
                );
                if checked {
                    crate::render::icons::draw_checkmark(
                        pm,
                        (bx + 8.0) * scale,
                        (by_chk + 8.0) * scale,
                        9.5 * scale,
                        hex_color(palette.button_text, 255),
                    );
                }
                hits.push(HitRegion {
                    x: cx,
                    y: gy,
                    w: (col_w - 30.0).max(40.0),
                    h: CARD_H_DP,
                    action: if route_ok {
                        HitAction::SettingsToggleBatchCli(cli_id.to_string())
                    } else {
                        HitAction::None
                    },
                    tooltip: None,
                });
                let mut tx = bx + 22.0;
                if let Some(pool) = icons {
                    let bkey = brand_key_for_cli(cli_id);
                    let icon_id = canonical_brand_icon_id(bkey).unwrap_or(bkey);
                    draw_resolved_icon_dp(
                        pm,
                        pool,
                        IconRef::resolve(icon_id),
                        tx,
                        gy + 8.0,
                        16.0,
                        scale,
                        is_dark,
                    );
                    tx += 22.0;
                }
                let name_w = (cx + col_w - 30.0 - tx).max(40.0);
                push_text(
                    texts,
                    fit_dp(caps.display_name, name_w, 12.0),
                    tx,
                    gy + 8.0,
                    name_w,
                    16.0,
                    TextRole::BodyBold,
                    12.0,
                    if route_ok {
                        palette.text
                    } else {
                        palette.sec_btn_disabled_fg
                    },
                );
                crate::render::icons::draw_chevron_rotated(
                    pm,
                    (cx + col_w - 17.0) * scale,
                    (gy + CARD_H_DP * 0.5) * scale,
                    10.0 * scale,
                    if drawer_open { 90.0 } else { 0.0 },
                    hex_color(palette.muted, 255),
                );
                hits.push(HitRegion {
                    x: cx + col_w - 30.0,
                    y: gy,
                    w: 30.0,
                    h: CARD_H_DP,
                    action: HitAction::SettingsToggleTargetDrawer(cli_id.to_string()),
                    tooltip: Some(vec!["微调/还原".to_string()]),
                });

                // Lower row: borderless status badge + protocol tag + optional "已微调"
                if gy + 48.0 <= viewport_bot {
                    let bw = badge_pill_width(&badge);
                    draw_badge_pill(
                        pm,
                        texts,
                        bx + 22.0,
                        gy + 26.0,
                        &badge,
                        badge_tone_for_status(&badge),
                        scale,
                        palette,
                    );
                    let px = bx + 22.0 + bw + 6.0;
                    let pw = estimate_text_width_dp(proto, 10.0) + 6.0;
                    if px + pw <= cx + col_w - 28.0 {
                        push_text(
                            texts,
                            proto,
                            px,
                            gy + 30.0,
                            pw,
                            14.0,
                            TextRole::Body,
                            10.0,
                            palette.muted,
                        );
                    }
                    if has_ovr && px + pw + 40.0 <= cx + col_w - 26.0 {
                        push_text(
                            texts,
                            "已微调",
                            px + pw + 4.0,
                            gy + 30.0,
                            38.0,
                            14.0,
                            TextRole::BodyBold,
                            10.0,
                            palette.accent_link,
                        );
                    }
                }
            }
        }
        gy += CARD_H_DP;
        if row_has_zcode && st.hookup_batch.zcode_running {
            gy += 6.0;
            gy += render_zcode_warning_strip(pm, texts, hits, ix, gy, iw, is_dark, scale, palette);
        }
        if let Some(dcli) = row_drawer {
            gy += 6.0;
            gy += render_target_drawer(
                pm,
                texts,
                hits,
                edits,
                st,
                dcli,
                ix,
                gy,
                iw,
                viewport_top,
                viewport_bot,
                is_dark,
                scale,
                palette,
            );
        }
        gy += ROW_GAP_DP;
    }

    // Zone 3 Unified Primary CTA
    let btn_y = y + card_h - 42.0;
    let zcode_sel_blocked =
        st.hookup_batch.zcode_running && st.hookup_batch.selected_clis.contains("zcode");
    let cta_lbl = if selected_n == 0 {
        "预览并一键接入 (0)".to_string()
    } else if selected_n == 1 {
        let nm = single_selected_cli(st).map_or("Agent", |id| cli_capabilities(id).display_name);
        format!("预览并接入 {nm}")
    } else {
        format!("预览并一键接入 ({selected_n})")
    };
    let cta_w = (estimate_text_width_dp(&cta_lbl, 12.0) + 32.0).clamp(160.0, iw);
    if btn_y + 32.0 >= viewport_top - 4.0 && btn_y + 32.0 <= viewport_bot {
        if selected_n == 0 {
            let (bg_hex, fg) = crate::render::palette_presets::resolve_disabled_primary_btn_colors(
                is_dark,
                crate::render::palette_presets::active_frame_palette(),
            );
            fill_rounded_rect(
                pm,
                ix * scale,
                btn_y * scale,
                cta_w * scale,
                32.0 * scale,
                8.0 * scale,
                hex_color(bg_hex, 255),
            );
            if crate::render::palette_presets::active_frame_palette()
                == crate::state_dashboard::PaletteId::Hc
            {
                stroke_rounded_rect(
                    pm,
                    ix * scale,
                    btn_y * scale,
                    cta_w * scale,
                    32.0 * scale,
                    8.0 * scale,
                    1.0,
                    hex_color(palette.border, 255),
                );
            }
            push_text_centered(
                texts,
                &cta_lbl,
                ix + 6.0,
                btn_y + 8.0,
                cta_w - 12.0,
                16.0,
                TextRole::BodyBold,
                12.0,
                fg,
            );
        } else {
            draw_action_button(
                pm,
                texts,
                hits,
                ix,
                btn_y,
                cta_w,
                32.0,
                scale,
                &cta_lbl,
                true,
                HitAction::SettingsPreviewBatchHookup,
                palette,
            );
        }
        if zcode_sel_blocked && ix + cta_w + 110.0 <= ix + iw {
            push_text(
                texts,
                fit_dp("ZCode 运行中，预览将阻止写入", iw - cta_w - 12.0, 11.0),
                ix + cta_w + 12.0,
                btn_y + 9.0,
                iw - cta_w - 12.0,
                15.0,
                TextRole::Body,
                11.0,
                palette.status_warning_text,
            );
        }
    }
    card_h
}
