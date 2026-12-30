#![forbid(unsafe_code)]

//! Pure color, tint, gradient, and text-centering helpers extracted from `card_chips.rs`.

use std::cell::Cell;

use tiny_skia::{Color, PixmapMut};

use super::{hex_rgb, CardCx, TextRow};
use crate::render::agent_phase_anim::{PhaseIconSlot, PhaseSlotList, MAX_CARD_PHASE_SLOTS};
use crate::win32_sys::dwrite::TextRole;

thread_local! {
    static ACTIVE_CARD_SLOTS: Cell<Option<PhaseSlotList<MAX_CARD_PHASE_SLOTS>>> = const { Cell::new(None) };
    static CARD_SNAPSHOT_MODE: Cell<bool> = const { Cell::new(false) };
    static CARD_REDUCE_MOTION: Cell<bool> = const { Cell::new(false) };
}

pub(in crate::surfaces) struct CardPhaseFrameGuard {
    prev_slots: Option<PhaseSlotList<MAX_CARD_PHASE_SLOTS>>,
    prev_snap: bool,
    prev_reduce: bool,
}

impl CardPhaseFrameGuard {
    pub(in crate::surfaces) fn enter(snapshot_mode: bool, reduce_motion: bool) -> Self {
        Self {
            prev_slots: ACTIVE_CARD_SLOTS.with(|c| c.replace(Some(PhaseSlotList::new()))),
            prev_snap: CARD_SNAPSHOT_MODE.with(|c| c.replace(snapshot_mode)),
            prev_reduce: CARD_REDUCE_MOTION.with(|c| c.replace(reduce_motion)),
        }
    }

    pub(in crate::surfaces) fn take(self) -> PhaseSlotList<MAX_CARD_PHASE_SLOTS> {
        let out = ACTIVE_CARD_SLOTS
            .with(|c| c.replace(self.prev_slots))
            .unwrap_or_default();
        CARD_SNAPSHOT_MODE.with(|c| c.set(self.prev_snap));
        CARD_REDUCE_MOTION.with(|c| c.set(self.prev_reduce));
        std::mem::forget(self);
        out
    }
}

impl Drop for CardPhaseFrameGuard {
    fn drop(&mut self) {
        ACTIVE_CARD_SLOTS.with(|c| c.set(self.prev_slots));
        CARD_SNAPSHOT_MODE.with(|c| c.set(self.prev_snap));
        CARD_REDUCE_MOTION.with(|c| c.set(self.prev_reduce));
    }
}

pub(in crate::surfaces) fn record_card_phase_slot(slot: PhaseIconSlot) {
    ACTIVE_CARD_SLOTS.with(|c| {
        if let Some(mut list) = c.get() {
            list.push_slot(slot);
            c.set(Some(list));
        }
    });
}

pub(in crate::surfaces) fn card_frame_snapshot_mode() -> bool {
    CARD_SNAPSHOT_MODE.with(Cell::get)
}

pub(in crate::surfaces) fn card_frame_reduce_motion() -> bool {
    CARD_REDUCE_MOTION.with(Cell::get)
}

pub(in crate::surfaces) fn clamped_radius_dp(r_dp: f32, w_dp: f32, h_dp: f32) -> f32 {
    r_dp.min(w_dp * 0.5).min(h_dp * 0.5).max(0.0)
}

#[inline]
pub(in crate::surfaces) fn ink_a(is_dark: bool, alpha: u8) -> Color {
    if is_dark {
        Color::from_rgba8(255, 255, 255, alpha)
    } else {
        Color::from_rgba8(15, 23, 42, alpha)
    }
}

#[inline]
pub(in crate::surfaces) fn blend_color(a: Color, b: Color, t: f32) -> Color {
    let k = t.clamp(0.0, 1.0);
    let ch = |ca: f32, cb: f32| ((ca + (cb - ca) * k) * 255.0).round().clamp(0.0, 255.0) as u8;
    Color::from_rgba8(
        ch(a.red(), b.red()),
        ch(a.green(), b.green()),
        ch(a.blue(), b.blue()),
        ch(a.alpha(), b.alpha()),
    )
}

pub(in crate::surfaces) fn tint_for(base: Color, ht: f32, pt: f32, is_dark: bool) -> Color {
    let (hc, ha, pc, pa) = if is_dark {
        (
            Color::from_rgba8(255, 255, 255, 255),
            0.06,
            Color::from_rgba8(0, 0, 0, 255),
            0.14,
        )
    } else {
        let ink = Color::from_rgba8(15, 23, 42, 255);
        (ink, 0.025, ink, 0.065)
    };
    blend_color(blend_color(base, hc, ht * ha), pc, pt * pa)
}

#[inline]
pub(in crate::surfaces) fn inset_rect_px(r: [f32; 4], inset: f32, s: f32) -> [f32; 4] {
    let ci = inset
        .min((r[2] * s - 4.0).max(0.0) * 0.5)
        .min((r[3] * s - 4.0).max(0.0) * 0.5);
    [
        r[0] * s + ci,
        r[1] * s + ci,
        r[2] * s - ci * 2.0,
        r[3] * s - ci * 2.0,
    ]
}

/// L0 vertical 2-stop gradient strictly across `y >= 32dp` (`y < 32dp` locked to `pal.surface`).
#[inline(never)]
pub(in crate::surfaces) fn draw_l0_canvas_gradient(
    v: &mut PixmapMut<'_>,
    w_px: u32,
    h_px: u32,
    cx: CardCx<'_>,
) {
    let lock_y = (32.0 * cx.s).round().clamp(1.0, h_px as f32);
    let rem_h = h_px as f32 - lock_y;
    if rem_h > 0.0 && w_px > 0 {
        let bot = crate::render::surface_tokens::rgb_tuple(
            crate::render::palette_presets::resolve_l0_bottom(
                cx.is_dark,
                crate::render::palette_presets::active_frame_palette(),
            ),
        );
        crate::surfaces::fill_v_grad_rows(
            v,
            w_px,
            lock_y as u32,
            h_px,
            hex_rgb(cx.pal.surface),
            bot,
        );
    }
}

/// Mirrored double 2-stop horizontal fading line (`0 -> peak -> 0`).
#[inline(never)]
#[allow(dead_code)]
pub(in crate::surfaces) fn draw_h_fading_line(
    v: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    rgb: (u8, u8, u8),
    peak: u8,
) {
    crate::surfaces::blend_h_fading_line(v, x, y, w, rgb, peak);
}

#[inline(never)]
pub(in crate::surfaces) fn stroke_top_specular_rim(
    v: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    r: f32,
    is_dark: bool,
) {
    crate::surfaces::surface_chrome::stroke_smooth_top_rim(
        v,
        x,
        y,
        w,
        r,
        if is_dark { 15 } else { 191 },
    );
}

#[inline]
pub(in crate::surfaces) fn push_centered(items: &mut Vec<TextRow>, mask: &mut u64, row: TextRow) {
    let idx = items.len();
    if idx < 64 {
        *mask |= 1u64 << idx;
    }
    items.push(row);
}

#[inline]
pub(in crate::surfaces) fn put_c(
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    txt: String,
    xyw: [f32; 3],
    role: TextRole,
    dp: f32,
    rgb: (u8, u8, u8),
) {
    push_centered(items, mask, (txt, xyw[0], xyw[1], xyw[2], role, dp, rgb));
}

pub(in crate::surfaces) fn blend_card_body_rgb(
    dib: &mut crate::win32_sys::dib::DibSurface,
    bg: (u8, u8, u8),
    y0: u32,
    y1: u32,
    alpha: f32,
) {
    let w = dib.width() as usize;
    let hi = y1.min(dib.height()) as usize;
    let lo = y0.min(dib.height()) as usize;
    let stride = dib.stride_bytes();
    let px = dib.pixels_mut();
    let (br, bgc, bb) = (f32::from(bg.0), f32::from(bg.1), f32::from(bg.2));
    for y in lo..hi {
        let row = y * stride;
        for x in 0..w {
            let off = row + x * 4;
            px[off] = (bb + (f32::from(px[off]) - bb) * alpha)
                .round()
                .clamp(0.0, 255.0) as u8;
            px[off + 1] = (bgc + (f32::from(px[off + 1]) - bgc) * alpha)
                .round()
                .clamp(0.0, 255.0) as u8;
            px[off + 2] = (br + (f32::from(px[off + 2]) - br) * alpha)
                .round()
                .clamp(0.0, 255.0) as u8;
        }
    }
}

pub(crate) fn normalize_reset_label(raw: &str) -> &str {
    let s = raw.trim();
    let s = s.strip_prefix("重置").map_or(s, str::trim_start);
    let s = s.strip_suffix("后重置").map_or(s, str::trim_end);
    s.trim()
}

pub(crate) fn short_window_label(label: &str) -> std::borrow::Cow<'_, str> {
    let s = label.trim();
    if s.contains('周') || s.contains("7d") || s.contains("7D") {
        std::borrow::Cow::Borrowed("周")
    } else if s.contains('月') || s.contains("30d") {
        std::borrow::Cow::Borrowed("月")
    } else if let Some(rest) = s.strip_suffix("窗口") {
        std::borrow::Cow::Borrowed(rest.trim())
    } else {
        std::borrow::Cow::Borrowed(s)
    }
}

pub(crate) fn display_window_label(label: &str, compact: bool) -> String {
    if compact {
        return short_window_label(label).into_owned();
    }
    let s = label.trim();
    if s.contains('周') || s.eq_ignore_ascii_case("7d") {
        "本周窗口".to_string()
    } else if s.contains('月') || s.eq_ignore_ascii_case("30d") {
        "本月窗口".to_string()
    } else if s.contains("窗口") {
        s.to_string()
    } else {
        let mut out = s.to_string();
        out.push_str(" 窗口");
        out
    }
}
