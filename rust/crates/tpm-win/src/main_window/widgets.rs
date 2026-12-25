#![forbid(unsafe_code)]

//! Reusable `tiny-skia` UI widgets extracted from `controls.rs` to keep every file `<= 600 LOC`.
//! Re-exported from `controls.rs` so callers share a single import path.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, push_text, push_text_centered, HitAction, HitRegion,
    TextBufItem,
};
use crate::render::canvas::{draw_card, fill_rounded_rect, hex_color, rgb_color};
use crate::render::icons::{draw_checkmark, draw_chevron_vertical};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::win32_sys::dwrite::TextRole;

pub(crate) fn seg_group_of(action: &HitAction) -> Option<u32> {
    match action {
        HitAction::SelectOverviewMode(_) => Some(1),
        HitAction::SelectPlan(_) => Some(2),
        HitAction::SelectTokenRange(_) => Some(3),
        HitAction::SelectTokenSort(_) => Some(4),
        HitAction::ToggleSparklineMode(_) => Some(5),
        HitAction::SelectHistoryMode(_) => Some(6),
        HitAction::SelectHistoryRange(_) => Some(7),
        HitAction::SelectHistoryWindowKind(_) => Some(8),
        HitAction::SelectSettingsSubtab(_) => Some(9),
        _ => None,
    }
}

pub(super) fn draw_popup_shadow(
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

/// Draw a `SegmentedBar` (`32dp` height, `10dp` radius for nav) with optional `14dp` leading brand icons.
#[inline(never)]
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
    icon_ctx: Option<(&crate::render::brand_icons::BrandIconPool, bool, &[&str])>,
    palette: &SemanticPalette,
) {
    let is_dark = palette.name == "dark";
    let track_bg = if is_dark {
        tiny_skia::Color::from_rgba8(0, 0, 0, 72)
    } else {
        tiny_skia::Color::from_rgba8(15, 23, 42, 14)
    };
    let track_bd = if is_dark {
        tiny_skia::Color::from_rgba8(255, 255, 255, 16)
    } else {
        tiny_skia::Color::from_rgba8(15, 23, 42, 20)
    };
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        radius * scale,
        track_bg,
    );
    crate::render::canvas::stroke_rounded_rect(
        pm,
        x * scale + 0.5,
        y * scale + 0.5,
        (w * scale - 1.0).max(0.0),
        (h * scale - 1.0).max(0.0),
        (radius * scale - 0.5).max(0.0),
        1.0,
        track_bd,
    );
    let count = items.len().max(1);
    let pad = 3.0_f32;
    let inner_w = (w - pad * 2.0).max(1.0);
    let seg_w = inner_w / count as f32;
    let inner_h = (h - pad * 2.0).max(1.0);
    let thumb_r = (radius - pad).max(4.0);
    let icon_dp = 14.0_f32;

    let is_nav = items
        .first()
        .is_some_and(|(_, a)| matches!(a, HitAction::SwitchTab(_)));
    let thumb_pos = if is_nav {
        crate::main_window::anim::frame_nav_thumb(active_idx)
    } else if let Some(gk) = items
        .first()
        .and_then(|(_, a)| crate::main_window::anim::seg_group_of(a))
    {
        crate::main_window::anim::frame_sub_thumb(gk, active_idx).unwrap_or(active_idx as f32)
    } else {
        active_idx as f32
    };
    let thumb_pos = thumb_pos.clamp(0.0, count.saturating_sub(1) as f32);

    // Draw non-active hover fills beneath the sliding capsule thumb.
    let seg_hover_rgb = parse_hex_rgb(palette.seg_hover).unwrap_or((60, 65, 76));
    let track_rgb = parse_hex_rgb(palette.seg_track).unwrap_or((30, 32, 38));
    for (idx, (_, action)) in items.iter().enumerate() {
        let (ht, _) = crate::main_window::anim::frame_hover_press(action);
        let eff_h = if hover_idx == Some(idx) { 1.0 } else { ht };
        if idx != active_idx && eff_h > 0.01 {
            let sx = x + pad + idx as f32 * seg_w;
            let sy = y + pad;
            let col = rgb_color(
                mix_rgb(track_rgb, seg_hover_rgb, eff_h),
                (180.0 * eff_h) as u8,
            );
            fill_rounded_rect(
                pm,
                sx * scale,
                sy * scale,
                seg_w * scale,
                inner_h * scale,
                thumb_r * scale,
                col,
            );
        }
    }

    // Draw single sliding capsule thumb with vertical 2-stop gradient and 1px specular rim.
    let active_press = items.get(active_idx).map_or(0.0, |(_, a)| {
        crate::main_window::anim::frame_hover_press(a).1
    });
    crate::main_window::render_sync::draw_seg_thumb(
        pm,
        x + pad + thumb_pos * seg_w,
        y + pad,
        seg_w,
        inner_h,
        thumb_r,
        active_press,
        scale,
        palette,
    );

    for (idx, (label, action)) in items.iter().enumerate() {
        let sx = x + pad + idx as f32 * seg_w;
        let sy = y + pad;
        let font_dp = if h <= 24.0 { 11.0 } else { 12.0 };
        let has_icon = icon_ctx.is_some_and(|(_, _, ids)| {
            ids.get(idx).is_some_and(|id| !id.is_empty()) && seg_w >= icon_dp + 28.0
        });
        let icon_reserve = if has_icon { icon_dp + 4.0 } else { 0.0 };
        let clipped = fit_dp(label, (seg_w - 8.0 - icon_reserve).max(14.0), font_dp);
        let tw = estimate_text_width_dp(&clipped, font_dp);
        let content_tot = icon_reserve + tw;
        let start_x = sx + ((seg_w - content_tot) * 0.5).max(4.0);
        let tx = if let Some((pool, is_dark, ids)) = icon_ctx {
            if has_icon {
                let bid = ids.get(idx).copied().unwrap_or("");
                let iy = sy + (inner_h - icon_dp) * 0.5;
                draw_resolved_icon_dp(
                    pm,
                    pool,
                    IconRef::resolve(bid),
                    start_x,
                    iy,
                    icon_dp,
                    scale,
                    is_dark,
                );
                start_x + icon_dp + 4.0
            } else {
                start_x
            }
        } else {
            start_x
        };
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
            (seg_w - 4.0 - icon_reserve).max(14.0),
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

/// Draw a `FluentSelect` trigger box with downward `▾` (`▴` when open) and optional `14dp` leading icon.
#[inline(never)]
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
    leading_icon: Option<(&crate::render::brand_icons::BrandIconPool, bool, &str)>,
    open: bool,
    hovered: bool,
    action: HitAction,
    palette: &SemanticPalette,
) {
    let (anim_hov, press_t) = crate::main_window::anim::frame_hover_press(&action);
    let eff_hov = if hovered { 1.0 } else { anim_hov };
    let field_rgb = parse_hex_rgb(palette.field).unwrap_or((31, 34, 41));
    let hover_rgb = parse_hex_rgb(palette.hover).unwrap_or((47, 51, 62));
    let pressed_rgb = parse_hex_rgb(palette.pressed).unwrap_or((56, 61, 74));
    let fill = if press_t > 0.05 {
        rgb_color(mix_rgb(field_rgb, pressed_rgb, press_t.min(1.0)), 255)
    } else if eff_hov > 0.01 {
        rgb_color(mix_rgb(field_rgb, hover_rgb, 0.65 * eff_hov), 255)
    } else {
        rgb_color(field_rgb, 255)
    };
    let border = if open {
        hex_color(palette.focus, 255)
    } else {
        hex_color(palette.field_outline, 255)
    };
    let inset = crate::main_window::anim::press_inset_px(press_t, scale);
    draw_card(
        pm,
        x * scale + inset,
        y * scale + inset,
        (w * scale - inset * 2.0).max(2.0),
        (h * scale - inset * 2.0).max(2.0),
        (8.0 * scale - inset).max(3.0),
        fill,
        border,
    );
    let icon_pad = if let Some((pool, is_dark, bid)) = leading_icon {
        draw_resolved_icon_dp(
            pm,
            pool,
            IconRef::resolve(bid),
            x + 8.0,
            y + (h - 14.0) * 0.5,
            14.0,
            scale,
            is_dark,
        );
        19.0
    } else {
        0.0
    };
    push_text(
        texts,
        fit_dp(label, (w - 28.0 - icon_pad).max(18.0), 12.0),
        x + 10.0 + icon_pad,
        y + ((h - 16.0) * 0.5).max(1.0),
        (w - 26.0 - icon_pad).max(18.0),
        18.0,
        TextRole::Body,
        12.0,
        palette.text,
    );
    draw_chevron_vertical(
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

/// Draw an open `FluentSelect` popup list with `info_surface` selected row + `3×14dp` `accent` bar + checkmark,
/// optionally prefixed with `14dp` brand icons.
#[inline(never)]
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
            if let Some(bid) = ids.get(idx).copied().filter(|s| !s.is_empty()) {
                draw_resolved_icon_dp(
                    pm,
                    pool,
                    IconRef::resolve(bid),
                    x + 13.0,
                    ry + 6.0,
                    14.0,
                    scale,
                    dark,
                );
            }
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
    let anim_ht = crate::main_window::anim::frame_scrollbar_hover(hovered || dragging);
    let ht = if dragging {
        1.0
    } else {
        anim_ht.clamp(0.0, 1.0)
    };
    let bar_w = 5.0 + 3.0 * ht;
    let bg_rgb = parse_hex_rgb(palette.surface).unwrap_or((28, 30, 36));
    let trough_rgb = parse_hex_rgb(palette.trough).unwrap_or((51, 56, 69));
    let muted_rgb = parse_hex_rgb(palette.muted).unwrap_or((147, 155, 169));
    if ht > 0.05 || dragging {
        let track_rgb = mix_rgb(bg_rgb, trough_rgb, 0.55 * ht);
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
    let idle_alpha = if palette.name == "dark" { 0.62 } else { 0.65 };
    let alpha = if dragging {
        1.0
    } else {
        idle_alpha + (0.82 - idle_alpha) * ht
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

pub use crate::main_window::chrome::draw_hover_tooltip;

/// Draw a small secondary action pill button.
#[inline(never)]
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
    let (hover_t, press_t) = crate::main_window::anim::frame_hover_press(&action);
    let (bg, border, fg) = if active {
        let base_bg = parse_hex_rgb(palette.button_top).unwrap_or((0, 122, 255));
        let bd_rgb = parse_hex_rgb(palette.button_bottom).unwrap_or((0, 98, 204));
        let rgb = if press_t > 0.05 {
            mix_rgb(base_bg, bd_rgb, 0.65 * press_t.min(1.0))
        } else if hover_t > 0.01 {
            mix_rgb(base_bg, (255, 255, 255), 0.12 * hover_t)
        } else {
            base_bg
        };
        (
            rgb_color(rgb, 255),
            rgb_color(bd_rgb, 255),
            palette.button_text,
        )
    } else {
        let base_bg = parse_hex_rgb(palette.sec_btn_bg).unwrap_or((240, 242, 245));
        let hov_rgb = parse_hex_rgb(palette.hover).unwrap_or((229, 231, 235));
        let prs_rgb = parse_hex_rgb(palette.pressed).unwrap_or((216, 220, 227));
        let rgb = if press_t > 0.05 {
            mix_rgb(base_bg, prs_rgb, press_t.min(1.0))
        } else if hover_t > 0.01 {
            mix_rgb(base_bg, hov_rgb, hover_t)
        } else {
            base_bg
        };
        (
            rgb_color(rgb, 255),
            hex_color(palette.sec_btn_border, 255),
            palette.text_secondary,
        )
    };
    let inset = crate::main_window::anim::press_inset_px(press_t, scale);
    draw_card(
        pm,
        x * scale + inset,
        y * scale + inset,
        (w * scale - inset * 2.0).max(2.0),
        (h * scale - inset * 2.0).max(2.0),
        (8.0 * scale - inset).max(3.0),
        bg,
        border,
    );
    let clipped = fit_dp(label, w - 10.0, 11.5);
    push_text_centered(
        texts,
        clipped,
        x + 3.0,
        y + ((h - 15.0) * 0.5).max(1.0),
        (w - 6.0).max(4.0),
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
