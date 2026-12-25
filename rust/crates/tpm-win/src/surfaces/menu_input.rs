#![forbid(unsafe_code)]

//! Keyboard and pointer input handling for `FluentMenuSurface`
//! (extracted from `menu.rs` to keep both files well under 520 LOC).

use std::time::Instant;

use super::island::IslandSurface;
use super::island_menu::{IslandMenuAction, IslandMenuSurface, ISLAND_MENU_ANIM_TIMER_ID};
use super::layered_shadow::{
    content_hit_pt, inside_content_rrect, pad_px as shadow_pad_px, window_pos_from_content,
    POPUP_SHADOW_PAD_DP,
};
use super::menu::{
    FluentMenuSurface, MenuAction, MenuEntry, MENU_ANIM_TIMER_ID, MENU_PAD_DP, MENU_SHIFT_DP,
    OUTER_RADIUS_DP, SUMMARY_H_DP, VK_DOWN, VK_END, VK_ESCAPE, VK_HOME, VK_RETURN, VK_SPACE, VK_UP,
};
use super::SharedRenderer;
use crate::state::ViewState;

impl FluentMenuSurface {
    pub(super) fn motion_bypass(&self) -> bool {
        #[cfg(test)]
        if self.allow_motion_in_test && !self.reduce_motion {
            return false;
        }
        self.reduce_motion
            || cfg!(feature = "ui-snapshot")
            || crate::win32_sys::window::no_activate_test_mode()
    }

    #[allow(dead_code)]
    pub fn set_reduce_motion(&mut self, reduce: bool) {
        self.reduce_motion = reduce;
        if reduce {
            self.kill_anim_timer();
            if self.visible {
                self.fade.alpha.snap(1.0);
                self.present_fade_frame();
            }
        }
    }

    pub(super) fn kill_anim_timer(&mut self) {
        if self.anim_timer_armed {
            self.win.kill_timer(MENU_ANIM_TIMER_ID);
            self.anim_timer_armed = false;
            self.last_anim_tick = None;
        }
    }

    pub(super) fn current_shift_pos(&self) -> (i32, i32) {
        let t = (1.0 - self.fade.alpha.value()).clamp(0.0, 1.0);
        let dy = (t * MENU_SHIFT_DP * self.scale as f32 * f32::from(self.fade.shift_dir_y)).round()
            as i32;
        (self.pos.0, self.pos.1 + dy)
    }

    #[allow(dead_code)]
    pub(super) fn present_fade_frame(&self) {
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let alpha = (self.fade.alpha.value() * 255.0).round().clamp(1.0, 255.0) as u8;
        if let Err(err) = self.backing.present_layered(
            &self.win,
            window_pos_from_content(self.current_shift_pos(), pad),
            alpha,
        ) {
            crate::logging::log_warn_rate_limited(
                "fluent_menu",
                "present_fade_err",
                std::time::Duration::from_secs(30),
                &err,
            );
        }
    }

    /// Zero-redraw `ULW` open fade step (`110ms`, `4dp` shift, `< 0.5ms/frame`).
    #[allow(dead_code)]
    pub fn on_anim_timer(&mut self) {
        if !self.visible {
            self.kill_anim_timer();
            return;
        }
        let now = Instant::now();
        let dt_s = self
            .last_anim_tick
            .map_or(0.016, |p| now.saturating_duration_since(p).as_secs_f32());
        self.last_anim_tick = Some(now);
        let active = self.fade.alpha.step(dt_s.clamp(0.001, 0.05));
        self.present_fade_frame();
        if !active {
            self.kill_anim_timer();
        }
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

    pub fn on_mouse_move(&mut self, x: i32, y: i32, state: &ViewState, renderer: &SharedRenderer) {
        if !self.visible {
            return;
        }
        crate::win32_sys::tray_sys::track_mouse_leave(self.win.hwnd());
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let (cx, cy) = content_hit_pt((x, y), pad);
        let next = if cx >= 0 && cx < self.dpi_w {
            self.hit_test_row(cy)
        } else {
            None
        };
        if next != self.selected_idx {
            self.selected_idx = next;
            let _ = self.render(state, renderer);
        }
    }

    #[allow(dead_code)]
    pub fn on_mouse_leave(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if self.visible && self.selected_idx.take().is_some() {
            let _ = self.render(state, renderer);
        }
    }

    #[allow(dead_code)]
    pub fn on_kill_focus(&mut self) {
        self.hide();
    }

    pub fn on_click(&mut self, x: i32, y: i32) -> Option<MenuAction> {
        if !self.visible {
            return None;
        }
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        if !inside_content_rrect(
            x,
            y,
            self.dpi_w,
            self.dpi_h,
            pad,
            OUTER_RADIUS_DP as f32 * self.scale as f32,
        ) {
            self.hide();
            return None;
        }
        let (_, cy) = content_hit_pt((x, y), pad);
        let sum_bottom = (MENU_PAD_DP + SUMMARY_H_DP) * self.scale;
        if (cy as f64) >= MENU_PAD_DP * self.scale && (cy as f64) <= sum_bottom {
            self.hide();
            return Some(MenuAction::OpenDetails);
        }
        let idx = self.hit_test_row(cy)?;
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

    pub(super) fn selectable_indices(&self) -> Vec<usize> {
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
}

/// Persist `island_show_idle` atomically via locked RMW (`update_agents_file_locked`), fail-closed.
pub(crate) fn persist_island_show_idle(data_dir: &std::path::Path, show_idle: bool) {
    if let Err(err) = crate::state_load::update_agents_file_locked(data_dir, |af| {
        af.agents.island_show_idle = show_idle;
    }) {
        crate::logging::log_warn_rate_limited(
            "island_menu",
            "persist_show_idle",
            std::time::Duration::from_secs(60),
            &crate::render::layout_kit::concat2("failed to persist agents.json: ", &err),
        );
    }
}

/// Persist `island_pinned` / `island_expanded` atomically into `appearance.json` (`M-1`).
#[cfg(test)]
pub(crate) fn persist_island_ui_state(data_dir: &std::path::Path, pinned: bool, expanded: bool) {
    use tpm_core::schema::config::AppearancePreferences;
    use tpm_core::schema::{read_json_value, write_schema_json};
    let path = data_dir.join("appearance.json");
    let mut ap = read_json_value(&path)
        .ok()
        .flatten()
        .map(|v| AppearancePreferences::from_json_tolerant(&v))
        .unwrap_or_default();
    ap.extra
        .insert("island_pinned".to_string(), serde_json::Value::Bool(pinned));
    ap.extra.insert(
        "island_expanded".to_string(),
        serde_json::Value::Bool(expanded),
    );
    if let Err(err) = write_schema_json(&path, &ap, true) {
        crate::logging::log_warn_rate_limited(
            "island_menu",
            "persist_ui_state",
            std::time::Duration::from_secs(60),
            &format!("failed to persist appearance.json: {err}"),
        );
    }
}

/// Sync `island_pinned` / `island_expanded` into `AppPersistence` (`P0-3`).
pub(crate) fn sync_island_ui_state_to_persistence(
    persistence: &mut crate::state::AppPersistence,
    pinned: bool,
    expanded: bool,
    now: Instant,
) {
    persistence
        .appearance
        .extra
        .insert("island_pinned".to_string(), serde_json::Value::Bool(pinned));
    persistence.appearance.extra.insert(
        "island_expanded".to_string(),
        serde_json::Value::Bool(expanded),
    );
    persistence.mark_dirty(now);
}

/// Apply an `IslandMenuAction` with an explicit persistence callback (`P0-3` seam for `R7-2`).
#[allow(clippy::too_many_arguments)]
pub(crate) fn apply_island_menu_action_with_persist(
    act: IslandMenuAction,
    island: &mut IslandSurface,
    state: &mut std::sync::Arc<ViewState>,
    main_win: &mut crate::main_window::MainWindowSurface,
    data_dir: &std::path::Path,
    renderer: &SharedRenderer,
    on_ui_state: &mut dyn FnMut(bool, bool),
) {
    match act {
        IslandMenuAction::TogglePin => {
            if let Err(err) = island.toggle_pin_anchored(state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island_menu",
                    "toggle_pin_err",
                    std::time::Duration::from_secs(30),
                    &err,
                );
            }
            on_ui_state(island.is_pinned_pub(), island.is_expanded());
        }
        IslandMenuAction::ToggleExpand => {
            if let Err(err) = island.set_expanded(!island.is_expanded(), state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island_menu",
                    "toggle_expand_err",
                    std::time::Duration::from_secs(30),
                    &err,
                );
            }
            on_ui_state(island.is_pinned_pub(), island.is_expanded());
        }
        IslandMenuAction::DockTopCenter => {
            let (px, py) = island.dock_to_top_center(state, renderer);
            crate::app_drag::persist_island_pos_opt(data_dir, px, py);
        }
        IslandMenuAction::ToggleShowIdle => {
            let was_show_idle = state.agent_island_show_idle;
            let mut next = (**state).clone();
            next.agent_island_show_idle = !was_show_idle;
            main_win.settings.agent_island_show_idle = next.agent_island_show_idle;
            persist_island_show_idle(data_dir, next.agent_island_show_idle);
            *state = std::sync::Arc::new(next);
            if was_show_idle && !state.agent_island_show_idle {
                island.set_manual_show_override(false);
                island.request_immediate_idle_hide();
            }
            island.reconcile_visibility(state, renderer);
            if main_win.is_visible() {
                let _ = main_win.render(state, renderer);
            }
        }
        IslandMenuAction::Hide => {
            island.set_manually_hidden(true);
            island.hide();
        }
    }
}

/// Dispatch an event targeting the lazy `IslandMenuSurface`; returns `true` if consumed.
#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_island_menu_event(
    menu: &mut IslandMenuSurface,
    hwnd_key: usize,
    ev: &crate::win32_sys::events::WindowEvent,
    island: &mut IslandSurface,
    state: &mut std::sync::Arc<ViewState>,
    main_win: &mut crate::main_window::MainWindowSurface,
    persistence: &mut crate::state::AppPersistence,
    collector: &crate::collector::BackgroundCollector,
    data_dir: &std::path::Path,
    renderer: &SharedRenderer,
    now: Instant,
) -> bool {
    use crate::win32_sys::events::WindowEvent;
    if menu.hwnd_key() != Some(hwnd_key) {
        return false;
    }
    let was_visible = menu.is_visible();
    let mut pending_act: Option<IslandMenuAction> = None;
    let handled = match ev {
        WindowEvent::Timer { id } if *id == ISLAND_MENU_ANIM_TIMER_ID => {
            menu.on_anim_timer();
            true
        }
        WindowEvent::KeyDown { vk } => {
            pending_act = menu.on_key_redraw(*vk, state, renderer);
            true
        }
        WindowEvent::MouseMove { x, y } => {
            menu.on_mouse_move(*x, *y, state, renderer);
            true
        }
        WindowEvent::MouseLeave => {
            menu.on_mouse_leave(state, renderer);
            true
        }
        WindowEvent::LButtonUp { x, y } => {
            pending_act = menu.on_click(*x, *y);
            true
        }
        WindowEvent::KillFocus => {
            menu.on_kill_focus(island);
            true
        }
        WindowEvent::Activate { active: false } | WindowEvent::Close => {
            menu.hide();
            true
        }
        WindowEvent::DpiChanged { dpi, .. } => {
            menu.on_dpi_changed(*dpi, state, renderer);
            true
        }
        WindowEvent::ThemeChanged => {
            menu.on_theme_changed(state, renderer);
            true
        }
        _ => false,
    };
    if let Some(a) = pending_act {
        let mut persist = |pinned: bool, expanded: bool| {
            sync_island_ui_state_to_persistence(persistence, pinned, expanded, now);
        };
        let is_toggle_idle = a == IslandMenuAction::ToggleShowIdle;
        apply_island_menu_action_with_persist(
            a,
            island,
            state,
            main_win,
            data_dir,
            renderer,
            &mut persist,
        );
        if is_toggle_idle {
            collector.trigger_refresh();
        }
    }
    if was_visible && !menu.is_visible() {
        island.set_menu_open(false);
        island.ensure_topmost_if_visible();
    }
    handled
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::surfaces::menu::MenuAlign;
    use crate::surfaces::menu_render::compute_menu_pos;

    #[test]
    fn mixed_dpi_menu_geometry_reclamps_within_work_area() {
        let work = (1920, 0, 3840, 1080);
        let anchor = (3830, 1060);
        let p1 = compute_menu_pos(anchor, (260, 380), work, MenuAlign::RightAbove);
        let p2 = compute_menu_pos(anchor, (520, 760), work, MenuAlign::RightAbove);
        assert_eq!(p1, (3570, 674));
        assert!(p2.0 + 520 <= work.2 - 6 && p2.1 + 760 <= work.3 - 6 && p2.1 >= work.1 + 6);
    }

    #[test]
    fn menu_keyboard_nav_and_outer_ring_close() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = SharedRenderer::new();
        let mut state = (*crate::state::fixture_view_state(true, false)).clone();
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
        assert_eq!(menu.outer_ring_max_alpha(), Some(0));
        assert!(menu.shadow_pad_px() >= 10);
        assert!(menu.content_size_px().0 > 200);
        assert!((252.0..=296.0).contains(&menu.width_dp()));
        assert_eq!(menu.selected_action(), Some(MenuAction::SelectPlan(0)));
        menu.on_key(VK_END, &state, &renderer);
        assert_eq!(menu.selected_action(), Some(MenuAction::Exit));
        menu.on_key(VK_HOME, &state, &renderer);
        let act = menu.on_key(VK_SPACE, &state, &renderer);
        assert_eq!(act, Some(MenuAction::SelectPlan(0)));
        assert!(!menu.is_visible());
        assert!(!menu.backing_allocated());
        // G5: clicking outer shadow ring closes FluentMenu.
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
        let _ = menu.on_click(1, 1);
        assert!(!menu.is_visible());
        Ok(())
    }

    #[test]
    fn menu_fade_dpi_reanchor_mouse_leave_and_system_fallback() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = SharedRenderer::new();
        let mut state = (*crate::state::fixture_view_state(false, false)).clone();
        state.theme_pref = "auto".to_string();
        let extra = state.accounts[0].clone();
        while state.accounts.len() < 5 {
            state.accounts.push(extra.clone());
        }
        let mut menu = FluentMenuSurface::new(false)?;
        menu.set_test_allow_motion(true);
        let rect = (400, 600, 420, 620);
        menu.show_at_rect(
            rect,
            (0, 0, 1920, 1040),
            &state,
            true,
            true,
            &renderer,
            false,
            MenuAlign::RightAbove,
        )?;
        assert_eq!(menu.last_anchor_rect(), rect);
        assert!(menu.anim_timer_armed());
        assert!(menu.items.iter().any(|e| matches!(
            e,
            MenuEntry::Item {
                action: MenuAction::SelectPlan(4),
                ..
            }
        )));
        assert!(menu.items.iter().any(|e| matches!(
            e,
            MenuEntry::Item {
                action: MenuAction::SetThemeSystem,
                indicator: crate::surfaces::menu::MenuIndicator::Radio(true),
                ..
            }
        )));
        menu.on_anim_timer();
        assert!(menu.fade_alpha() > 0.06);
        menu.on_dpi_changed(144, &state, &renderer);
        menu.on_mouse_leave(&state, &renderer);
        assert!(menu.selected_idx.is_none());
        menu.on_kill_focus();
        assert!(!menu.is_visible() && !menu.anim_timer_armed());
        Ok(())
    }
}
