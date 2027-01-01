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
use crate::render::icons::draw_chevron_vertical;
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::win32_sys::dwrite::TextRole;

pub(crate) const RAIL_LABELS: [&str; 9] = [
    "概览",
    "Token 统计",
    "用量历史",
    "Agent 接入",
    "设置",
    "Token Plan Monitor",
    "展开侧边栏",
    "立即刷新",
    "切换主题",
];

pub(crate) const RAIL_TOOLTIP_MIN_ALPHA_T: f32 = 0.35;
pub(crate) const RAIL_TOOLTIP_SLIDE_DP: f32 = 2.0;

#[derive(Debug, Clone)]
pub(crate) struct RailTooltipSpec {
    pub rect: [f32; 4],
    pub label: &'static str,
}

pub(crate) fn rail_tooltip_width_dp(label: &str, max_tw: f32) -> f32 {
    (estimate_text_width_dp(label, 11.0) * 1.15 + 22.0)
        .ceil()
        .clamp(44.0, max_tw)
}

pub(crate) fn layout_rail_tooltip(
    layout: &crate::main_window::sidebar_layout::ShellLayout,
    sb: &crate::main_window::sidebar_anim::SidebarState,
) -> Option<RailTooltipSpec> {
    use crate::main_window::sidebar_layout::{
        footer_expand_rect, footer_refresh_rect, footer_theme_rect, nav_item_rect, rail_lockup_rect,
    };
    let a = sb.tooltip_alpha();
    let (true, Some(idx)) = (sb.effective_collapsed(), sb.tooltip_item_idx()) else {
        return None;
    };
    if a < RAIL_TOOLTIP_MIN_ALPHA_T
        || layout.show_expanded_labels()
        || idx as usize >= RAIL_LABELS.len()
    {
        return None;
    }
    let anchor = match idx {
        0..=4 => nav_item_rect(layout, idx as usize),
        5 => rail_lockup_rect(layout),
        6 => footer_expand_rect(layout).unwrap_or_else(|| rail_lockup_rect(layout)),
        7 => footer_refresh_rect(layout),
        _ => footer_theme_rect(layout),
    };
    let label = RAIL_LABELS[idx as usize];
    let tw = rail_tooltip_width_dp(label, (layout.win_w - layout.sidebar_w - 16.0).max(44.0));
    let sn = ((a - RAIL_TOOLTIP_MIN_ALPHA_T) / (1.0 - RAIL_TOOLTIP_MIN_ALPHA_T)).clamp(0.0, 1.0);
    let ty = (anchor[1] + (anchor[3] - 24.0) * 0.5 + (1.0 - sn) * RAIL_TOOLTIP_SLIDE_DP)
        .clamp(8.0, (layout.win_h - 32.0).max(8.0));
    Some(RailTooltipSpec {
        rect: [layout.sidebar_w + 6.0, ty, tw, 24.0],
        label,
    })
}

/// Draw a D-37 macOS Sequoia Inset Grouped card (`12dp`, `card_top -> card_bottom`, `0` dark shadow).
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_inset_group_card(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    draw_inset_group_card_inner(pm, x, y, w, h, scale, palette, false);
}

/// Focused variant of `draw_inset_group_card` with an accent border.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_inset_group_card_accent(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    draw_inset_group_card_inner(pm, x, y, w, h, scale, palette, true);
}

#[allow(clippy::too_many_arguments)]
fn draw_inset_group_card_inner(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &SemanticPalette,
    focused: bool,
) {
    use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
    let is_dark = palette.name == "dark";
    let soft = SoftMainTokens::resolve(is_dark);
    let border = if focused {
        [
            rgba_color(soft.selected_acc_border),
            rgba_color(soft.selected_acc_border),
        ]
    } else {
        [
            rgba_color(soft.card_border_top),
            rgba_color(soft.card_border_bottom),
        ]
    };
    let r = 12.0 * scale;
    crate::render::gradients::draw_soft_card(
        pm,
        [x * scale, y * scale, w * scale, h * scale, r],
        [
            hex_color(palette.card_top, 255),
            hex_color(palette.card_bottom, 255),
        ],
        border,
        is_dark,
    );
    crate::render::canvas_chrome::stroke_soft_top_rim(
        pm,
        x * scale,
        y * scale + 1.0,
        w * scale,
        r,
        rgba_color(soft.card_top_rim),
    );
}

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
    use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
    let is_dark = palette.name == "dark";
    let soft = SoftMainTokens::resolve(is_dark);
    let track_bg = rgba_color(soft.seg_track_bg);
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        radius * scale,
        track_bg,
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
        let hit_h = inner_h.max(24.0);
        hits.push(HitRegion {
            x: sx,
            y: sy - (hit_h - inner_h) * 0.5,
            w: seg_w.max(24.0),
            h: hit_h,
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
    let soft = crate::render::surface_tokens::SoftMainTokens::resolve(palette.name == "dark");
    let border = if open {
        crate::render::surface_tokens::rgba_color(soft.focus_ring)
    } else {
        crate::render::surface_tokens::rgba_color(soft.field_outline)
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
        x: x - 12.0,
        y,
        w: 24.0,
        h: track_h.max(24.0),
        action: HitAction::ScrollbarTrack,
        tooltip: None,
    });
}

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
        let soft = crate::render::surface_tokens::SoftMainTokens::resolve(palette.name == "dark");
        (
            rgb_color(rgb, 255),
            crate::render::surface_tokens::rgba_color(soft.sec_btn_border),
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
    let clipped = fit_dp(label, w - 10.0, 11.0);
    push_text_centered(
        texts,
        clipped,
        x + 3.0,
        y + ((h - 15.0) * 0.5).max(1.0),
        (w - 6.0).max(4.0),
        16.0,
        TextRole::Body,
        11.0,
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
