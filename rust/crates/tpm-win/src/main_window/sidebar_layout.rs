#![forbid(unsafe_code)]

//! L3 `SideNavSpec`, single-source `ShellLayout`, and exact sidebar rect/hit geometry for Wave R9.

use tpm_core::presentation::{chrome_button_size, tokens};

use crate::main_window::body_clip::SETTINGS_SUBTAB_BAR_H_DP;
use crate::main_window::controls::HitAction;
use crate::render::layout_kit::Space;
use crate::render::menu_icons::MenuIconKind;
use crate::state_m3::MainTab;

/// L3 sidebar geometry specification derived from `tpm_core::presentation::tokens`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SideNavSpec {
    pub expanded_w: f32,
    pub rail_w: f32,
    pub auto_collapse_w: f32,
    pub auto_restore_w: f32,
    pub item_h: f32,
    pub item_r: f32,
    pub pad_x: f32,
    pub icon_exp: f32,
    pub icon_rail: f32,
    pub indicator_w: f32,
    pub indicator_h: f32,
    pub focus_w: f32,
    pub lockup_icon: f32,
    pub footer_btn_h: f32,
}

pub const SIDE_NAV_SPEC: SideNavSpec = SideNavSpec {
    expanded_w: tokens::SIDEBAR_EXPANDED_W_DP as f32,
    rail_w: tokens::SIDEBAR_RAIL_W_DP as f32,
    auto_collapse_w: tokens::SIDEBAR_AUTO_COLLAPSE_W_DP as f32,
    auto_restore_w: tokens::SIDEBAR_AUTO_RESTORE_W_DP as f32,
    item_h: tokens::SIDEBAR_ITEM_H_DP as f32,
    item_r: tokens::SIDEBAR_ITEM_R_DP as f32,
    pad_x: tokens::SIDEBAR_PAD_X_DP as f32,
    icon_exp: tokens::SIDEBAR_ICON_EXP_DP as f32,
    icon_rail: tokens::SIDEBAR_ICON_RAIL_DP as f32,
    indicator_w: tokens::SIDEBAR_INDICATOR_W_DP as f32,
    indicator_h: tokens::SIDEBAR_INDICATOR_H_DP as f32,
    focus_w: tokens::SIDEBAR_FOCUS_W_DP as f32,
    lockup_icon: tokens::SIDEBAR_LOCKUP_ICON_DP as f32,
    footer_btn_h: tokens::SIDEBAR_FOOTER_BTN_H_DP as f32,
};

pub const APP_VERSION_LABEL: &str = concat!("v", env!("CARGO_PKG_VERSION"));

/// Single source of truth for main-window sidebar, right caption, drag zones, and body clip.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ShellLayout {
    pub win_w: f32,
    pub win_h: f32,
    pub sidebar_w: f32,
    pub target_sidebar_w: f32,
    pub pane_x: f32,
    pub pane_w: f32,
    pub caption_h: f32,
    pub caption_btn_w: f32,
    pub edge_lip_px: i32,
    pub content_x: f32,
    pub content_w: f32,
    pub body_y: f32,
    pub clip_top: f32,
    pub viewport_bottom: f32,
    pub collapse_btn: Option<[f32; 4]>,
}

impl ShellLayout {
    pub fn compute(
        win_w: f32,
        win_h: f32,
        sidebar_w: f32,
        target_sidebar_w: f32,
        tab: MainTab,
    ) -> Self {
        let cm = chrome_button_size(f64::from(win_w));
        let caption_h = cm.height_dp as f32;
        let caption_btn_w = cm.width_dp as f32;
        let sb_w = sidebar_w.clamp(SIDE_NAV_SPEC.rail_w, SIDE_NAV_SPEC.expanded_w);
        let tgt_w = target_sidebar_w.clamp(SIDE_NAV_SPEC.rail_w, SIDE_NAV_SPEC.expanded_w);
        let pad = Space::CONTENT_PAD_X_DP;
        let body_y = caption_h;
        let clip_top = if tab == MainTab::Settings {
            body_y + SETTINGS_SUBTAB_BAR_H_DP
        } else {
            body_y
        };
        let viewport_bottom = (win_h - 8.0).max(clip_top + 40.0);
        let collapse_btn =
            (sb_w >= 132.0).then_some([sb_w - SIDE_NAV_SPEC.pad_x - 24.0, 12.0, 24.0, 24.0]);
        Self {
            win_w,
            win_h,
            sidebar_w: sb_w,
            target_sidebar_w: tgt_w,
            pane_x: sb_w,
            pane_w: (win_w - sb_w).max(180.0),
            caption_h,
            caption_btn_w,
            edge_lip_px: cm.edge_lip_px,
            content_x: sb_w + pad,
            content_w: (win_w - tgt_w - 2.0 * pad).max(180.0),
            body_y,
            clip_top,
            viewport_bottom,
            collapse_btn,
        }
    }

    pub const fn show_expanded_labels(&self) -> bool {
        self.sidebar_w >= 132.0
    }

    pub fn viewport_h(&self) -> f32 {
        (self.viewport_bottom - self.body_y).max(40.0)
    }

    pub fn caption_buttons_left(&self) -> f32 {
        (self.win_w - 3.0 * self.caption_btn_w).max(self.sidebar_w)
    }

    /// Client-side double-click maximize zone (never returns `HTCAPTION` in `WM_NCHITTEST`).
    pub fn is_caption_dblclk_zone(&self, x_dp: f32, y_dp: f32) -> bool {
        if !(0.0..=self.caption_h).contains(&y_dp)
            || x_dp < 0.0
            || x_dp >= self.caption_buttons_left()
        {
            return false;
        }
        !self.collapse_btn.is_some_and(|r| in_rect(x_dp, y_dp, r))
    }

    pub fn is_caption_drag_zone(&self, x_dp: f32, y_dp: f32, is_maximized: bool) -> bool {
        !is_maximized && self.is_caption_dblclk_zone(x_dp, y_dp)
    }

    /// Exact 3-button Win11 caption hit-test (`—`, `□`, `×`; no theme button).
    pub fn hit_chrome_button(&self, x_dp: f32, y_dp: f32, scale: f32) -> Option<HitAction> {
        let bw = self.caption_btn_w;
        let bh = self.caption_h;
        let w = self.win_w;
        let lip = self.edge_lip_px as f32 / scale.max(0.5);
        if x_dp >= w - bw && x_dp <= w - lip && y_dp >= lip && y_dp <= bh {
            Some(HitAction::ChromeClose)
        } else if x_dp >= w - 2.0 * bw && x_dp < w - bw && y_dp >= 0.0 && y_dp <= bh {
            Some(HitAction::ChromeMaximize)
        } else if x_dp >= w - 3.0 * bw && x_dp < w - 2.0 * bw && y_dp >= 0.0 && y_dp <= bh {
            Some(HitAction::ChromeMinimize)
        } else {
            None
        }
    }
}

pub(crate) fn in_rect(x: f32, y: f32, r: [f32; 4]) -> bool {
    x >= r[0] && x <= r[0] + r[2] && y >= r[1] && y <= r[1] + r[3]
}

pub(crate) fn nav_icon(tab: MainTab) -> MenuIconKind {
    match tab {
        MainTab::Overview => MenuIconKind::Details,
        MainTab::Tokens => MenuIconKind::Metered,
        MainTab::History => MenuIconKind::History,
        MainTab::Hookup => MenuIconKind::Link,
        MainTab::Settings => MenuIconKind::Settings,
    }
}

/// Top Y of navigation item `idx` (`0..=4`); guaranteed non-overlapping down to `340dp`.
pub(crate) fn nav_item_y(idx: usize, expanded_labels: bool) -> f32 {
    if expanded_labels {
        match idx {
            0 => 66.0,
            1 => 102.0,
            2 => 138.0,
            3 => 202.0,
            _ => 238.0,
        }
    } else {
        match idx {
            0 => 42.0,
            1 => 78.0,
            2 => 114.0,
            3 => 157.0,
            _ => 193.0,
        }
    }
}

pub(crate) fn nav_divider_y(expanded_labels: bool) -> f32 {
    if expanded_labels {
        178.0
    } else {
        152.0
    }
}

pub(crate) fn footer_divider_y(h_dp: f32, expanded_labels: bool) -> f32 {
    h_dp - if expanded_labels { 62.0 } else { 108.0 }
}

pub(crate) fn nav_item_rect(layout: &ShellLayout, idx: usize) -> [f32; 4] {
    let px = SIDE_NAV_SPEC.pad_x;
    let w = (layout.sidebar_w - px * 2.0).max(24.0);
    [
        px,
        nav_item_y(idx, layout.show_expanded_labels()),
        w,
        SIDE_NAV_SPEC.item_h,
    ]
}

pub(crate) fn footer_expand_rect(layout: &ShellLayout) -> Option<[f32; 4]> {
    (!layout.show_expanded_labels()).then_some([
        SIDE_NAV_SPEC.pad_x,
        layout.win_h - 102.0,
        (layout.sidebar_w - 16.0).max(24.0),
        SIDE_NAV_SPEC.footer_btn_h,
    ])
}

pub(crate) fn footer_refresh_rect(layout: &ShellLayout) -> [f32; 4] {
    if layout.show_expanded_labels() {
        [
            SIDE_NAV_SPEC.pad_x,
            layout.win_h - 56.0,
            (layout.sidebar_w - 58.0).max(24.0),
            SIDE_NAV_SPEC.footer_btn_h,
        ]
    } else {
        [
            SIDE_NAV_SPEC.pad_x,
            layout.win_h - 68.0,
            (layout.sidebar_w - 16.0).max(24.0),
            SIDE_NAV_SPEC.footer_btn_h,
        ]
    }
}

pub(crate) fn footer_theme_rect(layout: &ShellLayout) -> [f32; 4] {
    if layout.show_expanded_labels() {
        [
            layout.sidebar_w - 44.0,
            layout.win_h - 56.0,
            36.0,
            SIDE_NAV_SPEC.footer_btn_h,
        ]
    } else {
        [
            SIDE_NAV_SPEC.pad_x,
            layout.win_h - 34.0,
            (layout.sidebar_w - 16.0).max(24.0),
            SIDE_NAV_SPEC.footer_btn_h,
        ]
    }
}

pub(crate) fn footer_version_rect(layout: &ShellLayout) -> Option<[f32; 4]> {
    layout.show_expanded_labels().then_some([
        SIDE_NAV_SPEC.pad_x,
        layout.win_h - 24.0,
        (layout.sidebar_w - 16.0).max(24.0),
        20.0,
    ])
}

pub(crate) fn rail_lockup_rect(layout: &ShellLayout) -> [f32; 4] {
    [
        ((layout.sidebar_w - 32.0) * 0.5).max(SIDE_NAV_SPEC.pad_x),
        8.0,
        32.0,
        32.0,
    ]
}

/// Map a Rail-mode pointer position to tooltip item index (`0..=8`).
pub(crate) fn hit_rail_tooltip_item(layout: &ShellLayout, x_dp: f32, y_dp: f32) -> Option<u8> {
    if layout.show_expanded_labels() || x_dp < 0.0 || x_dp > layout.sidebar_w {
        return None;
    }
    for i in 0..5usize {
        if in_rect(x_dp, y_dp, nav_item_rect(layout, i)) {
            return Some(i as u8);
        }
    }
    if in_rect(x_dp, y_dp, rail_lockup_rect(layout)) {
        return Some(5);
    }
    if footer_expand_rect(layout).is_some_and(|r| in_rect(x_dp, y_dp, r)) {
        return Some(6);
    }
    if in_rect(x_dp, y_dp, footer_refresh_rect(layout)) {
        return Some(7);
    }
    if in_rect(x_dp, y_dp, footer_theme_rect(layout)) {
        return Some(8);
    }
    None
}

/// Geometry of keyboard focus slot `0..=8` (`8` = version, hidden in Rail).
pub(crate) fn focus_slot_rect(layout: &ShellLayout, slot: u8) -> Option<[f32; 4]> {
    match slot {
        0..=4 => Some(nav_item_rect(layout, slot as usize)),
        5 => layout.collapse_btn.or_else(|| footer_expand_rect(layout)),
        6 => Some(footer_refresh_rect(layout)),
        7 => Some(footer_theme_rect(layout)),
        8 => footer_version_rect(layout),
        _ => None,
    }
}

const RAIL_LABELS: [&str; 9] = [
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

fn rail_tooltip_width_dp(label: &str, max_tw: f32) -> f32 {
    let est = crate::main_window::controls::estimate_text_width_dp(label, 11.0);
    (est * 1.15 + 22.0).ceil().clamp(44.0, max_tw)
}

/// In-surface `tiny-skia` Rail tooltip overlay (`+0` GDI / `+0` HWND).
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_rail_tooltip(
    pm: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<crate::main_window::controls::TextBufItem>,
    layout: &ShellLayout,
    sidebar: &crate::main_window::sidebar_anim::SidebarState,
    scale: f32,
    pal: &tpm_core::presentation::SemanticPalette,
) {
    use crate::main_window::controls::{draw_popup_shadow, fit_dp, push_text_centered};
    use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
    use crate::win32_sys::dwrite::TextRole;

    let alpha_t = sidebar.tooltip_alpha();
    let (true, Some(idx)) = (sidebar.effective_collapsed(), sidebar.tooltip_item_idx()) else {
        return;
    };
    if alpha_t <= 0.01 || layout.show_expanded_labels() || idx as usize >= RAIL_LABELS.len() {
        return;
    }
    let anchor = match idx {
        0..=4 => nav_item_rect(layout, idx as usize),
        5 => rail_lockup_rect(layout),
        6 => footer_expand_rect(layout).unwrap_or_else(|| rail_lockup_rect(layout)),
        7 => footer_refresh_rect(layout),
        _ => footer_theme_rect(layout),
    };
    let label = RAIL_LABELS[idx as usize];
    let max_tw = (layout.win_w - layout.sidebar_w - 16.0).max(44.0);
    let tw = rail_tooltip_width_dp(label, max_tw);
    let th = 24.0_f32;
    let tx = layout.sidebar_w + 6.0;
    let ty = (anchor[1] + (anchor[3] - th) * 0.5).clamp(8.0, (layout.win_h - th - 8.0).max(8.0));
    let a = (alpha_t.clamp(0.0, 1.0) * 255.0).round() as u8;
    draw_popup_shadow(pm, [tx, ty, tw, th], 6.0, scale, pal.name == "dark");
    fill_rounded_rect(
        pm,
        tx * scale,
        ty * scale,
        tw * scale,
        th * scale,
        6.0 * scale,
        hex_color(pal.card, a),
    );
    stroke_rounded_rect(
        pm,
        tx * scale + 0.5,
        ty * scale + 0.5,
        (tw * scale - 1.0).max(2.0),
        (th * scale - 1.0).max(2.0),
        6.0 * scale,
        1.0,
        hex_color(pal.border_subtle, a),
    );
    if a >= 96 {
        let text_w = (tw - 14.0).max(20.0);
        push_text_centered(
            texts,
            fit_dp(label, text_w, 11.0),
            tx + 7.0,
            ty + 5.0,
            text_w,
            14.0,
            TextRole::BodyBold,
            11.0,
            pal.text,
        );
    }
}

/// Static text/placeholder preview clamped to `[sidebar_w_dp, w_dp]` while transitions hide native `EDIT` HWNDs (`H-2`).
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_static_edit_previews(
    texts: &mut Vec<crate::main_window::controls::TextBufItem>,
    edits: &[crate::win32_sys::edit_host::EditFieldSpec],
    sidebar_w_dp: f32,
    w_dp: f32,
    clip_top_dp: f32,
    viewport_bottom_dp: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) {
    use crate::main_window::controls::{fit_dp, push_text};
    use crate::win32_sys::dwrite::TextRole;

    let min_x_px = sidebar_w_dp * scale;
    let max_x_px = w_dp * scale;
    let min_y_px = clip_top_dp * scale;
    let max_y_px = viewport_bottom_dp * scale;
    for spec in edits {
        if !spec.visible || spec.w_px <= 4 || spec.h_px <= 4 {
            continue;
        }
        let fx = spec.x_px as f32;
        let fy = spec.y_px as f32;
        let fw = spec.w_px as f32;
        let fh = spec.h_px as f32;
        if fx + fw <= min_x_px || fx >= max_x_px || fy < min_y_px || fy + fh > max_y_px {
            continue;
        }
        let (label, color_hex) = if !spec.value.is_empty() {
            if spec.password && !spec.revealed {
                ("••••••".to_string(), palette.text)
            } else {
                (spec.value.clone(), palette.text)
            }
        } else if !spec.placeholder.is_empty() {
            (spec.placeholder.clone(), palette.muted)
        } else {
            continue;
        };
        let draw_x = (fx / scale + 1.0).max(sidebar_w_dp + 1.0);
        let right_dp = ((fx + fw) / scale - 3.0).min(w_dp - 4.0);
        let mw_dp = right_dp - draw_x;
        if mw_dp < 8.0 {
            continue;
        }
        push_text(
            texts,
            fit_dp(&label, mw_dp, 12.0),
            draw_x,
            fy / scale + ((fh / scale - 16.0) * 0.5).max(0.0),
            mw_dp,
            16.0,
            TextRole::Body,
            12.0,
            color_hex,
        );
    }
}

pub(crate) fn draw_focused_edit_outline(
    pm: &mut tiny_skia::PixmapMut<'_>,
    edits: &[crate::win32_sys::edit_host::EditFieldSpec],
    focused_id: Option<u16>,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) {
    let Some(fid) = focused_id else {
        return;
    };
    let Some(spec) = edits.iter().find(|s| s.id == fid && s.visible) else {
        return;
    };
    let ring_w = if spec.frame_w_px > 0 {
        spec.frame_w_px as f32
    } else {
        spec.w_px as f32 + 16.0 * scale
    };
    crate::render::canvas::stroke_rounded_rect(
        pm,
        spec.x_px as f32 - 8.0 * scale,
        spec.y_px as f32 - 5.0 * scale,
        ring_w,
        spec.h_px as f32 + 10.0 * scale,
        7.0 * scale,
        1.5,
        crate::render::canvas::hex_color(palette.focus, 255),
    );
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shell_layout_and_hit_zones_match_frozen_spec() {
        assert_eq!(SIDE_NAV_SPEC.expanded_w, 184.0);
        assert_eq!(SIDE_NAV_SPEC.rail_w, 56.0);
        assert_eq!(SIDE_NAV_SPEC.auto_collapse_w, 800.0);
        assert_eq!(SIDE_NAV_SPEC.auto_restore_w, 840.0);
        let exp = ShellLayout::compute(920.0, 640.0, 184.0, 184.0, MainTab::Overview);
        assert_eq!(
            (exp.content_x, exp.content_w, exp.body_y, exp.clip_top),
            (200.0, 704.0, 32.0, 32.0)
        );
        let cb = exp.collapse_btn.unwrap_or([0.0; 4]);
        assert!(!exp.is_caption_dblclk_zone(cb[0] + 4.0, cb[1] + 4.0));
        assert!(!exp.is_caption_drag_zone(cb[0] + 4.0, cb[1] + 4.0, false));
        assert!(exp.is_caption_drag_zone(exp.pane_x + 40.0, 16.0, false));
        assert!(!exp.is_caption_drag_zone(exp.pane_x + 40.0, 16.0, true));
        assert!(!exp.is_caption_dblclk_zone(exp.caption_buttons_left() + 4.0, 16.0));
        assert_eq!(
            exp.hit_chrome_button(920.0 - 10.0, 16.0, 1.0),
            Some(HitAction::ChromeClose)
        );
        assert_eq!(
            exp.hit_chrome_button(920.0 - 60.0, 16.0, 1.0),
            Some(HitAction::ChromeMaximize)
        );
        assert_eq!(
            exp.hit_chrome_button(920.0 - 110.0, 16.0, 1.0),
            Some(HitAction::ChromeMinimize)
        );
        assert_eq!(exp.hit_chrome_button(920.0 - 160.0, 16.0, 1.0), None);

        let hk = ShellLayout::compute(640.0, 340.0, 56.0, 56.0, MainTab::Hookup);
        let st = ShellLayout::compute(640.0, 340.0, 56.0, 56.0, MainTab::Settings);
        assert_eq!(
            (hk.clip_top, st.clip_top, hk.content_w),
            (32.0, 78.0, 552.0)
        );
        assert!(nav_item_y(4, false) + SIDE_NAV_SPEC.item_h < footer_divider_y(340.0, false));
        assert!(nav_item_y(4, true) + SIDE_NAV_SPEC.item_h < footer_divider_y(340.0, true));
        for slot in 0..8u8 {
            if let Some(r) = focus_slot_rect(&hk, slot) {
                assert!(r[0] >= 8.0, "rail slot {slot} left edge {} < 8dp", r[0]);
            }
        }
        assert!(focus_slot_rect(&hk, 8).is_none());
        let narrow = ShellLayout::compute(420.0, 340.0, 56.0, 56.0, MainTab::Overview);
        assert!(narrow.caption_buttons_left() >= narrow.sidebar_w);
    }

    #[test]
    fn rail_tooltip_width_has_bold_cjk_headroom() -> Result<(), &'static str> {
        use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
        use crate::main_window::sidebar_anim::SidebarState;
        use tpm_core::presentation::LIGHT_PALETTE;

        assert!(RAIL_LABELS.contains(&"Agent 接入"));
        assert!(RAIL_LABELS.contains(&"Token Plan Monitor"));
        for label in RAIL_LABELS {
            let est = estimate_text_width_dp(label, 11.0);
            let tw = rail_tooltip_width_dp(label, 348.0);
            let text_w = (tw - 14.0).max(20.0);
            assert!(
                (44.0..=348.0).contains(&tw),
                "{label}: tw={tw} out of bounds"
            );
            assert!(
                text_w >= est * 1.15 + 6.0,
                "{label}: text_w={text_w} < est*1.15+6 ({})",
                est * 1.15 + 6.0
            );
            assert_eq!(fit_dp(label, text_w, 11.0), label);
        }

        let mut pm = tiny_skia::Pixmap::new(760, 620).ok_or("Pixmap::new failed")?;
        let layout = ShellLayout::compute(760.0, 620.0, 56.0, 56.0, MainTab::Tokens);
        for idx in [3u8, 5u8] {
            let label = RAIL_LABELS[idx as usize];
            let est = estimate_text_width_dp(label, 11.0);
            let mut sb = SidebarState::new(true, 760.0);
            sb.on_rail_hover_enter(idx, false, true);
            let mut texts = Vec::new();
            draw_rail_tooltip(
                &mut pm.as_mut(),
                &mut texts,
                &layout,
                &sb,
                1.0,
                &LIGHT_PALETTE,
            );
            let item = texts.first().ok_or("missing tooltip text item")?;
            assert_eq!(item.text, label);
            assert!(item.centered);
            assert!(
                item.max_w >= est * 1.15 + 6.0,
                "{label}: max_w={} < {}",
                item.max_w,
                est * 1.15 + 6.0
            );
        }
        Ok(())
    }
}
