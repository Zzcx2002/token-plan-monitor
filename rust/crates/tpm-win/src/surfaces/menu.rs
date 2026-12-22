#![forbid(unsafe_code)]

//! Fluent Right-Click Context Menu (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! Track 2 locked: `8dp` outer radius, 100% opaque `card` fill, `1px` `border`,
//! ZERO `DWMWCP_ROUND`/`SetWindowRgn`, keyboard (`Up`/`Down`/`Enter`/`Esc`) + mouse hover/click,
//! `WA_INACTIVE` dismiss, and immediate backing buffer release on hide.

use tiny_skia::PixmapMut;
use tpm_core::presentation::resolve_palette;

use super::{
    clamp_to_work_area, clear_active_rect, dp_to_px, hex_rgba, SharedRenderer, SurfaceBacking,
};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{draw_checkmark, draw_theme_icon, ThemeIconKind};
use crate::render::menu_icons::{draw_menu_icon, MenuIconKind};
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub const VK_RETURN: u16 = 0x0D;
pub const VK_ESCAPE: u16 = 0x1B;
pub const VK_UP: u16 = 0x26;
pub const VK_DOWN: u16 = 0x28;

const MENU_WIDTH_DP: f64 = 252.0;
const MENU_PAD_DP: f64 = 6.0;
const SUMMARY_H_DP: f64 = 44.0;
const ROW_H_DP: f64 = 30.0;
const SEP_H_DP: f64 = 9.0;
const OUTER_RADIUS_DP: f64 = 8.0;
const HOVER_RADIUS_DP: f64 = 6.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MenuAction {
    Refresh,
    OpenDetails,
    OpenMetered,
    OpenHistory,
    ToggleCard,
    ToggleIsland,
    ToggleTopmost,
    SetThemeSystem,
    SetThemeLight,
    SetThemeDark,
    OpenSettings,
    Exit,
}

#[derive(Debug, Clone)]
enum MenuEntry {
    Item {
        action: MenuAction,
        icon: MenuIconKind,
        label: &'static str,
        checked: bool,
        theme_icon: Option<ThemeIconKind>,
    },
    Separator,
}

pub struct FluentMenuSurface {
    win: Win32Window,
    backing: SurfaceBacking,
    visible: bool,
    pos: (i32, i32),
    scale: f64,
    items: Vec<MenuEntry>,
    selected_idx: Option<usize>,
    dpi_w: i32,
    dpi_h: i32,
}

impl FluentMenuSurface {
    pub fn new(is_dark: bool) -> Result<Self, String> {
        let pal = resolve_palette(is_dark);
        let win = Win32Window::create(&WindowSpec {
            title: "TPM Fluent Menu",
            x: 0,
            y: 0,
            width: MENU_WIDTH_DP as i32,
            height: 280,
            layered: true,
            tool_window: true,
            resizable: false,
            is_dark,
            surface_rgb: super::hex_rgb(pal.card),
            border_rgb: super::hex_rgb(pal.border),
            small_round: false,
        })?;
        let scale = win.dpi_scale();
        Ok(Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            pos: (0, 0),
            scale,
            items: Vec::new(),
            selected_idx: None,
            dpi_w: dp_to_px(MENU_WIDTH_DP, scale),
            dpi_h: 280,
        })
    }

    pub fn hwnd_key(&self) -> usize {
        self.win.hwnd_key()
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    fn rebuild_entries(&mut self, state: &ViewState, card_visible: bool, island_visible: bool) {
        self.items = vec![
            MenuEntry::Item {
                action: MenuAction::Refresh,
                icon: MenuIconKind::Refresh,
                label: if state.is_refreshing {
                    "正在刷新…"
                } else {
                    "立即刷新"
                },
                checked: false,
                theme_icon: None,
            },
            MenuEntry::Separator,
            MenuEntry::Item {
                action: MenuAction::OpenDetails,
                icon: MenuIconKind::Details,
                label: "打开主窗口 / 详情",
                checked: false,
                theme_icon: None,
            },
            MenuEntry::Item {
                action: MenuAction::OpenMetered,
                icon: MenuIconKind::Metered,
                label: "Token 统计",
                checked: false,
                theme_icon: None,
            },
            MenuEntry::Item {
                action: MenuAction::OpenHistory,
                icon: MenuIconKind::History,
                label: "用量历史",
                checked: false,
                theme_icon: None,
            },
            MenuEntry::Separator,
            MenuEntry::Item {
                action: MenuAction::ToggleCard,
                icon: MenuIconKind::Card,
                label: "桌面悬浮卡",
                checked: card_visible,
                theme_icon: None,
            },
            MenuEntry::Item {
                action: MenuAction::ToggleIsland,
                icon: MenuIconKind::Island,
                label: "Agent 灵动岛",
                checked: island_visible,
                theme_icon: None,
            },
            MenuEntry::Item {
                action: MenuAction::ToggleTopmost,
                icon: MenuIconKind::Pin,
                label: "悬浮卡置顶",
                checked: state.top_most,
                theme_icon: None,
            },
            MenuEntry::Separator,
            MenuEntry::Item {
                action: MenuAction::SetThemeSystem,
                icon: MenuIconKind::Tune,
                label: "主题：跟随系统",
                checked: state.theme_pref == "system",
                theme_icon: Some(ThemeIconKind::System),
            },
            MenuEntry::Item {
                action: MenuAction::SetThemeLight,
                icon: MenuIconKind::Tune,
                label: "主题：浅色",
                checked: state.theme_pref == "light",
                theme_icon: Some(ThemeIconKind::Light),
            },
            MenuEntry::Item {
                action: MenuAction::SetThemeDark,
                icon: MenuIconKind::Tune,
                label: "主题：深色",
                checked: state.theme_pref == "dark",
                theme_icon: Some(ThemeIconKind::Dark),
            },
            MenuEntry::Item {
                action: MenuAction::OpenSettings,
                icon: MenuIconKind::Settings,
                label: "设置…",
                checked: false,
                theme_icon: None,
            },
            MenuEntry::Separator,
            MenuEntry::Item {
                action: MenuAction::Exit,
                icon: MenuIconKind::Exit,
                label: "退出",
                checked: false,
                theme_icon: None,
            },
        ];
    }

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
    ) -> Result<(), String> {
        self.scale = self.win.dpi_scale();
        self.rebuild_entries(state, card_visible, island_visible);
        let total_h_dp = self.total_height_dp();
        self.dpi_w = dp_to_px(MENU_WIDTH_DP, self.scale);
        self.dpi_h = dp_to_px(total_h_dp, self.scale);
        self.pos = clamp_to_work_area(anchor.0, anchor.1, self.dpi_w, self.dpi_h, work_area, 6);
        self.selected_idx = Some(0);
        self.visible = true;
        self.win.show_no_activate();
        if activate {
            self.win.focus();
        }
        self.render(state, renderer)
    }

    /// Hide menu and immediately free backing `DibSurface`/`Pixmap` buffers.
    pub fn hide(&mut self) {
        if self.visible {
            self.win.hide();
            self.visible = false;
        }
        self.selected_idx = None;
        self.backing.release();
    }

    pub fn on_key(
        &mut self,
        vk: u16,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Option<MenuAction> {
        if !self.visible {
            return None;
        }
        match vk {
            VK_ESCAPE => {
                self.hide();
                None
            }
            VK_DOWN => {
                self.move_selection(1);
                let _ = self.render(state, renderer);
                None
            }
            VK_UP => {
                self.move_selection(-1);
                let _ = self.render(state, renderer);
                None
            }
            VK_RETURN => {
                let action = self.selected_action();
                self.hide();
                action
            }
            _ => None,
        }
    }

    pub fn on_mouse_move(&mut self, _x: i32, y: i32, state: &ViewState, renderer: &SharedRenderer) {
        if !self.visible {
            return;
        }
        let next = self.hit_test_row(y);
        if next != self.selected_idx {
            self.selected_idx = next;
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_click(&mut self, _x: i32, y: i32) -> Option<MenuAction> {
        if !self.visible {
            return None;
        }
        let sum_bottom = (MENU_PAD_DP + SUMMARY_H_DP) * self.scale;
        if (y as f64) >= MENU_PAD_DP * self.scale && (y as f64) <= sum_bottom {
            self.hide();
            return Some(MenuAction::OpenDetails);
        }
        let idx = self.hit_test_row(y)?;
        let action = match self.items.get(idx)? {
            MenuEntry::Item { action, .. } => *action,
            MenuEntry::Separator => return None,
        };
        self.hide();
        Some(action)
    }

    pub fn on_deactivate(&mut self) {
        self.hide();
    }

    pub fn selected_action(&self) -> Option<MenuAction> {
        let idx = self.selected_idx?;
        match self.items.get(idx)? {
            MenuEntry::Item { action, .. } => Some(*action),
            MenuEntry::Separator => None,
        }
    }

    fn move_selection(&mut self, delta: i32) {
        let selectable: Vec<usize> = self
            .items
            .iter()
            .enumerate()
            .filter_map(|(i, e)| matches!(e, MenuEntry::Item { .. }).then_some(i))
            .collect();
        if selectable.is_empty() {
            self.selected_idx = None;
            return;
        }
        let cur_pos = self
            .selected_idx
            .and_then(|idx| selectable.iter().position(|&s| s == idx))
            .unwrap_or(0) as i32;
        let len = selectable.len() as i32;
        let next_pos = (cur_pos + delta).rem_euclid(len) as usize;
        self.selected_idx = Some(selectable[next_pos]);
    }

    fn total_height_dp(&self) -> f64 {
        let body: f64 = self
            .items
            .iter()
            .map(|e| match e {
                MenuEntry::Item { .. } => ROW_H_DP,
                MenuEntry::Separator => SEP_H_DP,
            })
            .sum();
        SUMMARY_H_DP + 6.0 + body + MENU_PAD_DP * 2.0
    }

    fn hit_test_row(&self, y_px: i32) -> Option<usize> {
        let s = self.scale;
        let mut cy = (MENU_PAD_DP + SUMMARY_H_DP + 6.0) * s;
        for (i, entry) in self.items.iter().enumerate() {
            let h = match entry {
                MenuEntry::Item { .. } => ROW_H_DP * s,
                MenuEntry::Separator => SEP_H_DP * s,
            };
            if (y_px as f64) >= cy && (y_px as f64) < cy + h {
                return matches!(entry, MenuEntry::Item { .. }).then_some(i);
            }
            cy += h;
        }
        None
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        if !self.visible {
            return Ok(());
        }
        let pal = resolve_palette(state.effective_is_dark());
        let (w, h) = (self.dpi_w.max(1) as u32, self.dpi_h.max(1) as u32);
        let s = self.scale as f32;
        let (dib, pm) = self.backing.ensure(w, h)?;
        clear_active_rect(pm, w, h);

        let mut view: PixmapMut<'_> = pm.as_mut();
        let radius = (OUTER_RADIUS_DP as f32) * s;
        // Track 2 hard lock: 100% opaque `card` fill + 1px `border`, 8dp radius.
        fill_rounded_rect(
            &mut view,
            0.0,
            0.0,
            w as f32,
            h as f32,
            radius,
            hex_rgba(pal.card, 255),
        );
        stroke_rounded_rect(
            &mut view,
            0.5,
            0.5,
            w as f32 - 1.0,
            h as f32 - 1.0,
            radius,
            1.0,
            hex_rgba(pal.border, 255),
        );

        let pad = (MENU_PAD_DP as f32) * s;
        let mut cy = pad;
        let icon_color = hex_rgba(pal.text_secondary, 255);
        let hover_bg = hex_rgba(pal.hover, 255);
        let seam_col = hex_rgba(pal.seam, 255);
        let accent_col = hex_rgba(pal.accent, 255);

        type MenuTextRow = (String, f32, f32, f32, (u8, u8, u8), bool);
        let mut text_items: Vec<MenuTextRow> = Vec::new();
        // Top status summary card matching `win32_ui_parity_spec.md` §3.1.
        let sum_h = (SUMMARY_H_DP as f32) * s;
        fill_rounded_rect(
            &mut view,
            pad,
            cy,
            w as f32 - pad * 2.0,
            sum_h,
            6.0 * s,
            hex_rgba(pal.hud_slot, 255),
        );
        let sum_title = format!(
            "Token Plan Monitor · {}",
            match state.worst_quota_tone() {
                "error" => "危急",
                "warning" => "偏低",
                "ok" => "正常",
                _ => "未配置",
            }
        );
        let sum_sub = format!(
            "套餐 {} · Agent {} · {}",
            state.accounts.len(),
            state.agents.len() + state.agent_overflow,
            state.updated_label
        );
        text_items.push((
            sum_title,
            pad + 10.0 * s,
            cy + 6.0 * s,
            w as f32 - pad * 2.0 - 20.0 * s,
            super::hex_rgb(pal.text),
            true,
        ));
        text_items.push((
            sum_sub,
            pad + 10.0 * s,
            cy + 23.0 * s,
            w as f32 - pad * 2.0 - 20.0 * s,
            super::hex_rgb(pal.muted),
            false,
        ));
        cy += sum_h + 6.0 * s;

        for (i, entry) in self.items.iter().enumerate() {
            match entry {
                MenuEntry::Separator => {
                    let sh = (SEP_H_DP as f32) * s;
                    fill_rounded_rect(
                        &mut view,
                        pad + 6.0 * s,
                        cy + sh * 0.5,
                        w as f32 - (pad + 6.0 * s) * 2.0,
                        1.0,
                        0.0,
                        seam_col,
                    );
                    cy += sh;
                }
                MenuEntry::Item {
                    icon,
                    label,
                    checked,
                    theme_icon,
                    ..
                } => {
                    let rh = (ROW_H_DP as f32) * s;
                    if self.selected_idx == Some(i) {
                        fill_rounded_rect(
                            &mut view,
                            pad,
                            cy,
                            w as f32 - pad * 2.0,
                            rh,
                            (HOVER_RADIUS_DP as f32) * s,
                            hover_bg,
                        );
                    }
                    let ix = pad + 16.0 * s;
                    let iy = cy + rh * 0.5;
                    if let Some(tk) = theme_icon {
                        draw_theme_icon(&mut view, ix, iy, 14.0 * s, *tk, icon_color);
                    } else {
                        draw_menu_icon(&mut view, ix, iy, 15.0 * s, *icon, icon_color);
                    }
                    if *checked {
                        draw_checkmark(
                            &mut view,
                            w as f32 - pad - 14.0 * s,
                            iy,
                            12.0 * s,
                            accent_col,
                        );
                    }
                    text_items.push((
                        (*label).to_string(),
                        pad + 32.0 * s,
                        cy + 7.0 * s,
                        w as f32 - pad * 2.0 - 50.0 * s,
                        super::hex_rgb(pal.text),
                        false,
                    ));
                    cy += rh;
                }
            }
        }

        let (pw, ph) = (pm.width(), pm.height());
        if let Some(dw) = renderer.dwrite.as_ref() {
            let ppd = self.scale as f32;
            for (text, x, y, mw, rgb, bold) in &text_items {
                let _ = dw.draw_text_grayscale_dpi(
                    pm.data_mut(),
                    pw,
                    ph,
                    text,
                    *x / ppd,
                    *y / ppd,
                    *mw / ppd,
                    22.0,
                    if *bold {
                        TextRole::BodyBold
                    } else {
                        TextRole::Body
                    },
                    12.0,
                    ppd,
                    (rgb.0, rgb.1, rgb.2, 255),
                );
            }
            dib.copy_from_rgba_premul_strided(pm.data(), pw, w, h);
        } else {
            dib.copy_from_rgba_premul_strided(pm.data(), pw, w, h);
            for (text, x, y, _, rgb, bold) in &text_items {
                let _ = dib.draw_gdi_fallback_text_alpha(
                    text,
                    *x as i32,
                    *y as i32,
                    (12.0 * s).round() as i32,
                    (rgb.0, rgb.1, rgb.2, 255),
                    *bold,
                );
            }
        }
        self.backing.present_layered(&self.win, self.pos, 255)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::fixture_view_state;

    #[test]
    fn menu_keyboard_navigation_and_release_on_hide() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = SharedRenderer::new();
        let state = fixture_view_state(true, false);
        let mut menu = FluentMenuSurface::new(true)?;
        assert!(!menu.backing_allocated());
        menu.show_at(
            (100, 100),
            (0, 0, 1920, 1040),
            &state,
            true,
            true,
            &renderer,
            false,
        )?;
        assert!(menu.is_visible());
        assert!(menu.backing_allocated());
        assert_eq!(menu.selected_action(), Some(MenuAction::Refresh));
        menu.on_key(VK_DOWN, &state, &renderer);
        assert_eq!(menu.selected_action(), Some(MenuAction::OpenDetails));
        menu.on_key(VK_UP, &state, &renderer);
        assert_eq!(menu.selected_action(), Some(MenuAction::Refresh));
        menu.on_key(VK_ESCAPE, &state, &renderer);
        assert!(!menu.is_visible());
        assert!(!menu.backing_allocated());
        Ok(())
    }
}
