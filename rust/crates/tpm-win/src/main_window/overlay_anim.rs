#![forbid(unsafe_code)]

//! Overlay popup layout & Pass-2 opaque transitions (split from `body_clip.rs`).
//! All `MainWindow` Pass-2 overlays preserve `alpha == 255`:
//! - `FluentSelect`: anchor-direction clip-reveal (`130ms` open / `95ms` close)
//! - `HoverTooltip`: `3dp` Y micro-slide (`100ms`)
//! - `ExportToast`: `10dp` Y float slide-in/out (`160ms` / `120ms`)

use tpm_core::presentation::motion::{EaseKind, Tween1D};

pub(crate) const SELECT_POPUP_PAD_DP: f32 = 4.0;
pub(crate) const SELECT_POPUP_ROW_H_DP: f32 = 28.0;
pub(crate) const SELECT_POPUP_MAX_H_DP: f32 = 224.0;
pub(crate) const SELECT_OPEN_S: f32 = 0.130;
pub(crate) const SELECT_CLOSE_S: f32 = 0.095;
pub(crate) const HOVER_TIP_SLIDE_DP: f32 = 3.0;
pub(crate) const HOVER_TIP_IN_S: f32 = 0.100;
pub(crate) const TOAST_SLIDE_DP: f32 = 10.0;
pub(crate) const TOAST_IN_S: f32 = 0.160;
pub(crate) const TOAST_OUT_S: f32 = 0.120;

fn hash_lines(lines: &[String]) -> u64 {
    let mut h = 0xcbf2_9ce4_8422_2325_u64;
    for l in lines {
        for b in l.bytes() {
            h ^= u64::from(b);
            h = h.wrapping_mul(0x100_0000_01b3);
        }
        h ^= 0xFF;
    }
    h.max(1)
}

fn hash_popup(p: &crate::main_window::overlay::LaidOutSelectPopup) -> u64 {
    let mut h = 0xcbf2_9ce4_8422_2325_u64;
    for v in [
        p.spec.x.to_bits(),
        p.spec.anchor_top.to_bits(),
        p.spec.w.to_bits(),
        p.spec.items.len() as u32,
    ] {
        for b in v.to_le_bytes() {
            h ^= u64::from(b);
            h = h.wrapping_mul(0x100_0000_01b3);
        }
    }
    h.max(1)
}

/// Selected dropdown row fill, text hex, and HC border flag (`HIG-23` AAA contrast).
pub(crate) fn select_popup_selected_style(is_dark: bool) -> (tiny_skia::Color, &'static str, bool) {
    let hc = crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc;
    let c = |r, g, b, a| crate::render::canvas::rgb_color((r, g, b), a);
    match (hc, is_dark) {
        (true, true) => (c(0x13, 0x22, 0x38, 255), "#93D5FF", true),
        (true, false) => (c(0xE6, 0xEE, 0xFF, 255), "#083EA0", true),
        (false, true) => (c(64, 156, 255, 41), "#70BEFF", false),
        (false, false) => (c(0, 122, 255, 26), "#0055C4", false),
    }
}

/// Pure anchor-direction opaque clip-reveal rectangle (`alpha == 255`).
pub(crate) fn select_reveal_rect(full: [f32; 4], opens_up: bool, progress: f32) -> [f32; 4] {
    let t = progress.clamp(0.0, 1.0);
    let vis_h = (full[3] * t).clamp(12.0_f32.min(full[3]), full[3]);
    let vis_y = if opens_up {
        full[1] + full[3] - vis_h
    } else {
        full[1]
    };
    [full[0], vis_y, full[2], vis_h]
}

#[derive(Debug)]
pub(crate) struct OverlayAnimState {
    select_t: Tween1D,
    select_key: u64,
    select_closing: bool,
    last_popup: Option<crate::main_window::overlay::LaidOutSelectPopup>,
    hover_tip_t: Tween1D,
    hover_tip_key: u64,
    toast_t: Tween1D,
    toast_closing: Option<(String, bool)>,
}

impl Default for OverlayAnimState {
    fn default() -> Self {
        Self::new()
    }
}

impl OverlayAnimState {
    pub(crate) const fn new() -> Self {
        Self {
            select_t: Tween1D::new(0.0),
            select_key: 0,
            select_closing: false,
            last_popup: None,
            hover_tip_t: Tween1D::new(1.0),
            hover_tip_key: 0,
            toast_t: Tween1D::new(0.0),
            toast_closing: None,
        }
    }

    pub(crate) fn is_active(&self) -> bool {
        self.select_t.is_active() || self.hover_tip_t.is_active() || self.toast_t.is_active()
    }

    pub(crate) fn clear_select_cache(&mut self) {
        self.select_key = 0;
        self.select_closing = false;
        self.select_t.snap(0.0);
        self.last_popup = None;
    }

    #[cfg(test)]
    pub(crate) const fn has_select_cache(&self) -> bool {
        self.last_popup.is_some()
    }

    #[cfg(test)]
    pub(crate) fn seed_select_cache_for_test(
        &mut self,
        p: crate::main_window::overlay::LaidOutSelectPopup,
    ) {
        self.last_popup = Some(p);
        self.select_key = 1;
    }

    pub(crate) fn snap_all(&mut self) {
        self.select_t.snap(self.select_t.target());
        if self.select_closing {
            self.select_closing = false;
            self.select_key = 0;
            self.last_popup = None;
        }
        self.hover_tip_t.snap(1.0);
        self.toast_t.snap(self.toast_t.target());
        self.toast_closing = None;
    }

    pub(crate) fn step(&mut self, dt_s: f32) -> bool {
        let s_act = self.select_t.step(dt_s);
        if !s_act && self.select_closing {
            self.select_closing = false;
            self.select_key = 0;
            self.last_popup = None;
        }
        let h_act = self.hover_tip_t.step(dt_s);
        let t_act = self.toast_t.step(dt_s);
        if !t_act && self.toast_closing.is_some() {
            self.toast_closing = None;
        }
        s_act || h_act || t_act
    }

    pub(crate) fn sync_toast_show(&mut self, instant: bool) {
        self.toast_closing = None;
        if instant {
            self.toast_t.snap(1.0);
        } else {
            self.toast_t.snap(0.0);
            self.toast_t
                .animate_to(1.0, TOAST_IN_S, EaseKind::Enter, false);
        }
    }

    pub(crate) fn begin_toast_close(&mut self, msg: String, is_err: bool, instant: bool) {
        if instant {
            self.toast_closing = None;
            self.toast_t.snap(0.0);
        } else {
            self.toast_closing = Some((msg, is_err));
            self.toast_t
                .animate_to(0.0, TOAST_OUT_S, EaseKind::Exit, false);
        }
    }

    pub(crate) fn toast_closing(&self) -> Option<&(String, bool)> {
        self.toast_closing.as_ref()
    }

    pub(crate) fn toast_slide_y_dp(&self) -> f32 {
        (1.0 - self.toast_t.value().clamp(0.0, 1.0)) * TOAST_SLIDE_DP
    }

    pub(crate) fn sync_hover_tip(&mut self, lines: Option<&[String]>, instant: bool) -> f32 {
        let Some(lines) = lines else {
            self.hover_tip_key = 0;
            self.hover_tip_t.snap(1.0);
            return 0.0;
        };
        let key = hash_lines(lines);
        if key != self.hover_tip_key {
            self.hover_tip_key = key;
            if instant {
                self.hover_tip_t.snap(1.0);
            } else {
                self.hover_tip_t.snap(0.0);
                self.hover_tip_t
                    .animate_to(1.0, HOVER_TIP_IN_S, EaseKind::Enter, false);
            }
        }
        (1.0 - self.hover_tip_t.value().clamp(0.0, 1.0)) * HOVER_TIP_SLIDE_DP
    }

    pub(crate) fn apply_select_transition(
        &mut self,
        layout: &mut crate::main_window::overlay::OverlayLayout,
        scale: f32,
        instant: bool,
    ) {
        if let Some(first) = layout.select_popups.first_mut() {
            let key = hash_popup(first);
            let opens_up = first.rect[1] + first.rect[3] <= first.spec.anchor_top + 1.0;
            if key != self.select_key || self.select_closing {
                self.select_key = key;
                self.select_closing = false;
                if instant {
                    self.select_t.snap(1.0);
                } else {
                    if self.select_t.value() < 0.02 {
                        self.select_t.snap(0.0);
                    }
                    self.select_t
                        .animate_to(1.0, SELECT_OPEN_S, EaseKind::Enter, false);
                }
            }
            let p = self.select_t.value().clamp(0.0, 1.0);
            first.reveal_rect = if p < 0.999 {
                Some(select_reveal_rect(first.rect, opens_up, p))
            } else {
                None
            };
            first.interactive = true;
            let mut cached = first.clone();
            cached.reveal_rect = None;
            self.last_popup = Some(cached);
        } else if let Some(prev) = self.last_popup.clone() {
            if instant {
                self.select_key = 0;
                self.select_closing = false;
                self.select_t.snap(0.0);
                self.last_popup = None;
                return;
            }
            if !self.select_closing {
                self.select_closing = true;
                self.select_t
                    .animate_to(0.0, SELECT_CLOSE_S, EaseKind::Exit, false);
            }
            let p = self.select_t.value().clamp(0.0, 1.0);
            if p > 0.02 {
                let opens_up = prev.rect[1] + prev.rect[3] <= prev.spec.anchor_top + 1.0;
                let rev = select_reveal_rect(prev.rect, opens_up, p);
                let mut closing_pop = prev;
                closing_pop.reveal_rect = Some(rev);
                closing_pop.interactive = false;
                layout.record_external_rect(rev, scale);
                layout.select_popups.push(closing_pop);
            } else {
                self.select_closing = false;
                self.select_key = 0;
                self.last_popup = None;
            }
        }
    }
}

thread_local! {
    static ACTIVE_OVERLAY_QUEUE: std::cell::RefCell<Option<crate::main_window::overlay::OverlayQueue>> =
        const { std::cell::RefCell::new(None) };
}

pub(crate) struct OverlayFrameGuard {
    prev: Option<crate::main_window::overlay::OverlayQueue>,
    taken: bool,
}

impl OverlayFrameGuard {
    pub(crate) fn enter(vp_top: f32, vp_bot: f32, win_w: f32) -> Self {
        let q = crate::main_window::overlay::OverlayQueue {
            vp_top,
            vp_bot,
            win_w,
            ..Default::default()
        };
        Self {
            prev: ACTIVE_OVERLAY_QUEUE.with(|s| s.replace(Some(q))),
            taken: false,
        }
    }

    pub(crate) fn take_queue(mut self) -> crate::main_window::overlay::OverlayQueue {
        self.taken = true;
        ACTIVE_OVERLAY_QUEUE
            .with(|s| s.replace(self.prev.take()))
            .unwrap_or_default()
    }
}

impl Drop for OverlayFrameGuard {
    fn drop(&mut self) {
        if !self.taken {
            ACTIVE_OVERLAY_QUEUE.with(|s| drop(s.replace(self.prev.take())));
        }
    }
}

pub(crate) fn try_queue_select_popup(spec: &crate::main_window::overlay::SelectPopupSpec) -> bool {
    ACTIVE_OVERLAY_QUEUE.with(|slot| {
        slot.borrow_mut().as_mut().is_some_and(|q| {
            q.select_popups.push(spec.clone());
            true
        })
    })
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn layout_select_popup(
    x: f32,
    anchor_top: f32,
    anchor_bottom: f32,
    w: f32,
    item_count: usize,
    vp_top: f32,
    vp_bot: f32,
    win_w: f32,
    scroll_y: f32,
    sidebar_w: f32,
) -> ([f32; 4], usize, usize, f32, f32) {
    let count = item_count.max(1);
    let (pad, rh) = (SELECT_POPUP_PAD_DP, SELECT_POPUP_ROW_H_DP);
    let avail = (vp_bot - vp_top - 8.0).max(rh + pad * 2.0);
    let h = (count as f32 * rh + pad * 2.0)
        .min(SELECT_POPUP_MAX_H_DP)
        .min(avail);
    let min_x = sidebar_w + 4.0;
    let eff_w = w.min((win_w - min_x - 8.0).max(80.0));
    let max_x = (win_w - eff_w - 8.0).max(min_x);
    let eff_x = x.clamp(min_x, max_x);
    let (below, above) = (
        (vp_bot - 4.0) - anchor_bottom,
        (anchor_top - 2.0) - (vp_top + 4.0),
    );
    let max_y = (vp_bot - h - 4.0).max(vp_top + 4.0);
    let eff_y = if anchor_bottom + h <= vp_bot - 4.0 {
        anchor_bottom
    } else if above >= h || above > below {
        (anchor_top - 2.0 - h).clamp(vp_top + 4.0, max_y)
    } else {
        max_y
    };
    let vis = (((h - pad * 2.0) / rh).floor() as usize).max(1).min(count);
    let max_first = item_count.saturating_sub(vis);
    let max_s = max_first as f32 * rh;
    let sc = scroll_y.clamp(0.0, max_s);
    (
        [eff_x, eff_y, eff_w, h],
        ((sc / rh).round() as usize).min(max_first),
        vis,
        max_s,
        sc,
    )
}

#[cfg(test)]
mod tests {
    use super::layout_select_popup;

    #[test]
    fn select_popup_narrow_window_never_panics_and_clears_sidebar() {
        for (win_w, sb_w, req_x, req_w) in [
            (420.0_f32, 56.0_f32, 10.0_f32, 220.0_f32),
            (540.0, 56.0, 480.0, 220.0),
            (100.0, 56.0, 0.0, 180.0),
        ] {
            let (rect, _, _, _, _) =
                layout_select_popup(req_x, 80.0, 108.0, req_w, 6, 32.0, 400.0, win_w, 0.0, sb_w);
            assert!(
                rect[0] >= sb_w + 4.0,
                "win_w={win_w}: eff_x={} < sidebar+4",
                rect[0]
            );
            if win_w >= sb_w + 92.0 {
                assert!(
                    rect[0] + rect[2] <= win_w - 8.0 + 0.01,
                    "win_w={win_w}: right={} > win_w-8",
                    rect[0] + rect[2]
                );
            }
        }
    }
}
