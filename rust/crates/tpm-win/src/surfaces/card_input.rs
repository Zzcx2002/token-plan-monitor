#![forbid(unsafe_code)]

//! Theme, DPI, work-area clamp, hit-test, hover, and press handlers extracted from `card.rs`.

use tpm_core::presentation::{CARD_MIN_HEIGHT, CARD_MIN_WIDTH};

use super::card_anim::{should_snap_instant, CardControlId};
use super::{
    card_chrome_layout, card_min_size_for, clamp_to_work_area, dp_to_px, dpi_scale_from, hex_rgb,
    CardHitAction, DesktopCardSurface, SharedRenderer,
};
use crate::state::ViewState;

/// Keyboard actions handled on the floating Desktop Card surface (`HIG-06`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardKeyAction {
    None,
    Hide,
    OpenMainWindow,
}

/// Map a Win32 virtual key on the Desktop Card (`Esc` hides; `Enter`/`Space`/`Ctrl+M` opens main).
pub const fn handle_card_key(vk: u16, ctrl_down: bool) -> CardKeyAction {
    match vk {
        0x1B => CardKeyAction::Hide,
        0x0D | 0x20 => CardKeyAction::OpenMainWindow,
        0x4D if ctrl_down => CardKeyAction::OpenMainWindow,
        _ => CardKeyAction::None,
    }
}

impl DesktopCardSurface {
    pub fn set_topmost(&mut self, topmost: bool) {
        self.topmost = topmost;
        self.win.set_topmost(topmost);
    }

    pub fn sync_theme(&mut self, is_dark: bool, palette_id: crate::state_dashboard::PaletteId) {
        let key = (is_dark, palette_id);
        if self.theme_key == key {
            return;
        }
        self.theme_key = key;
        self.reset_motion();
        let pal = crate::render::palette_presets::resolve_palette_preset(is_dark, palette_id);
        self.win.set_surface_rgb(hex_rgb(pal.surface));
        self.win.update_chrome(
            is_dark,
            crate::render::palette_presets::resolve_card_outer_border_rgb(is_dark, palette_id),
            false,
        );
    }

    pub fn clamp_to_work_area(&self, work: (i32, i32, i32, i32)) {
        let (l, t, r, b) = self.win.get_rect();
        let (w, h) = ((r - l).max(1), (b - t).max(1));
        let (nx, ny) = clamp_to_work_area(l, t, w, h, work, 8);
        if nx != l || ny != t {
            self.win.set_position(nx, ny, w, h);
        }
    }

    pub fn maybe_shrink_backing_after_resize(&mut self) {
        let (cw, ch) = self.win.get_client_size();
        if cw > 0 && ch > 0 {
            let _ = self.backing.maybe_shrink_after_resize(cw as u32, ch as u32);
        }
    }

    /// `P2-4`: never allocate backing buffers while hidden on DPI change.
    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = dpi_scale_from(dpi);
        }
        self.invalidate_min_track_cache();
        if !self.visible {
            return;
        }
        let (_, _, work) = self.apply_min_track_for(card_min_size_for(state));
        self.clamp_to_work_area(work);
        let (w, h) = self.sync_client_dp(
            dp_to_px(self.width_dp.max(CARD_MIN_WIDTH as f64), self.scale),
            dp_to_px(self.height_dp.max(CARD_MIN_HEIGHT as f64), self.scale),
        );
        self.anim.snap_height(self.height_dp as f32);
        let _ = self.render_inner_present(w, h, state, renderer, true);
    }

    pub fn has_live_pager(&self) -> bool {
        let g = card_chrome_layout(self.width_dp, self.height_dp, self.scale);
        self.can_page && g.pager_x + g.pager_w <= g.theme_left - 2.0
    }

    pub(super) fn snap(&self) -> bool {
        #[cfg(test)]
        if self.force_motion_in_test {
            return self.reduce_motion;
        }
        should_snap_instant(self.reduce_motion)
    }

    pub(crate) fn hit_test_with_control(&self, x: i32, y: i32) -> (CardHitAction, CardControlId) {
        let s = self.scale;
        let g = [x as f64 / s, y as f64 / s, self.width_dp, self.height_dp, s];
        let f = [
            self.can_toggle_style,
            self.has_live_pager(),
            self.has_agent_footer,
        ];
        crate::surfaces::card_render::hit_test_card(g, f, &self.row_hits)
    }

    pub fn hit_test(&self, x_px: i32, y_px: i32) -> CardHitAction {
        self.hit_test_with_control(x_px, y_px).0
    }

    #[allow(dead_code)]
    pub fn can_start_body_drag(&self, x: i32, y: i32) -> bool {
        use CardHitAction as A;
        matches!(
            self.hit_test(x, y),
            A::None | A::PlanRow(_) | A::MeteredRow(_) | A::AgentFooter
        )
    }

    #[allow(dead_code)]
    pub const fn can_cycle_plan(&self) -> bool {
        self.can_page
    }

    #[allow(dead_code)]
    pub fn on_mouse_down(&mut self, x_px: i32, y_px: i32) -> bool {
        let (_, ctrl) = self.hit_test_with_control(x_px, y_px);
        let ch = self.anim.press.press_down(ctrl);
        self.apply_anim_change(ch)
    }

    #[allow(dead_code)]
    pub fn on_mouse_up(&mut self) -> bool {
        let ch = self.anim.press.press_up(self.snap());
        self.apply_anim_change(ch)
    }

    #[allow(dead_code)]
    pub fn cancel_press(&mut self) -> bool {
        let ch = self.anim.press.cancel();
        self.apply_anim_change(ch)
    }

    pub fn set_hover(&mut self, x_px: i32, y_px: i32) -> bool {
        let (_, ctrl) = self.hit_test_with_control(x_px, y_px);
        let (hx, hy) = (
            x_px as f32 / self.scale as f32,
            y_px as f32 / self.scale as f32,
        );
        let prev_tip = self
            .tooltip
            .hover_pos_dp
            .and_then(|(px, py)| self.tooltip.active_tooltip_at(px, py));
        let next_tip = self.tooltip.active_tooltip_at(hx, hy);
        let tip_dirty = prev_tip != next_tip;
        self.tooltip.hover_pos_dp = Some((hx, hy));
        let ch = self.anim.hover.set_target(ctrl, self.snap());
        self.apply_anim_change(ch) || tip_dirty
    }

    pub fn clear_hover(&mut self) -> bool {
        let had_tip = self
            .tooltip
            .hover_pos_dp
            .take()
            .is_some_and(|(px, py)| self.tooltip.active_tooltip_at(px, py).is_some());
        let ch = self.anim.hover.clear(self.snap());
        self.apply_anim_change(ch) || had_tip
    }
}
