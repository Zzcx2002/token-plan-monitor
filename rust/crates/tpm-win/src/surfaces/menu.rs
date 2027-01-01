#![forbid(unsafe_code)]

//! Fluent Right-Click Context Menu (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! Track 2 locked: `10dp` outer radius, 100% opaque `card` fill, `1px` `border`,
//! keyboard (`Up`/`Down`/`Home`/`End`/`Enter`/`Space`/`Esc`), `Right/Above` & `Left/Below`
//! anchor alignment, adaptive width `252..=296dp`, and immediate backing release on hide.

use std::time::Instant;

use tpm_core::presentation::{EaseKind, Tween1D};

use super::layered_shadow::{
    pad_px as shadow_pad_px, window_pos_from_content, POPUP_SHADOW_PAD_DP,
};
use super::menu_render::{compute_menu_pos_rect, compute_menu_width_dp, render_menu_frame_opacity};
use super::{dp_to_px, SharedRenderer, SurfaceBacking};
use crate::render::icons::ThemeIconKind;
use crate::render::menu_icons::MenuIconKind;
use crate::state::{CardMeteredMode, CardPlanMode, ViewState};
use crate::win32_sys::tray_sys::monitor_work_area_for_point;
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub const MENU_ANIM_TIMER_ID: usize = 0x606;
const MENU_ANIM_TICK_MS: u32 = 15;
const MENU_FADE_IN_S: f32 = 0.110;
pub(super) const MENU_FADE_OUT_S: f32 = 0.085;
pub(super) const MENU_SHIFT_DP: f32 = 4.0;

#[derive(Debug, Clone, Copy)]
pub(super) struct MenuFadeAnim {
    pub(super) alpha: Tween1D,
    pub(super) shift_dir_y: i8,
    pub(super) fading_out: bool,
}

impl MenuFadeAnim {
    pub(super) const fn new() -> Self {
        Self {
            alpha: Tween1D::new(0.0),
            shift_dir_y: 1,
            fading_out: false,
        }
    }
}

pub const VK_RETURN: u16 = 0x0D;
pub const VK_ESCAPE: u16 = 0x1B;
pub const VK_SPACE: u16 = 0x20;
pub const VK_END: u16 = 0x23;
pub const VK_HOME: u16 = 0x24;
pub const VK_UP: u16 = 0x26;
pub const VK_DOWN: u16 = 0x28;

pub(super) const MENU_PAD_DP: f64 = 6.0;
pub(super) const SUMMARY_H_DP: f64 = 64.0;
pub(super) const ROW_H_DP: f64 = 29.0;
pub(super) const SEP_H_DP: f64 = 8.0;
pub(super) const OUTER_RADIUS_DP: f64 = 10.0;
pub(super) const HOVER_RADIUS_DP: f64 = 8.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MenuAlign {
    RightAbove,
    LeftBelow,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MenuIndicator {
    None,
    Toggle(bool),
    Radio(bool),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MenuAction {
    Refresh,
    SelectPlan(usize),
    OpenDetails,
    OpenMetered,
    OpenHistory,
    ToggleCard,
    ToggleIsland,
    ToggleTopmost,
    ToggleCardPlanMode,
    ToggleCardMeteredMode,
    SetThemeSystem,
    SetThemeLight,
    SetThemeDark,
    OpenSettings,
    Exit,
}

#[derive(Debug, Clone)]
pub(super) enum MenuEntry {
    Item {
        action: MenuAction,
        icon: MenuIconKind,
        label: String,
        indicator: MenuIndicator,
        theme_icon: Option<ThemeIconKind>,
        brand_id: Option<String>,
        enabled: bool,
        danger: bool,
    },
    Separator,
}

fn item(
    action: MenuAction,
    icon: MenuIconKind,
    label: impl Into<String>,
    indicator: MenuIndicator,
) -> MenuEntry {
    MenuEntry::Item {
        action,
        icon,
        label: label.into(),
        indicator,
        theme_icon: None,
        brand_id: None,
        enabled: true,
        danger: false,
    }
}

pub struct FluentMenuSurface {
    pub(super) win: Win32Window,
    pub(super) backing: SurfaceBacking,
    pub(super) visible: bool,
    pub(super) pos: (i32, i32),
    pub(super) scale: f64,
    pub(super) fade: MenuFadeAnim,
    pub(super) anim_timer_armed: bool,
    pub(super) last_anim_tick: Option<Instant>,
    pub(super) reduce_motion: bool,
    #[cfg(test)]
    pub(super) allow_motion_in_test: bool,
    pub(super) items: Vec<MenuEntry>,
    pub(super) selected_idx: Option<usize>,
    pub(super) pressed_idx: Option<usize>,
    pub(super) pressed_summary: bool,
    pub(super) dpi_w: i32,
    pub(super) dpi_h: i32,
    width_dp: f64,
    last_anchor_rect: (i32, i32, i32, i32),
    last_work_area: (i32, i32, i32, i32),
    last_align: MenuAlign,
}

impl FluentMenuSurface {
    #[inline(never)]
    pub fn new(is_dark: bool) -> Result<Self, String> {
        let pal = crate::render::palette_presets::resolve_palette_preset(
            is_dark,
            crate::render::palette_presets::active_frame_palette(),
        );
        let win = Win32Window::create(&WindowSpec {
            title: "TPM Fluent Menu",
            x: 0,
            y: 0,
            width: 240,
            height: 280,
            layered: true,
            tool_window: true,
            resizable: false,
            is_dark,
            surface_rgb: super::hex_rgb(pal.card),
            border_rgb: super::hex_rgb(pal.border),
            small_round: false,
        })?;
        win.set_topmost(true);
        let scale = win.dpi_scale();
        Ok(Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            pos: (0, 0),
            scale,
            fade: MenuFadeAnim::new(),
            anim_timer_armed: false,
            last_anim_tick: None,
            reduce_motion: false,
            #[cfg(test)]
            allow_motion_in_test: false,
            items: Vec::new(),
            selected_idx: None,
            pressed_idx: None,
            pressed_summary: false,
            dpi_w: dp_to_px(240.0, scale),
            dpi_h: 280,
            width_dp: 240.0,
            last_anchor_rect: (0, 0, 0, 0),
            last_work_area: (0, 0, 1920, 1040),
            last_align: MenuAlign::RightAbove,
        })
    }

    pub fn hwnd_key(&self) -> usize {
        self.win.hwnd_key()
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    #[cfg(any(test, feature = "bench-harness"))]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    #[cfg(test)]
    pub fn width_dp(&self) -> f64 {
        self.width_dp
    }

    #[cfg(test)]
    pub const fn pos(&self) -> (i32, i32) {
        self.pos
    }

    #[cfg(test)]
    pub fn outer_ring_max_alpha(&self) -> Option<u8> {
        self.backing.outer_ring_max_alpha()
    }

    #[cfg(test)]
    pub fn shadow_pad_px(&self) -> i32 {
        shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale)
    }

    #[cfg(test)]
    pub const fn content_size_px(&self) -> (i32, i32) {
        (self.dpi_w, self.dpi_h)
    }

    #[cfg(test)]
    pub(crate) const fn scale(&self) -> f64 {
        self.scale
    }

    fn rebuild_entries(&mut self, state: &ViewState, card_visible: bool, island_visible: bool) {
        let mut entries = vec![MenuEntry::Item {
            action: MenuAction::Refresh,
            icon: MenuIconKind::Refresh,
            label: if state.is_refreshing {
                "正在刷新…".to_string()
            } else {
                "立即刷新".to_string()
            },
            indicator: MenuIndicator::None,
            theme_icon: None,
            brand_id: None,
            enabled: !state.is_refreshing,
            danger: false,
        }];
        if state.accounts.len() > 1 {
            entries.push(MenuEntry::Separator);
            for (idx, acc) in state.accounts.iter().enumerate() {
                entries.push(MenuEntry::Item {
                    action: MenuAction::SelectPlan(idx),
                    icon: MenuIconKind::Switch,
                    label: acc.name.clone(),
                    indicator: MenuIndicator::Radio(idx == state.active_plan_index),
                    theme_icon: None,
                    brand_id: Some(acc.brand_id.clone()),
                    enabled: true,
                    danger: false,
                });
            }
        }
        entries.push(MenuEntry::Separator);
        entries.push(item(
            MenuAction::OpenDetails,
            MenuIconKind::Details,
            "打开主窗口 / 概览",
            MenuIndicator::None,
        ));
        entries.push(item(
            MenuAction::OpenMetered,
            MenuIconKind::Metered,
            "按量消费",
            MenuIndicator::None,
        ));
        entries.push(item(
            MenuAction::OpenHistory,
            MenuIconKind::History,
            "用量历史",
            MenuIndicator::None,
        ));
        entries.push(MenuEntry::Separator);
        entries.push(item(
            MenuAction::ToggleCard,
            MenuIconKind::Card,
            "桌面悬浮卡",
            MenuIndicator::Toggle(card_visible),
        ));
        entries.push(item(
            MenuAction::ToggleIsland,
            MenuIconKind::Island,
            "Agent 悬浮胶囊",
            MenuIndicator::Toggle(island_visible),
        ));
        entries.push(item(
            MenuAction::ToggleTopmost,
            MenuIconKind::Pin,
            "悬浮卡置顶",
            MenuIndicator::Toggle(state.top_most),
        ));
        entries.push(item(
            MenuAction::ToggleCardPlanMode,
            MenuIconKind::Switch,
            if state.card_plan_mode == CardPlanMode::Stacked {
                "套餐卡片：堆叠多账号"
            } else {
                "套餐卡片：单账号详情"
            },
            MenuIndicator::Toggle(state.card_plan_mode == CardPlanMode::Stacked),
        ));
        entries.push(item(
            MenuAction::ToggleCardMeteredMode,
            MenuIconKind::Metered,
            if state.card_metered_mode == CardMeteredMode::Stacked {
                "按量卡片：展开明细"
            } else {
                "按量卡片：仅看汇总"
            },
            MenuIndicator::Toggle(state.card_metered_mode == CardMeteredMode::Stacked),
        ));
        entries.push(MenuEntry::Separator);
        for (act, lbl, tk, checked) in [
            (
                MenuAction::SetThemeSystem,
                "主题：跟随系统",
                ThemeIconKind::System,
                !matches!(state.theme_pref.as_str(), "light" | "dark"),
            ),
            (
                MenuAction::SetThemeLight,
                "主题：浅色",
                ThemeIconKind::Light,
                state.theme_pref == "light",
            ),
            (
                MenuAction::SetThemeDark,
                "主题：深色",
                ThemeIconKind::Dark,
                state.theme_pref == "dark",
            ),
        ] {
            entries.push(MenuEntry::Item {
                action: act,
                icon: MenuIconKind::Tune,
                label: lbl.to_string(),
                indicator: MenuIndicator::Radio(checked),
                theme_icon: Some(tk),
                brand_id: None,
                enabled: true,
                danger: false,
            });
        }
        entries.push(MenuEntry::Separator);
        entries.push(item(
            MenuAction::OpenSettings,
            MenuIconKind::Settings,
            "设置…",
            MenuIndicator::None,
        ));
        entries.push(MenuEntry::Separator);
        entries.push(MenuEntry::Item {
            action: MenuAction::Exit,
            icon: MenuIconKind::Exit,
            label: "退出".to_string(),
            indicator: MenuIndicator::None,
            theme_icon: None,
            brand_id: None,
            enabled: true,
            danger: true,
        });
        self.items = entries;
    }

    #[allow(clippy::too_many_arguments)]
    pub fn show_at_rect(
        &mut self,
        rect: (i32, i32, i32, i32),
        work_area: (i32, i32, i32, i32),
        state: &ViewState,
        card_visible: bool,
        island_visible: bool,
        renderer: &SharedRenderer,
        activate: bool,
        align: MenuAlign,
    ) -> Result<(), String> {
        self.last_anchor_rect = rect;
        self.last_work_area = work_area;
        self.last_align = align;
        let dpi = crate::win32_sys::tray_sys::monitor_dpi_for_point(rect.0, rect.1);
        self.scale = super::dpi_scale_from(dpi);
        self.rebuild_entries(state, card_visible, island_visible);
        self.width_dp = compute_menu_width_dp(&self.items, state);
        self.dpi_w = dp_to_px(self.width_dp, self.scale);
        self.dpi_h = dp_to_px(self.total_height_dp(), self.scale);
        self.pos = compute_menu_pos_rect(rect, (self.dpi_w, self.dpi_h), work_area, align);
        self.fade.shift_dir_y = if self.pos.1 >= rect.3 { -1 } else { 1 };
        let instant = self.motion_bypass();
        let interrupting = self.visible && self.fade.fading_out && !instant;
        self.fade.fading_out = false;
        self.pressed_idx = None;
        self.pressed_summary = false;
        let init_alpha = if instant {
            self.fade.alpha.snap(1.0);
            255u8
        } else if interrupting {
            let live = self.fade.alpha.value().clamp(0.06, 1.0);
            self.fade.alpha.snap(live);
            self.fade
                .alpha
                .animate_to(1.0, MENU_FADE_IN_S, EaseKind::Enter, false);
            (live * 255.0).round().clamp(1.0, 255.0) as u8
        } else {
            self.fade.alpha.snap(0.06);
            self.fade
                .alpha
                .animate_to(1.0, MENU_FADE_IN_S, EaseKind::Enter, false);
            16u8
        };
        self.selected_idx = self.selectable_indices().into_iter().next();
        self.visible = true;
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let (wx, wy) = window_pos_from_content(self.current_shift_pos(), pad);
        self.win
            .set_position(wx, wy, self.dpi_w + pad * 2, self.dpi_h + pad * 2);
        if let Err(err) = self.render_with_opacity(state, renderer, init_alpha) {
            self.visible = false;
            return Err(err);
        }
        self.win.show_no_activate();
        if activate {
            self.win.focus();
        }
        if !instant && !self.anim_timer_armed {
            self.win.set_timer(MENU_ANIM_TIMER_ID, MENU_ANIM_TICK_MS);
            self.anim_timer_armed = true;
            self.last_anim_tick = Some(Instant::now());
        }
        Ok(())
    }

    #[cfg(any(test, feature = "bench-harness"))]
    #[allow(clippy::too_many_arguments)]
    pub fn show_at(
        &mut self,
        anchor: (i32, i32),
        work_area: (i32, i32, i32, i32),
        state: &ViewState,
        card_visible: bool,
        island_visible: bool,
        renderer: &SharedRenderer,
        activate: bool,
        align: MenuAlign,
    ) -> Result<(), String> {
        self.show_at_rect(
            (anchor.0, anchor.1, anchor.0, anchor.1),
            work_area,
            state,
            card_visible,
            island_visible,
            renderer,
            activate,
            align,
        )
    }

    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = super::dpi_scale_from(dpi);
        }
        if self.visible {
            let r = self.last_anchor_rect;
            self.last_work_area = monitor_work_area_for_point((r.0 + r.2) / 2, (r.1 + r.3) / 2);
            self.dpi_w = dp_to_px(self.width_dp, self.scale);
            self.dpi_h = dp_to_px(self.total_height_dp(), self.scale);
            self.pos = compute_menu_pos_rect(
                self.last_anchor_rect,
                (self.dpi_w, self.dpi_h),
                self.last_work_area,
                self.last_align,
            );
            let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
            let (wx, wy) = window_pos_from_content(self.pos, pad);
            self.win
                .set_position(wx, wy, self.dpi_w + pad * 2, self.dpi_h + pad * 2);
            let _ = self.render(state, renderer);
        }
    }

    /// Hide menu immediately (`0ms`), kill fade timer, and free backing buffers.
    pub fn hide(&mut self) {
        self.kill_anim_timer();
        self.fade.alpha.snap(0.0);
        self.fade.fading_out = false;
        self.selected_idx = None;
        self.pressed_idx = None;
        self.pressed_summary = false;
        self.backing.hide_surface(&self.win, &mut self.visible);
    }

    fn total_height_dp(&self) -> f64 {
        super::menu_render::menu_total_height_dp(&self.items)
    }

    pub(super) fn hit_test_row(&self, y_px: i32) -> Option<usize> {
        super::menu_render::menu_hit_test_row(&self.items, self.scale, y_px)
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        let opacity = if self.fade.alpha.is_active() {
            (self.fade.alpha.value() * 255.0).round().clamp(1.0, 255.0) as u8
        } else {
            255
        };
        self.render_with_opacity(state, renderer, opacity)
    }

    fn render_with_opacity(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
        opacity: u8,
    ) -> Result<(), String> {
        if !self.visible {
            return Ok(());
        }
        let present_pos = if self.fade.alpha.is_active() {
            self.current_shift_pos()
        } else {
            self.pos
        };
        render_menu_frame_opacity(
            &self.win,
            &mut self.backing,
            present_pos,
            self.scale,
            self.dpi_w,
            self.dpi_h,
            &self.items,
            self.selected_idx,
            self.pressed_idx,
            self.pressed_summary,
            opacity,
            state,
            renderer,
        )
    }

    #[cfg(test)]
    pub(crate) fn anim_timer_armed(&self) -> bool {
        self.anim_timer_armed
    }

    #[cfg(test)]
    pub(crate) fn set_test_allow_motion(&mut self, allow: bool) {
        self.allow_motion_in_test = allow;
    }

    #[cfg(test)]
    pub(super) fn last_anchor_rect(&self) -> (i32, i32, i32, i32) {
        self.last_anchor_rect
    }

    #[cfg(test)]
    pub(crate) fn fade_alpha(&self) -> f32 {
        self.fade.alpha.value()
    }

    #[cfg(test)]
    pub(crate) const fn is_fading_out(&self) -> bool {
        self.fade.fading_out
    }

    #[cfg(test)]
    pub(crate) const fn pressed_idx(&self) -> Option<usize> {
        self.pressed_idx
    }

    #[cfg(feature = "ui-snapshot")]
    pub(super) fn snapshot_entries(
        &mut self,
        state: &ViewState,
        card_visible: bool,
        island_visible: bool,
    ) -> (f64, f64, Vec<MenuEntry>) {
        self.rebuild_entries(state, card_visible, island_visible);
        (
            compute_menu_width_dp(&self.items, state),
            self.total_height_dp(),
            self.items.clone(),
        )
    }
}
