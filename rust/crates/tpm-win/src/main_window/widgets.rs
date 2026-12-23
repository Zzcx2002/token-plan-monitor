#![forbid(unsafe_code)]

//! Reusable `tiny-skia` UI widgets extracted from `controls.rs` to keep every file `<= 600 LOC`.
//! Re-exported from `controls.rs` so callers share a single import path.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::render::canvas::{draw_card, fill_rounded_rect, hex_color, rgb_color};
use crate::render::icons::{draw_checkmark, draw_chevron};
use crate::win32_sys::dwrite::TextRole;

fn draw_popup_shadow(
    pm: &mut PixmapMut<'_>,
    rect: [f32; 4],
    radius: f32,
    scale: f32,
    is_dark: bool,
) {
    let [x, y, w, h] = rect;
    let (rgb, layers): ((u8, u8, u8), [(f32, u8); 3]) = if is_dark {
        ((0, 0, 0), [(5.0, 20), (3.0, 26), (1.5, 31)])
    } else {
        ((20, 23, 31), [(5.0, 6), (2.5, 9), (1.0, 12)])
    };
    for (spread, alpha) in layers {
        fill_rounded_rect(
            pm,
            (x - spread) * scale,
            (y + 2.0 - spread * 0.6) * scale,
            (w + spread * 2.0) * scale,
            (h + spread * 2.0) * scale,
            (radius + spread * 0.6) * scale,
            rgb_color(rgb, alpha),
        );
    }
}

/// Draw a `SegmentedBar` (`32dp` height, `10dp` radius for nav) and push hit regions/labels.
#[allow(clippy::too_many_arguments)]
pub fn draw_segmented_bar(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    radius: f32,
    scale: f32,
    items: &[(&str, HitAction)],
    active_idx: usize,
    hover_idx: Option<usize>,
    palette: &SemanticPalette,
) {
    draw_card(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        radius * scale,
        hex_color(palette.seg_track, 255),
        hex_color(palette.seg_track_border, 255),
    );
    let count = items.len().max(1);
    let pad = 3.0_f32;
    let inner_w = (w - pad * 2.0).max(1.0);
    let seg_w = inner_w / count as f32;
    let inner_h = (h - pad * 2.0).max(1.0);
    let thumb_r = (radius - 2.5).max(4.0);

    for (idx, (label, action)) in items.iter().enumerate() {
        let sx = x + pad + idx as f32 * seg_w;
        let sy = y + pad;
        if idx == active_idx {
            if palette.name != "dark" {
                fill_rounded_rect(
                    pm,
                    (sx - 0.5) * scale,
                    (sy + 1.0) * scale,
                    (seg_w + 1.0) * scale,
                    inner_h * scale,
                    thumb_r * scale,
                    rgb_color((20, 23, 31), 13),
                );
            }
            draw_card(
                pm,
                sx * scale,
                sy * scale,
                seg_w * scale,
                inner_h * scale,
                thumb_r * scale,
                hex_color(palette.seg_thumb, 255),
                hex_color(palette.seg_thumb_border, 255),
            );
        } else if hover_idx == Some(idx) {
            fill_rounded_rect(
                pm,
                sx * scale,
                sy * scale,
                seg_w * scale,
                inner_h * scale,
                thumb_r * scale,
                hex_color(palette.seg_hover, 255),
            );
        }
        let font_dp = if h <= 24.0 { 11.0 } else { 12.0 };
        let clipped = fit_dp(label, seg_w - 8.0, font_dp);
        let tw = estimate_text_width_dp(&clipped, font_dp);
        let tx = sx + ((seg_w - tw) * 0.5).max(4.0);
        let ty = sy + ((inner_h - 16.0) * 0.5).max(1.0);
        let color_hex = if idx == active_idx {
            palette.text
        } else {
            palette.text_secondary
        };
        push_text(
            texts,
            clipped,
            tx,
            ty,
            seg_w - 4.0,
            inner_h,
            if idx == active_idx {
                TextRole::BodyBold
            } else {
                TextRole::Body
            },
            font_dp,
            color_hex,
        );
        hits.push(HitRegion {
            x: sx,
            y: sy,
            w: seg_w,
            h: inner_h,
            action: action.clone(),
            tooltip: None,
        });
    }
}

/// Draw a `FluentSelect` trigger box (`field` / `field_outline`, focus ring when open).
#[allow(clippy::too_many_arguments)]
pub fn draw_fluent_select(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    label: &str,
    open: bool,
    hovered: bool,
    action: HitAction,
    palette: &SemanticPalette,
) {
    let field_rgb = parse_hex_rgb(palette.field).unwrap_or((31, 34, 41));
    let hover_rgb = parse_hex_rgb(palette.hover).unwrap_or((47, 51, 62));
    let fill = if hovered {
        rgb_color(mix_rgb(field_rgb, hover_rgb, 0.65), 255)
    } else {
        rgb_color(field_rgb, 255)
    };
    let border = if open {
        hex_color(palette.focus, 255)
    } else {
        hex_color(palette.field_outline, 255)
    };
    draw_card(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        fill,
        border,
    );
    push_text(
        texts,
        fit_dp(label, w - 28.0, 12.0),
        x + 10.0,
        y + ((h - 16.0) * 0.5).max(1.0),
        w - 26.0,
        18.0,
        TextRole::Body,
        12.0,
        palette.text,
    );
    draw_chevron(
        pm,
        (x + w - 12.0) * scale,
        (y + h * 0.5) * scale,
        8.0 * scale,
        open,
        hex_color(palette.muted, 255),
    );
    hits.push(HitRegion {
        x,
        y,
        w,
        h,
        action,
        tooltip: None,
    });
}

/// Draw an open `FluentSelect` popup list with `info_surface` selected row + `3×14dp` `accent` bar + checkmark.
#[allow(clippy::too_many_arguments)]
pub fn draw_fluent_select_popup(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    w: f32,
    scale: f32,
    items: &[(String, bool, HitAction)],
    palette: &SemanticPalette,
) {
    draw_fluent_select_popup_with_icons(pm, texts, hits, x, y, w, scale, items, None, palette);
}

/// Draw an open `FluentSelect` popup list, optionally prefixed with `14dp` brand icons.
#[allow(clippy::too_many_arguments)]
pub fn draw_fluent_select_popup_with_icons(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    w: f32,
    scale: f32,
    items: &[(String, bool, HitAction)],
    icon_ctx: Option<(&crate::render::brand_icons::BrandIconPool, bool, &[&str])>,
    palette: &SemanticPalette,
) {
    let row_h = 26.0_f32;
    let pad = 4.0_f32;
    let h = items.len() as f32 * row_h + pad * 2.0;
    let is_dark = palette.name == "dark";
    draw_popup_shadow(pm, [x, y, w, h], 8.0, scale, is_dark);
    draw_card(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    let has_icons = icon_ctx.is_some();
    let text_x = if has_icons { x + 32.0 } else { x + 14.0 };
    let text_w = if has_icons { w - 54.0 } else { w - 36.0 };
    for (idx, (label, selected, action)) in items.iter().enumerate() {
        let ry = y + pad + idx as f32 * row_h;
        if *selected {
            fill_rounded_rect(
                pm,
                (x + pad) * scale,
                ry * scale,
                (w - pad * 2.0) * scale,
                row_h * scale,
                6.0 * scale,
                hex_color(palette.info_surface, 255),
            );
            fill_rounded_rect(
                pm,
                (x + pad + 2.0) * scale,
                (ry + 6.0) * scale,
                3.0 * scale,
                14.0 * scale,
                1.5 * scale,
                hex_color(palette.accent, 255),
            );
            draw_checkmark(
                pm,
                (x + w - 16.0) * scale,
                (ry + row_h * 0.5) * scale,
                10.0 * scale,
                hex_color(palette.accent, 255),
            );
        }
        if let Some((pool, dark, ids)) = icon_ctx {
            let bid = ids.get(idx).copied().unwrap_or("");
            crate::main_window::tab_overview::draw_brand_icon(
                pm,
                pool,
                bid,
                x + 13.0,
                ry + 6.0,
                14.0,
                scale,
                dark,
            );
        }
        push_text(
            texts,
            fit_dp(label, text_w, 12.0),
            text_x,
            ry + 5.0,
            text_w,
            18.0,
            if *selected {
                TextRole::BodyBold
            } else {
                TextRole::Body
            },
            12.0,
            palette.text,
        );
        hits.push(HitRegion {
            x: x + pad,
            y: ry,
            w: w - pad * 2.0,
            h: row_h,
            action: action.clone(),
            tooltip: None,
        });
    }
}

/// Draw a custom smooth `FluentScrollbar` (`mix(bg, muted, 0.44 / 0.78 / 1.0)`).
#[allow(clippy::too_many_arguments)]
pub fn draw_fluent_scrollbar(
    pm: &mut PixmapMut<'_>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    track_h: f32,
    content_h: f32,
    scroll_y: f32,
    scale: f32,
    hovered: bool,
    dragging: bool,
    palette: &SemanticPalette,
) {
    if content_h <= track_h + 1.0 || track_h <= 16.0 {
        return;
    }
    let bar_w = if hovered || dragging { 8.0 } else { 5.0 };
    let bg_rgb = parse_hex_rgb(palette.surface).unwrap_or((28, 30, 36));
    let trough_rgb = parse_hex_rgb(palette.trough).unwrap_or((51, 56, 69));
    let muted_rgb = parse_hex_rgb(palette.muted).unwrap_or((147, 155, 169));
    if hovered || dragging {
        let track_rgb = mix_rgb(bg_rgb, trough_rgb, 0.55);
        fill_rounded_rect(
            pm,
            (x - 1.0) * scale,
            y * scale,
            (bar_w + 2.0) * scale,
            track_h * scale,
            4.0 * scale,
            rgb_color(track_rgb, 255),
        );
    }
    let frac = (track_h / content_h).clamp(0.08, 1.0);
    let thumb_h = (track_h * frac).max(24.0);
    let max_scroll = (content_h - track_h).max(1.0);
    let thumb_y = y + (scroll_y / max_scroll).clamp(0.0, 1.0) * (track_h - thumb_h);
    let alpha = if dragging {
        1.0
    } else if hovered {
        0.78
    } else {
        0.44
    };
    let thumb_rgb = mix_rgb(bg_rgb, muted_rgb, alpha);
    fill_rounded_rect(
        pm,
        x * scale,
        thumb_y * scale,
        bar_w * scale,
        thumb_h * scale,
        (bar_w * 0.5) * scale,
        rgb_color(thumb_rgb, 255),
    );
    hits.push(HitRegion {
        x: x - 4.0,
        y,
        w: 14.0,
        h: track_h,
        action: HitAction::ScrollbarTrack,
        tooltip: None,
    });
}

/// Draw an in-surface `HoverTooltip` (`card` bg, `border_subtle`, `4dp` radius, zero extra HWND).
#[allow(clippy::too_many_arguments)]
pub fn draw_hover_tooltip(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    lines: &[String],
    anchor_x: f32,
    anchor_y: f32,
    win_w: f32,
    win_h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    if lines.is_empty() {
        return;
    }
    let pad_x = 8.0_f32;
    let pad_y = 6.0_f32;
    let line_h = 15.0_f32;
    let max_lw = lines
        .iter()
        .map(|l| estimate_text_width_dp(l, 11.0))
        .fold(40.0_f32, f32::max);
    let tw = (max_lw + pad_x * 2.0).min((win_w - 16.0).max(80.0));
    let th = lines.len() as f32 * line_h + pad_y * 2.0;
    let mut tx = anchor_x + 12.0;
    if tx + tw > win_w - 8.0 {
        tx = (anchor_x - tw - 12.0).max(8.0);
    }
    let mut ty = anchor_y - th - 10.0;
    if ty < 8.0 {
        ty = (anchor_y + 14.0).min((win_h - th - 8.0).max(8.0));
    }
    draw_popup_shadow(pm, [tx, ty, tw, th], 4.0, scale, palette.name == "dark");
    draw_card(
        pm,
        tx * scale,
        ty * scale,
        tw * scale,
        th * scale,
        4.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border_subtle, 255),
    );
    for (i, line) in lines.iter().enumerate() {
        let color = if i == 0 { palette.text } else { palette.muted };
        push_text(
            texts,
            fit_dp(line, tw - pad_x * 2.0, 11.0),
            tx + pad_x,
            ty + pad_y + i as f32 * line_h,
            tw - pad_x * 2.0,
            line_h,
            if i == 0 {
                TextRole::BodyBold
            } else {
                TextRole::Numeric
            },
            11.0,
            color,
        );
    }
}

/// Draw a small secondary action pill button.
#[allow(clippy::too_many_arguments)]
pub fn draw_action_button(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    label: &str,
    active: bool,
    action: HitAction,
    palette: &SemanticPalette,
) {
    let (bg, border, fg) = if active {
        (
            hex_color(palette.button_top, 255),
            hex_color(palette.button_bottom, 255),
            palette.button_text,
        )
    } else {
        (
            hex_color(palette.sec_btn_bg, 255),
            hex_color(palette.sec_btn_border, 255),
            palette.text_secondary,
        )
    };
    draw_card(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        7.0 * scale,
        bg,
        border,
    );
    let clipped = fit_dp(label, w - 10.0, 11.5);
    let tw = estimate_text_width_dp(&clipped, 11.5);
    push_text(
        texts,
        clipped,
        x + ((w - tw) * 0.5).max(4.0),
        y + ((h - 15.0) * 0.5).max(1.0),
        w - 6.0,
        16.0,
        TextRole::Body,
        11.5,
        fg,
    );
    hits.push(HitRegion {
        x,
        y,
        w,
        h,
        action,
        tooltip: None,
    });
}
