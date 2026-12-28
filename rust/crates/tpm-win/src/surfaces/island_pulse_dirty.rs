#![forbid(unsafe_code)]

//! Dynamic Island Phase 1 dirty-rect micro-buffer pulse updater and `D-53` elapsed bucket helper.
//! Reconstructs `<= 8` icon slots in the shared `48×48` (`9.0 KB`) buffer, then presents via ULW.

use super::island::IslandSurface;
use super::layered_shadow::{
    pad_px as shadow_pad_px, window_pos_from_content, ISLAND_SHADOW_PAD_DP,
};
use super::SharedRenderer;
use crate::render::agent_phase_anim::render_slot_into_dib;
use crate::state::ViewState;

/// `D-53` redraw bucket: per-second below 1h, per-minute at `>= 1h` (eliminates 60x wasted renders).
#[inline]
pub(crate) const fn elapsed_bucket_for_secs(secs: u64) -> u64 {
    if secs < 3600 {
        secs
    } else {
        3600 + secs / 60
    }
}

/// Stable FNV-1a digest over active timed rows' `D-53` elapsed buckets (`None` when none active).
pub(crate) fn island_elapsed_bucket(state: &ViewState, tick_delta_secs: u64) -> Option<u64> {
    let mut hash = 0xcbf2_9ce4_8422_2325_u64;
    let mut any = false;
    for row in &state.agents {
        if row.phase.is_pulsing() {
            if let Some(base) = row.elapsed_base_secs {
                let b = elapsed_bucket_for_secs(base.saturating_add(tick_delta_secs));
                hash ^= b;
                hash = hash.wrapping_mul(0x100_0000_01b3);
                any = true;
            }
        }
    }
    any.then_some(hash)
}

pub(super) fn blend_interior_to_shell(
    dib: &mut crate::win32_sys::dib::DibSurface,
    shell_rgb: [u8; 3],
    pad: u32,
    cw: u32,
    ch: u32,
    y_start: u32,
    content_alpha: f32,
) {
    let a = content_alpha.clamp(0.0, 1.0);
    let y0 = y_start.max(pad).min(pad.saturating_add(ch));
    let y1 = pad.saturating_add(ch).saturating_sub(1).min(dib.height());
    let x0 = pad.saturating_add(1).min(dib.width());
    let x1 = pad.saturating_add(cw).saturating_sub(1).min(dib.width());
    if x0 >= x1 || y0 >= y1 {
        return;
    }
    let (sr, sg, sb) = (
        f32::from(shell_rgb[0]),
        f32::from(shell_rgb[1]),
        f32::from(shell_rgb[2]),
    );
    let stride = dib.stride_bytes();
    let px = dib.pixels_mut();
    for y in y0 as usize..y1 as usize {
        let row = y * stride;
        for x in x0 as usize..x1 as usize {
            let off = row + x * 4;
            if px[off + 3] == 255 {
                px[off] = (sb + (f32::from(px[off]) - sb) * a)
                    .round()
                    .clamp(0.0, 255.0) as u8;
                px[off + 1] = (sg + (f32::from(px[off + 1]) - sg) * a)
                    .round()
                    .clamp(0.0, 255.0) as u8;
                px[off + 2] = (sr + (f32::from(px[off + 2]) - sr) * a)
                    .round()
                    .clamp(0.0, 255.0) as u8;
            }
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_expanded_phase_and_record(
    view: &mut tiny_skia::PixmapMut<'_>,
    phase: crate::state::AgentPhase,
    cx_dp: f32,
    cy_dp: f32,
    pad_f: f32,
    pad_dp: f32,
    s: f32,
    row_rgb: [u8; 3],
    rx0: f32,
    ry0: f32,
    rw: f32,
    rh: f32,
    brand_x: f32,
    is_approval: bool,
    pal: &tpm_core::presentation::SemanticPalette,
    reduced: bool,
    snapshot: bool,
    slots: Option<
        &mut crate::render::agent_phase_anim::PhaseSlotList<
            { crate::render::agent_phase_anim::MAX_ISLAND_PHASE_SLOTS },
        >,
    >,
    surf_px: [u32; 2],
) {
    use super::island_geom::{rgb_color, ISLAND_SOFT};
    use crate::render::agent_phase_anim::{build_phase_slot, phase_anim_kind_for, SlotBgSpec};
    crate::render::agent_phase_anim::draw_agent_phase_icon(
        view,
        phase,
        pad_f + cx_dp * s,
        pad_f + cy_dp * s,
        8.5,
        s,
        false,
        reduced,
        snapshot,
        rgb_color(row_rgb, 255),
        pal,
    );
    if let (Some(slots), Some(k)) = (slots, phase_anim_kind_for(phase, false)) {
        if phase.is_pulsing() {
            let left_cl = if is_approval {
                (rx0 + 3.0 * s).ceil() as i32
            } else {
                rx0.ceil() as i32
            };
            let clamp = [
                left_cl,
                ry0.ceil() as i32,
                ((pad_dp + brand_x) * s).floor() as i32,
                (ry0 + rh).floor() as i32,
            ];
            let bg = if is_approval {
                SlotBgSpec::SolidWithHGradWash {
                    row_rgb,
                    wash_left: ISLAND_SOFT.approval_wash_left,
                    wash_right: ISLAND_SOFT.approval_wash_right,
                    rx0_px: rx0.round().clamp(0.0, f32::from(u16::MAX)) as u16,
                    rw_px: rw.round().clamp(1.0, f32::from(u16::MAX)) as u16,
                }
            } else {
                SlotBgSpec::Solid { rgb: row_rgb }
            };
            slots.push_slot(build_phase_slot(
                k,
                pad_f + cx_dp * s,
                pad_f + cy_dp * s,
                8.5,
                s,
                true,
                bg,
                clamp,
                surf_px,
            ));
        }
    }
}

/// Update `<= 8` Dynamic Island phase-icon slots using the shared `48×48` micro-buffer and ULW.
/// Returns the number of slots updated. Caller must ensure `!is_dragging && !morph.is_active()`.
pub(super) fn update_island_dirty_slots(
    island: &mut IslandSurface,
    now_ms: u64,
    renderer: &SharedRenderer,
) -> Result<usize, String> {
    let Some(dib) = island.backing.dib_mut() else {
        return Ok(0);
    };
    let Ok(mut micro) = renderer.phase_micro_buf.try_borrow_mut() else {
        return Ok(0);
    };
    dib.gdi_flush();
    let mut updated = 0usize;
    for slot in island.phase_slots.iter() {
        if render_slot_into_dib(dib, &mut micro, slot, now_ms, false) {
            updated += 1;
        }
    }
    drop(micro);
    if updated > 0 {
        let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, island.scale);
        island.backing.present_layered(
            &island.win,
            window_pos_from_content(island.pos, pad),
            255,
        )?;
    }
    Ok(updated)
}
