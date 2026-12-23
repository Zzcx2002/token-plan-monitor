#![forbid(unsafe_code)]

//! Fluent Right-Click Context Menu (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! Track 2 locked: `8dp` outer radius, 100% opaque `card` fill, `1px` `border`,
//! keyboard (`Up`/`Down`/`Home`/`End`/`Enter`/`Space`/`Esc`), `Right/Above` & `Left/Below`
//! anchor alignment, adaptive width `252..=296dp`, and immediate backing release on hide.

use tpm_core::presentation::resolve_palette;

use super::menu_render::{compute_menu_pos, compute_menu_width_dp, render_menu_frame};
use super::{dp_to_px, SharedRenderer, SurfaceBacking};
use crate::render::icons::ThemeIconKind;
use crate::render::menu_icons::MenuIconKind;
use crate::state::{CardMeteredMode, CardPlanMode, ViewState};
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub const VK_RETURN: u16 = 0x0D;
pub const VK_ESCAPE: u16 = 0x1B;
pub const VK_SPACE: u16 = 0x20;
pub const VK_END: u16 = 0x23;
pub const VK_HOME: u16 = 0x24;
pub const VK_UP: u16 = 0x26;
pub const VK_DOWN: u16 = 0x28;

pub(super) const MENU_PAD_DP: f64 = 6.0;
pub(super) const SUMMARY_H_DP: f64 = 58.0;
pub(super) const ROW_H_DP: f64 = 29.0;
pub(super) const SEP_H_DP: f64 = 8.0;
pub(super) const OUTER_RADIUS_DP: f64 = 8.0;
pub(super) const HOVER_RADIUS_DP: f64 = 6.0;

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
    win: Win32Window,
    backing: SurfaceBacking,
    visible: bool,
    pos: (i32, i32),
    scale: f64,
    items: Vec<MenuEntry>,
    selected_idx: Option<usize>,
    dpi_w: i32,
    dpi_h: i32,
    width_dp: f64,
    last_anchor: (i32, i32),
    last_work_area: (i32, i32, i32, i32),
    last_align: MenuAlign,
}

impl FluentMenuSurface {
    pub fn new(is_dark: bool) -> Result<Self, String> {
        let pal = resolve_palette(is_dark);
        let win = Win32Window::create(&WindowSpec {
            title: "TPM Fluent Menu",
            x: 0,
            y: 0,
            width: 252,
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
            items: Vec::new(),
            selected_idx: None,
            dpi_w: dp_to_px(252.0, scale),
            dpi_h: 280,
            width_dp: 252.0,
            last_anchor: (0, 0),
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
            for (idx, acc) in state.accounts.iter().take(4).enumerate() {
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
            "Agent 灵动岛",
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
                state.theme_pref == "system",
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
        self.last_anchor = anchor;
        self.last_work_area = work_area;
        self.last_align = align;
        let dpi = crate::win32_sys::tray_sys::monitor_dpi_for_point(anchor.0, anchor.1);
        self.scale = (dpi as f64 / 96.0).max(0.75);
        self.rebuild_entries(state, card_visible, island_visible);
        self.width_dp = compute_menu_width_dp(&self.items, state);
        self.dpi_w = dp_to_px(self.width_dp, self.scale);
        self.dpi_h = dp_to_px(self.total_height_dp(), self.scale);
        self.pos = compute_menu_pos(anchor, (self.dpi_w, self.dpi_h), work_area, align);
        self.selected_idx = self.selectable_indices().into_iter().next();
        self.visible = true;
        // Render backing buffer BEFORE showing window so first frame never flashes stale pixels.
        self.win
            .set_position(self.pos.0, self.pos.1, self.dpi_w, self.dpi_h);
        self.render(state, renderer)?;
        self.win.show_no_activate();
        if activate {
            self.win.focus();
        }
        Ok(())
    }

    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = (dpi as f64 / 96.0).max(0.75);
        }
        if self.visible {
            self.dpi_w = dp_to_px(self.width_dp, self.scale);
            self.dpi_h = dp_to_px(self.total_height_dp(), self.scale);
            self.pos = compute_menu_pos(
                self.last_anchor,
                (self.dpi_w, self.dpi_h),
                self.last_work_area,
                self.last_align,
            );
            self.win
                .set_position(self.pos.0, self.pos.1, self.dpi_w, self.dpi_h);
            let _ = self.render(state, renderer);
        }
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
            VK_HOME => {
                self.selected_idx = self.selectable_indices().into_iter().next();
                let _ = self.render(state, renderer);
                None
            }
            VK_END => {
                self.selected_idx = self.selectable_indices().into_iter().last();
                let _ = self.render(state, renderer);
                None
            }
            VK_RETURN | VK_SPACE => {
                let action = self.selected_action()?;
                self.hide();
                Some(action)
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
            MenuEntry::Item {
                action,
                enabled: true,
                ..
            } => *action,
            _ => return None,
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
            MenuEntry::Item {
                action,
                enabled: true,
                ..
            } => Some(*action),
            _ => None,
        }
    }

    fn selectable_indices(&self) -> Vec<usize> {
        self.items
            .iter()
            .enumerate()
            .filter_map(|(i, e)| matches!(e, MenuEntry::Item { enabled: true, .. }).then_some(i))
            .collect()
    }

    fn move_selection(&mut self, delta: i32) {
        let selectable = self.selectable_indices();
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
                return matches!(entry, MenuEntry::Item { enabled: true, .. }).then_some(i);
            }
            cy += h;
        }
        None
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        if !self.visible {
            return Ok(());
        }
        render_menu_frame(
            &self.win,
            &mut self.backing,
            self.pos,
            self.scale,
            self.dpi_w,
            self.dpi_h,
            &self.items,
            self.selected_idx,
            state,
            renderer,
        )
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::fixture_view_state;

    #[test]
    fn menu_keyboard_navigation_disables_refresh_and_releases_on_hide() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = SharedRenderer::new();
        let mut state = (*fixture_view_state(true, false)).clone();
        state.is_refreshing = true;
        let mut menu = FluentMenuSurface::new(true)?;
        assert!(!menu.backing_allocated());
        menu.show_at(
            (400, 600),
            (0, 0, 1920, 1040),
            &state,
            true,
            true,
            &renderer,
            false,
            MenuAlign::RightAbove,
        )?;
        assert!(menu.is_visible());
        assert!(menu.backing_allocated());
        assert!((252.0..=296.0).contains(&menu.width_dp()));
        // Disabled refresh skipped -> first selectable is SelectPlan(0)
        assert_eq!(menu.selected_action(), Some(MenuAction::SelectPlan(0)));
        menu.on_key(VK_END, &state, &renderer);
        assert_eq!(menu.selected_action(), Some(MenuAction::Exit));
        menu.on_key(VK_HOME, &state, &renderer);
        assert_eq!(menu.selected_action(), Some(MenuAction::SelectPlan(0)));
        let act = menu.on_key(VK_SPACE, &state, &renderer);
        assert_eq!(act, Some(MenuAction::SelectPlan(0)));
        assert!(!menu.is_visible());
        assert!(!menu.backing_allocated());
        Ok(())
    }
}
