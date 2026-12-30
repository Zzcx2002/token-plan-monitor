#![forbid(unsafe_code)]

//! Fixed-capacity slot metadata, analytical `SlotBgSpec` fill, `48×48` micro-buffer
//! dirty-rect writer, and MainWindow Overview frame recorder (`<= 48 B` per slot).

use std::cell::Cell;

use tiny_skia::PixmapMut;

use super::{
    draw_phase_anim_kind_mode, resolve_phase_color_mode, PhaseAnimKind, PhaseColorMode,
    MAX_MAIN_PHASE_SLOTS, MICRO_BUF_BYTES, MICRO_BUF_SIDE,
};
use crate::win32_sys::dib::DibSurface;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SlotBgSpec {
    Solid {
        rgb: [u8; 3],
    },
    SolidWithHGradWash {
        row_rgb: [u8; 3],
        wash_left: [u8; 4],
        wash_right: [u8; 4],
        rx0_px: u16,
        rw_px: u16,
    },
    VerticalGrad {
        top_rgb: [u8; 3],
        bot_rgb: [u8; 3],
        y0_px: i16,
        y1_px: i16,
        clip_x0: u16,
        clip_w: u16,
        clip_rad_q4: u16,
    },
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PhaseIconSlot {
    pub bg: SlotBgSpec,
    pub cx_px: f32,
    pub cy_px: f32,
    pub rect_x: u16,
    pub rect_y: u16,
    pub rect_w: u16,
    pub rect_h: u16,
    pub size_dp_q4: u16,
    pub scale_q8: u16,
    pub kind: PhaseAnimKind,
    pub color_mode: PhaseColorMode,
    pub overflow_full_frame: bool,
}

const _: () = assert!(std::mem::size_of::<PhaseIconSlot>() <= 48);

impl PhaseIconSlot {
    pub fn size_dp(&self) -> f32 {
        f32::from(self.size_dp_q4) / 16.0
    }

    pub fn scale(&self) -> f32 {
        (f32::from(self.scale_q8) / 256.0).max(0.25)
    }

    pub fn bounds_i32(&self) -> [i32; 4] {
        [
            i32::from(self.rect_x),
            i32::from(self.rect_y),
            i32::from(self.rect_x) + i32::from(self.rect_w),
            i32::from(self.rect_y) + i32::from(self.rect_h),
        ]
    }
}

#[derive(Debug, Clone, Copy)]
pub struct PhaseSlotList<const N: usize> {
    slots: [Option<PhaseIconSlot>; N],
    len: u8,
    needs_full_frame: bool,
}

impl<const N: usize> Default for PhaseSlotList<N> {
    fn default() -> Self {
        Self::new()
    }
}

impl<const N: usize> PhaseSlotList<N> {
    pub const fn new() -> Self {
        Self {
            slots: [None; N],
            len: 0,
            needs_full_frame: false,
        }
    }

    pub fn clear(&mut self) {
        self.slots = [None; N];
        self.len = 0;
        self.needs_full_frame = false;
    }

    pub const fn is_empty(&self) -> bool {
        self.len == 0 && !self.needs_full_frame
    }

    #[cfg_attr(not(test), allow(dead_code))]
    pub const fn len(&self) -> usize {
        self.len as usize
    }

    pub const fn needs_full_frame(&self) -> bool {
        self.needs_full_frame
    }

    #[allow(dead_code)]
    pub fn mark_full_frame(&mut self) {
        self.needs_full_frame = true;
    }

    pub fn push_slot(&mut self, slot: PhaseIconSlot) {
        if slot.overflow_full_frame {
            self.needs_full_frame = true;
            return;
        }
        if slot.rect_w == 0 || slot.rect_h == 0 {
            return;
        }
        let idx = self.len as usize;
        if idx < N {
            self.slots[idx] = Some(slot);
            self.len += 1;
        } else {
            self.needs_full_frame = true;
        }
    }

    pub fn iter(&self) -> impl Iterator<Item = &PhaseIconSlot> {
        self.slots[..self.len as usize].iter().flatten()
    }
}

pub fn slot_half_extent_px(kind: PhaseAnimKind, size_dp: f32, scale: f32) -> f32 {
    let s = size_dp * scale;
    match kind {
        PhaseAnimKind::RunningRa => (0.47 * s + 1.5).ceil(),
        PhaseAnimKind::WaitingWa => {
            let lw = (1.15 * scale).max(0.10 * s);
            (0.62 * s + 0.5 * lw + 1.5).ceil()
        }
        PhaseAnimKind::WaitingWc => {
            let lw = (1.10 * scale).max(0.11 * s);
            (0.45 * s + 0.5 * lw + 1.5).ceil()
        }
        PhaseAnimKind::ErrorCross => {
            let lw = (1.65 * scale).max(0.20 * s);
            (0.33 * s + 0.5 * lw + 1.5).ceil()
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub fn build_phase_slot_mode(
    kind: PhaseAnimKind,
    cx_px: f32,
    cy_px: f32,
    size_dp: f32,
    scale: f32,
    color_mode: PhaseColorMode,
    bg: SlotBgSpec,
    clamp_px: [i32; 4],
    surf_px: [u32; 2],
) -> PhaseIconSlot {
    let half = slot_half_extent_px(kind, size_dp, scale);
    let raw_x0 = (cx_px - half).floor() as i32;
    let raw_y0 = (cy_px - half).floor() as i32;
    let raw_x1 = (cx_px + half).ceil() as i32;
    let raw_y1 = (cy_px + half).ceil() as i32;
    let raw_w = (raw_x1 - raw_x0).max(0);
    let raw_h = (raw_y1 - raw_y0).max(0);
    let overflow = raw_w > MICRO_BUF_SIDE as i32 || raw_h > MICRO_BUF_SIDE as i32;
    let [cl, ct, cr, cb] = clamp_px;
    let sw = surf_px[0] as i32;
    let sh = surf_px[1] as i32;
    let x0 = raw_x0.max(cl).max(0).min(sw);
    let y0 = raw_y0.max(ct).max(0).min(sh);
    let x1 = raw_x1.min(cr).min(sw).max(x0);
    let y1 = raw_y1.min(cb).min(sh).max(y0);
    let rw = (x1 - x0).max(0) as u32;
    let rh = (y1 - y0).max(0) as u32;
    let final_overflow = overflow || rw > MICRO_BUF_SIDE || rh > MICRO_BUF_SIDE;
    PhaseIconSlot {
        bg,
        cx_px,
        cy_px,
        rect_x: x0.clamp(0, u16::MAX as i32) as u16,
        rect_y: y0.clamp(0, u16::MAX as i32) as u16,
        rect_w: rw.min(u16::MAX as u32) as u16,
        rect_h: rh.min(u16::MAX as u32) as u16,
        size_dp_q4: (size_dp * 16.0).round().clamp(1.0, f32::from(u16::MAX)) as u16,
        scale_q8: (scale * 256.0).round().clamp(1.0, f32::from(u16::MAX)) as u16,
        kind,
        color_mode,
        overflow_full_frame: final_overflow,
    }
}

#[allow(clippy::too_many_arguments)]
#[cfg_attr(not(test), allow(dead_code))]
pub fn build_phase_slot(
    kind: PhaseAnimKind,
    cx_px: f32,
    cy_px: f32,
    size_dp: f32,
    scale: f32,
    is_dark: bool,
    bg: SlotBgSpec,
    clamp_px: [i32; 4],
    surf_px: [u32; 2],
) -> PhaseIconSlot {
    build_phase_slot_mode(
        kind,
        cx_px,
        cy_px,
        size_dp,
        scale,
        resolve_phase_color_mode(is_dark, false),
        bg,
        clamp_px,
        surf_px,
    )
}

#[inline]
fn lerp_u8_fp(a: u8, b: u8, t_fp: i32) -> u8 {
    let t = t_fp.clamp(0, 65536) as i64;
    let v = (i64::from(a) * (65536 - t) + i64::from(b) * t + 32768) >> 16;
    v.clamp(0, 255) as u8
}

#[inline]
fn premul_ch(c: u8, a: u8) -> u8 {
    ((u32::from(c) * u32::from(a) + 127) / 255) as u8
}

#[inline]
fn inside_rounded_rect(px: f32, py: f32, x0: f32, y0: f32, x1: f32, y1: f32, r: f32) -> bool {
    if px < x0 || px > x1 || py < y0 || py > y1 {
        return false;
    }
    let rad = r.min((x1 - x0) * 0.5).min((y1 - y0) * 0.5).max(0.0);
    let dx = (x0 + rad - px).max(0.0).max(px - (x1 - rad));
    let dy = (y0 + rad - py).max(0.0).max(py - (y1 - rad));
    dx * dx + dy * dy <= rad * rad + 0.5
}

fn fill_slot_bg(dst: &mut [u8], slot: &PhaseIconSlot) {
    let (rw, rh) = (slot.rect_w as usize, slot.rect_h as usize);
    let (x0, y0) = (f32::from(slot.rect_x), f32::from(slot.rect_y));
    match slot.bg {
        SlotBgSpec::Solid { rgb } => {
            let px = [rgb[0], rgb[1], rgb[2], 255];
            for p in dst.as_chunks_mut::<4>().0 {
                *p = px;
            }
        }
        SlotBgSpec::SolidWithHGradWash {
            row_rgb,
            wash_left,
            wash_right,
            rx0_px,
            rw_px,
        } => {
            let inv_w = 65536.0 / f32::from(rw_px.max(1));
            let lp = [
                premul_ch(wash_left[0], wash_left[3]),
                premul_ch(wash_left[1], wash_left[3]),
                premul_ch(wash_left[2], wash_left[3]),
                wash_left[3],
            ];
            let rp = [
                premul_ch(wash_right[0], wash_right[3]),
                premul_ch(wash_right[1], wash_right[3]),
                premul_ch(wash_right[2], wash_right[3]),
                wash_right[3],
            ];
            for cx in 0..rw {
                let t_fp = (((x0 + cx as f32 + 0.5 - f32::from(rx0_px)) * inv_w).round() as i32)
                    .clamp(0, 65536);
                let sr = u32::from(lerp_u8_fp(lp[0], rp[0], t_fp));
                let sg = u32::from(lerp_u8_fp(lp[1], rp[1], t_fp));
                let sb = u32::from(lerp_u8_fp(lp[2], rp[2], t_fp));
                let sa = u32::from(lerp_u8_fp(lp[3], rp[3], t_fp));
                let inv = 255 - sa;
                let px = [
                    (sr + (u32::from(row_rgb[0]) * inv + 127) / 255).min(255) as u8,
                    (sg + (u32::from(row_rgb[1]) * inv + 127) / 255).min(255) as u8,
                    (sb + (u32::from(row_rgb[2]) * inv + 127) / 255).min(255) as u8,
                    255,
                ];
                for ry in 0..rh {
                    let off = (ry * rw + cx) * 4;
                    dst[off..off + 4].copy_from_slice(&px);
                }
            }
        }
        SlotBgSpec::VerticalGrad {
            top_rgb,
            bot_rgb,
            y0_px,
            y1_px,
            ..
        } => {
            let span = (f32::from(y1_px) - f32::from(y0_px)).max(1.0);
            let inv_h = 65536.0 / span;
            for ry in 0..rh {
                let py = y0 + ry as f32 + 0.5;
                let t_fp = (((py - f32::from(y0_px)) * inv_h).round() as i32).clamp(0, 65536);
                let px = [
                    lerp_u8_fp(top_rgb[0], bot_rgb[0], t_fp),
                    lerp_u8_fp(top_rgb[1], bot_rgb[1], t_fp),
                    lerp_u8_fp(top_rgb[2], bot_rgb[2], t_fp),
                    255,
                ];
                let off = ry * rw * 4;
                for p in dst[off..off + rw * 4].as_chunks_mut::<4>().0 {
                    *p = px;
                }
            }
        }
    }
}

/// Render one `PhaseIconSlot` through the shared `48×48` RGBA micro-buffer into BGRA `dib`.
/// Preserves outside-pill pixels when `VerticalGrad.clip_w > 0` (zero double-swizzle corners).
pub fn render_slot_into_dib(
    dib: &mut DibSurface,
    micro_buf: &mut [u8; MICRO_BUF_BYTES],
    slot: &PhaseIconSlot,
    t_ms: u64,
    reduced: bool,
) -> bool {
    let (rw, rh) = (u32::from(slot.rect_w), u32::from(slot.rect_h));
    if slot.overflow_full_frame || rw == 0 || rh == 0 || rw > MICRO_BUF_SIDE || rh > MICRO_BUF_SIDE
    {
        return false;
    }
    let (x0, y0) = (u32::from(slot.rect_x), u32::from(slot.rect_y));
    if x0.saturating_add(rw) > dib.width() || y0.saturating_add(rh) > dib.height() {
        return false;
    }
    let byte_len = (rw as usize) * (rh as usize) * 4;
    let slice = &mut micro_buf[..byte_len];
    let clip_pill = match slot.bg {
        SlotBgSpec::VerticalGrad {
            y0_px,
            y1_px,
            clip_x0,
            clip_w,
            clip_rad_q4,
            ..
        } if clip_w > 0 => Some((
            f32::from(clip_x0),
            f32::from(y0_px),
            f32::from(clip_x0) + f32::from(clip_w),
            f32::from(y1_px),
            f32::from(clip_rad_q4) / 16.0,
        )),
        _ => None,
    };
    fill_slot_bg(slice, slot);
    if let Some(mut pm) = PixmapMut::from_bytes(slice, rw, rh) {
        draw_phase_anim_kind_mode(
            &mut pm,
            slot.kind,
            slot.cx_px - x0 as f32,
            slot.cy_px - y0 as f32,
            slot.size_dp(),
            slot.scale(),
            t_ms,
            slot.color_mode,
            reduced,
            false,
        );
    } else {
        return false;
    }
    let stride = dib.stride_bytes();
    let row_bytes = (rw as usize) * 4;
    let dst = dib.pixels_mut();
    for ry in 0..rh as usize {
        let s_off = ry * row_bytes;
        let d_off = (y0 as usize + ry) * stride + (x0 as usize) * 4;
        if let Some((cx0, cy0, cx1, cy1, rad)) = clip_pill {
            let py = y0 as f32 + ry as f32 + 0.5;
            for rx in 0..rw as usize {
                let px = x0 as f32 + rx as f32 + 0.5;
                if inside_rounded_rect(px, py, cx0, cy0, cx1, cy1, rad) {
                    let sp = &slice[s_off + rx * 4..s_off + rx * 4 + 4];
                    dst[d_off + rx * 4..d_off + rx * 4 + 4]
                        .copy_from_slice(&[sp[2], sp[1], sp[0], sp[3]]);
                }
            }
        } else {
            dst[d_off..d_off + row_bytes].copy_from_slice(&slice[s_off..s_off + row_bytes]);
        }
    }
    if clip_pill.is_none() {
        dib.swizzle_rect_in_place(x0, y0, rw, rh);
    }
    true
}

pub fn slot_intersects_overlay(slot: &PhaseIconSlot, overlays: &[[i32; 4]]) -> bool {
    let [sx0, sy0, sx1, sy1] = slot.bounds_i32();
    overlays
        .iter()
        .any(|&[ox0, oy0, ox1, oy1]| sx0 < ox1 && sx1 > ox0 && sy0 < oy1 && sy1 > oy0)
}

#[derive(Debug, Clone, Copy)]
pub(crate) struct MainPanelGrad {
    pub top_rgb: [u8; 3],
    pub bot_rgb: [u8; 3],
    pub y0_px: i16,
    pub y1_px: i16,
    pub vp_top_px: i32,
    pub vp_bot_px: i32,
    pub surf_px: [u32; 2],
}

thread_local! {
    static ACTIVE_MAIN_SLOTS: Cell<Option<PhaseSlotList<MAX_MAIN_PHASE_SLOTS>>> = const { Cell::new(None) };
    static MAIN_SNAPSHOT_MODE: Cell<bool> = const { Cell::new(false) };
    static MAIN_REDUCE_MOTION: Cell<bool> = const { Cell::new(false) };
    static MAIN_PANEL_GRAD: Cell<Option<MainPanelGrad>> = const { Cell::new(None) };
}

pub(crate) struct PhaseSlotFrameGuard {
    prev_slots: Option<PhaseSlotList<MAX_MAIN_PHASE_SLOTS>>,
    prev_snap: bool,
    prev_reduce: bool,
    prev_grad: Option<MainPanelGrad>,
}

impl PhaseSlotFrameGuard {
    pub(crate) fn enter(snapshot_mode: bool, reduce_motion: bool) -> Self {
        Self {
            prev_slots: ACTIVE_MAIN_SLOTS.with(|c| c.replace(Some(PhaseSlotList::new()))),
            prev_snap: MAIN_SNAPSHOT_MODE.with(|c| c.replace(snapshot_mode)),
            prev_reduce: MAIN_REDUCE_MOTION.with(|c| c.replace(reduce_motion)),
            prev_grad: MAIN_PANEL_GRAD.with(|c| c.replace(None)),
        }
    }

    pub(crate) fn take(self) -> PhaseSlotList<MAX_MAIN_PHASE_SLOTS> {
        let out = ACTIVE_MAIN_SLOTS
            .with(|c| c.replace(self.prev_slots))
            .unwrap_or_default();
        MAIN_SNAPSHOT_MODE.with(|c| c.set(self.prev_snap));
        MAIN_REDUCE_MOTION.with(|c| c.set(self.prev_reduce));
        MAIN_PANEL_GRAD.with(|c| c.set(self.prev_grad));
        std::mem::forget(self);
        out
    }
}

impl Drop for PhaseSlotFrameGuard {
    fn drop(&mut self) {
        ACTIVE_MAIN_SLOTS.with(|c| c.set(self.prev_slots));
        MAIN_SNAPSHOT_MODE.with(|c| c.set(self.prev_snap));
        MAIN_REDUCE_MOTION.with(|c| c.set(self.prev_reduce));
        MAIN_PANEL_GRAD.with(|c| c.set(self.prev_grad));
    }
}

pub(crate) fn set_main_panel_grad(grad: MainPanelGrad) {
    MAIN_PANEL_GRAD.with(|c| c.set(Some(grad)));
}

pub(crate) fn main_panel_grad() -> Option<MainPanelGrad> {
    MAIN_PANEL_GRAD.with(Cell::get)
}

pub(crate) fn record_main_phase_slot(slot: PhaseIconSlot) {
    ACTIVE_MAIN_SLOTS.with(|c| {
        if let Some(mut list) = c.get() {
            list.push_slot(slot);
            c.set(Some(list));
        }
    });
}

pub(crate) fn main_frame_snapshot_mode() -> bool {
    MAIN_SNAPSHOT_MODE.with(Cell::get)
}

pub(crate) fn main_frame_reduce_motion() -> bool {
    MAIN_REDUCE_MOTION.with(Cell::get)
}
