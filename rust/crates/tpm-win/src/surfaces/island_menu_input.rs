#![forbid(unsafe_code)]

//! Input handlers, hit-testing, and test inspection helpers for `IslandMenuSurface`.

use super::super::dp_to_px;
use super::super::layered_shadow::{
    content_hit_pt, inside_content_rrect, pad_px as shadow_pad_px, POPUP_SHADOW_PAD_DP,
};
use super::{
    menu_height_dp, row_top_dp, IslandMenuAction, IslandMenuSurface, MENU_W_DP, PAD_DP, RADIUS_DP,
    ROW_H_DP,
};
use crate::state::ViewState;
use crate::surfaces::SharedRenderer;
use crate::win32_sys::tray_sys::track_mouse_leave;

impl IslandMenuSurface {
    pub fn on_mouse_down(
        &mut self,
        x_px: i32,
        y_px: i32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        if !self.visible || self.fade.fading_out {
            return;
        }
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let (cx, cy) = content_hit_pt((x_px, y_px), pad);
        let cw = dp_to_px(MENU_W_DP, self.scale);
        let next = if cx >= 0 && cx < cw {
            self.hit_index(cy + pad)
        } else {
            None
        };
        if next != self.pressed_idx {
            self.pressed_idx = next;
            if next.is_some() {
                self.hover_idx = next;
            }
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_mouse_move(
        &mut self,
        x_px: i32,
        y_px: i32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        if self.fade.fading_out {
            return;
        }
        if let Some(ref w) = self.win {
            track_mouse_leave(w.hwnd());
        }
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let (cx, cy) = content_hit_pt((x_px, y_px), pad);
        let cw = dp_to_px(MENU_W_DP, self.scale);
        let next = if cx >= 0 && cx < cw {
            self.hit_index(cy + pad)
        } else {
            None
        };
        if next != self.hover_idx {
            self.hover_idx = next;
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_mouse_leave(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        let cleared = self.pressed_idx.take().is_some() | self.hover_idx.take().is_some();
        if self.visible && !self.fade.fading_out && cleared {
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_click(&mut self, x_px: i32, y_px: i32) -> Option<IslandMenuAction> {
        self.pressed_idx = None;
        if !self.visible || self.fade.fading_out {
            return None;
        }
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let h_dp = menu_height_dp(self.items.len());
        let cw = dp_to_px(MENU_W_DP, self.scale);
        let ch = dp_to_px(h_dp, self.scale);
        if !inside_content_rrect(
            x_px,
            y_px,
            cw,
            ch,
            pad,
            RADIUS_DP as f32 * self.scale as f32,
        ) {
            self.begin_fade_out();
            return None;
        }
        let idx = self.hit_index(y_px)?;
        let act = self.items.get(idx).map(|(a, _, _)| *a);
        self.begin_fade_out();
        act
    }

    pub fn on_key(&mut self, vk: u16) -> Option<IslandMenuAction> {
        if self.fade.fading_out {
            return None;
        }
        let len = self.items.len();
        match vk {
            0x1B => {
                self.begin_fade_out();
                None
            }
            0x26 if len > 0 => {
                self.hover_idx = Some(match self.hover_idx {
                    Some(i) => (i + len - 1) % len,
                    None => len - 1,
                });
                None
            }
            0x28 if len > 0 => {
                self.hover_idx = Some(match self.hover_idx {
                    Some(i) => (i + 1) % len,
                    None => 0,
                });
                None
            }
            0x24 if len > 0 => {
                self.hover_idx = Some(0);
                None
            }
            0x23 if len > 0 => {
                self.hover_idx = Some(len - 1);
                None
            }
            0x0D | 0x20 => {
                let idx = self.hover_idx?;
                let act = self.items.get(idx).map(|(a, _, _)| *a);
                self.begin_fade_out();
                act
            }
            _ => None,
        }
    }

    pub fn on_key_redraw(
        &mut self,
        vk: u16,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Option<IslandMenuAction> {
        let prev = self.hover_idx;
        let act = self.on_key(vk);
        if self.visible && self.hover_idx != prev {
            let _ = self.render(state, renderer);
        }
        act
    }

    fn hit_index(&self, y_px: i32) -> Option<usize> {
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let (_, cy_px) = content_hit_pt((0, y_px), pad);
        let y_dp = cy_px as f64 / self.scale.max(0.5);
        if y_dp < PAD_DP {
            return None;
        }
        (0..self.items.len()).find(|&i| {
            let t = row_top_dp(i);
            y_dp >= t && y_dp < t + ROW_H_DP
        })
    }

    #[cfg(test)]
    pub(crate) fn hover_idx(&self) -> Option<usize> {
        self.hover_idx
    }

    #[cfg(test)]
    pub(crate) const fn pressed_idx(&self) -> Option<usize> {
        self.pressed_idx
    }

    #[cfg(test)]
    pub(crate) const fn is_fading_out(&self) -> bool {
        self.fade.fading_out
    }

    #[cfg(test)]
    pub(crate) fn fade_alpha(&self) -> f32 {
        self.fade.alpha.value()
    }

    #[cfg(test)]
    pub(crate) const fn anim_timer_armed(&self) -> bool {
        self.fade.is_timer_armed()
    }

    #[cfg(test)]
    pub(crate) fn set_test_allow_motion(&mut self, allow: bool) {
        self.fade.allow_motion_in_test = allow;
    }
}
