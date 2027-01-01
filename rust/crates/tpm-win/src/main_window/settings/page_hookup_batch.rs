#![forbid(unsafe_code)]

//! In-flow multi-CLI batch sync card (`批量同步多端`) for Settings Page 5 (`Agent 接入`).

use tiny_skia::PixmapMut;
use tpm_core::hookup::batch::BATCH_CLI_ORDER;
use tpm_core::presentation::brand::canonical_brand_icon_id;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, estimate_text_width_dp, fit_dp, push_text, push_text_centered, HitAction,
    HitRegion, TextBufItem,
};
use crate::main_window::settings::apply_hookup_batch::is_cli_route_supported_for_batch;
use crate::main_window::settings::components::{badge_pill_width, draw_badge_pill, BadgeTone};
use crate::main_window::settings::hookup_probe::cli_capabilities;
use crate::main_window::settings::surface_chrome::{draw_inset_hairline, draw_settings_group_card};
use crate::main_window::settings::SettingsState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::win32_sys::dwrite::TextRole;

pub(super) fn badge_tone_for_status(badge: &str) -> BadgeTone {
    match badge {
        "TPM 已接管" => BadgeTone::Success,
        "未安装" => BadgeTone::Muted,
        "无法读取" => BadgeTone::Warning,
        _ => BadgeTone::Info,
    }
}

/// Count checked CLIs eligible for batch sync in the current plan scope.
pub(super) fn effective_batch_selected_count(st: &SettingsState) -> usize {
    BATCH_CLI_ORDER
        .iter()
        .filter(|id| {
            st.hookup_batch.selected_clis.contains(**id) && is_cli_route_supported_for_batch(st, id)
        })
        .count()
}

pub(super) fn brand_key_for_cli(cli_id: &str) -> &str {
    if cli_id == "claude" {
        "claude_code"
    } else {
        cli_id
    }
}

/// Draw the in-flow L1 `Inset Grouped` `"批量同步多端"` card (`r = 12dp`, zero sticky footer).
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(crate) fn render_hookup_batch_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    st: &SettingsState,
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    origin_x: f32,
    y: f32,
    content_w: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let ix = origin_x + 14.0;
    let iw = (content_w - 28.0).max(180.0);
    let selected_n = effective_batch_selected_count(st);

    struct RowMeta {
        cli_id: &'static str,
        label: &'static str,
        installed: bool,
        route_ok: bool,
        checked: bool,
        show_path_line: bool,
        badge: String,
        path_str: String,
        row_h: f32,
    }
    let rows: Vec<RowMeta> = BATCH_CLI_ORDER
        .iter()
        .map(|&cli_id| {
            let caps = cli_capabilities(cli_id);
            let probe = st.hookup_batch.probe_for(cli_id);
            let installed = probe.is_none_or(|p| p.installed);
            let badge = probe.map_or_else(|| "原生默认".to_string(), |p| p.status_badge.clone());
            let path_str = probe
                .map(|p| p.resolved_path.display().to_string())
                .unwrap_or_default();
            let route_ok = is_cli_route_supported_for_batch(st, cli_id);
            let checked = route_ok && st.hookup_batch.selected_clis.contains(cli_id);
            let expanded = st.hookup_batch.expanded_uninstalled.contains(cli_id);
            let show_path_line = !installed && (checked || expanded || st.hookup_cli == cli_id);
            let row_h = if show_path_line { 46.0 } else { 32.0 };
            RowMeta {
                cli_id,
                label: caps.display_name,
                installed,
                route_ok,
                checked,
                show_path_line,
                badge,
                path_str,
                row_h,
            }
        })
        .collect();

    let rows_total_h: f32 = rows.iter().map(|r| r.row_h).sum();
    let card_h = 38.0 + rows_total_h + 10.0 + 36.0 + 8.0;
    draw_settings_group_card(
        pm, origin_x, y, content_w, card_h, false, scale, is_dark, palette,
    );
    if y + 36.0 <= viewport_bot {
        push_text(
            texts,
            "批量同步多端",
            ix,
            y + 11.0,
            140.0,
            18.0,
            TextRole::BodyBold,
            13.0,
            palette.text,
        );
        let cnt_lbl = format!("已选 {selected_n} / {} 项", BATCH_CLI_ORDER.len());
        let cnt_w = estimate_text_width_dp(&cnt_lbl, 11.0) + 6.0;
        push_text(
            texts,
            cnt_lbl,
            ix + iw - cnt_w,
            y + 13.0,
            cnt_w,
            16.0,
            TextRole::Numeric,
            11.0,
            palette.muted,
        );
        draw_inset_hairline(pm, origin_x, y + 36.0, content_w, 14.0, scale, palette);
    }

    let mut ry = y + 38.0;
    for (idx, row) in rows.iter().enumerate() {
        if ry + row.row_h <= viewport_bot {
            if idx > 0 {
                draw_inset_hairline(pm, origin_x, ry, content_w, 14.0, scale, palette);
            }
            let bs = 16.0;
            let bx = ix;
            let by = ry + 8.0;
            let soft = crate::render::surface_tokens::SoftMainTokens::resolve(is_dark);
            let (fill, border_col) = if !row.route_ok {
                (
                    palette.well_inset,
                    hex_color(palette.sec_btn_disabled_fg, 255),
                )
            } else if row.checked {
                (palette.button_top, hex_color(palette.accent, 255))
            } else {
                (
                    palette.field,
                    crate::render::surface_tokens::rgba_color(soft.field_outline),
                )
            };
            fill_rounded_rect(
                pm,
                bx * scale,
                by * scale,
                bs * scale,
                bs * scale,
                4.0 * scale,
                hex_color(fill, 255),
            );
            stroke_rounded_rect(
                pm,
                bx * scale,
                by * scale,
                bs * scale,
                bs * scale,
                4.0 * scale,
                1.0,
                border_col,
            );
            if row.checked {
                crate::render::icons::draw_checkmark(
                    pm,
                    (bx + bs * 0.5) * scale,
                    (by + bs * 0.5) * scale,
                    9.5 * scale,
                    hex_color(palette.button_text, 255),
                );
            }
            hits.push(HitRegion {
                x: ix - 8.0,
                y: ry,
                w: 32.0,
                h: 32.0,
                action: if row.route_ok {
                    HitAction::SettingsToggleBatchCli(row.cli_id.to_string())
                } else {
                    HitAction::None
                },
                tooltip: None,
            });

            let mut tx = ix + 26.0;
            if let Some(pool) = icons {
                let bkey = brand_key_for_cli(row.cli_id);
                let icon_id = canonical_brand_icon_id(bkey).unwrap_or(bkey);
                draw_resolved_icon_dp(
                    pm,
                    pool,
                    IconRef::resolve(icon_id),
                    tx,
                    ry + 9.0,
                    14.0,
                    scale,
                    is_dark,
                );
                tx += 20.0;
            }
            push_text(
                texts,
                row.label,
                tx,
                ry + 8.0,
                120.0,
                16.0,
                TextRole::Body,
                12.0,
                if row.route_ok {
                    palette.text
                } else {
                    palette.sec_btn_disabled_fg
                },
            );
            let bw = badge_pill_width(&row.badge);
            draw_badge_pill(
                pm,
                texts,
                ix + iw - bw,
                ry + 6.0,
                &row.badge,
                badge_tone_for_status(&row.badge),
                scale,
                palette,
            );
            if !row.installed && !row.show_path_line {
                let ew = 54.0;
                let ex = ix + iw - bw - ew - 8.0;
                push_text(
                    texts,
                    "展开路径",
                    ex,
                    ry + 9.0,
                    ew,
                    14.0,
                    TextRole::Body,
                    11.0,
                    palette.accent_link,
                );
                hits.push(HitRegion {
                    x: ex - 4.0,
                    y: ry + 2.0,
                    w: ew + 8.0,
                    h: 28.0,
                    action: HitAction::SettingsToggleBatchUninstalledExpand(row.cli_id.to_string()),
                    tooltip: None,
                });
            }
            if row.show_path_line && !row.path_str.is_empty() {
                let hint = format!("未检测到 {} · 勾选预写将新建：{}", row.label, row.path_str);
                let hw = (iw - 26.0).max(80.0);
                push_text(
                    texts,
                    fit_dp(&hint, hw, 11.0),
                    ix + 26.0,
                    ry + 26.0,
                    hw,
                    15.0,
                    TextRole::Numeric,
                    11.0,
                    palette.muted,
                );
                hits.push(HitRegion {
                    x: ix + 26.0,
                    y: ry + 24.0,
                    w: hw,
                    h: 18.0,
                    action: HitAction::None,
                    tooltip: Some(vec![hint]),
                });
            }
        }
        ry += row.row_h;
    }

    let btn_y = ry + 10.0;
    if btn_y + 30.0 <= viewport_bot {
        draw_inset_hairline(pm, origin_x, ry + 2.0, content_w, 14.0, scale, palette);
        if selected_n == 0 {
            let bw = 156.0;
            let (bg_hex, fg) = crate::render::palette_presets::resolve_disabled_primary_btn_colors(
                is_dark,
                crate::render::palette_presets::active_frame_palette(),
            );
            fill_rounded_rect(
                pm,
                ix * scale,
                btn_y * scale,
                bw * scale,
                30.0 * scale,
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
                    bw * scale,
                    30.0 * scale,
                    8.0 * scale,
                    1.0,
                    hex_color(palette.border, 255),
                );
            }
            push_text_centered(
                texts,
                "批量应用已选 (0)",
                ix + 4.0,
                btn_y + 7.0,
                bw - 8.0,
                16.0,
                TextRole::BodyBold,
                11.0,
                fg,
            );
        } else if selected_n == 1 {
            draw_action_button(
                pm,
                texts,
                hits,
                ix,
                btn_y,
                164.0,
                30.0,
                scale,
                "预览并应用已选 (1)",
                false,
                HitAction::SettingsPreviewBatchHookup,
                palette,
            );
        } else {
            draw_action_button(
                pm,
                texts,
                hits,
                ix,
                btn_y,
                156.0,
                30.0,
                scale,
                &format!("批量应用已选 ({selected_n})"),
                true,
                HitAction::SettingsPreviewBatchHookup,
                palette,
            );
        }
        if st.hookup_source_kind == "proxy" {
            let nx = ix + 174.0;
            let nw = (ix + iw - nx).max(80.0);
            push_text(
                texts,
                fit_dp("本地代理模式请使用上方单端写入", nw, 11.0),
                nx,
                btn_y + 8.0,
                nw,
                15.0,
                TextRole::Body,
                11.0,
                palette.muted,
            );
        }
    }
    card_h
}
