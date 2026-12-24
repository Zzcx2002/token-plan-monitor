#![forbid(unsafe_code)]

//! Keyboard and pointer input handling for `FluentMenuSurface`
//! (extracted from `menu.rs` to keep both files well under 520 LOC).

use super::layered_shadow::{
    content_hit_pt, inside_content_rrect, pad_px as shadow_pad_px, POPUP_SHADOW_PAD_DP,
};
use super::menu::{
    FluentMenuSurface, MenuAction, MenuEntry, MENU_PAD_DP, OUTER_RADIUS_DP, SUMMARY_H_DP, VK_DOWN,
    VK_END, VK_ESCAPE, VK_HOME, VK_RETURN, VK_SPACE, VK_UP,
};
use super::SharedRenderer;
use crate::state::ViewState;

impl FluentMenuSurface {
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
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let (_, cy) = content_hit_pt((x, y), pad);
        let next = self.hit_test_row(cy);
        if next != self.selected_idx {
            self.selected_idx = next;
            let _ = self.render(state, renderer);
        }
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
        assert!(menu.on_click(1, 1).is_none());
        assert!(!menu.is_visible());
        Ok(())
    }
}
