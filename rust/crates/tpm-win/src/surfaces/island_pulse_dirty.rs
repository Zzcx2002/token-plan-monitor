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

#[cfg(test)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum IslandTickPath {
    None,
    DirtySlots(usize),
    FullRender,
}

#[allow(clippy::too_many_arguments)]
pub(super) fn blend_interior_to_shell(
    dib: &mut crate::win32_sys::dib::DibSurface,
    shell_rgb: [u8; 3],
    pad: u32,
    cw: u32,
    ch: u32,
    y_start: u32,
    radius_px: f32,
    scale: f32,
    content_alpha: f32,
) {
    let a = content_alpha.clamp(0.0, 1.0);
    let inset = (1.5 * scale).ceil().max(2.0);
    let ix0 = pad as f32 + inset;
    let iy0 = pad as f32 + inset;
    let ix1 = (pad.saturating_add(cw)) as f32 - inset;
    let iy1 = (pad.saturating_add(ch)) as f32 - inset;
    if ix0 >= ix1 || iy0 >= iy1 {
        return;
    }
    let ir = (radius_px - inset).max(0.0);
    let y0 = (y_start as f32).max(iy0).floor() as u32;
    let y1 = iy1.ceil().min(dib.height() as f32) as u32;
    let x0 = ix0.floor().max(0.0) as u32;
    let x1 = ix1.ceil().min(dib.width() as f32) as u32;
    if x0 >= x1 || y0 >= y1 {
        return;
    }
    let (cx_lo, cx_hi) = (
        (ix0 + ir).min((ix0 + ix1) * 0.5),
        (ix1 - ir).max((ix0 + ix1) * 0.5),
    );
    let (cy_lo, cy_hi) = (
        (iy0 + ir).min((iy0 + iy1) * 0.5),
        (iy1 - ir).max((iy0 + iy1) * 0.5),
    );
    let ir_sq = ir * ir;
    let (sr, sg, sb) = (
        f32::from(shell_rgb[0]),
        f32::from(shell_rgb[1]),
        f32::from(shell_rgb[2]),
    );
    let stride = dib.stride_bytes();
    let px = dib.pixels_mut();
    for y in y0 as usize..y1 as usize {
        let py = y as f32 + 0.5;
        let dy = py - py.clamp(cy_lo, cy_hi);
        let row = y * stride;
        for x in x0 as usize..x1 as usize {
            let pxf = x as f32 + 0.5;
            let dx = pxf - pxf.clamp(cx_lo, cx_hi);
            if dx * dx + dy * dy > ir_sq {
                continue;
            }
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
    use super::island_geom::ISLAND_SOFT;
    use crate::render::agent_phase_anim::{
        build_phase_slot_mode, draw_agent_phase_icon_mode, phase_anim_kind_for, PhaseColorMode,
        SlotBgSpec,
    };
    let _ = pal;
    draw_agent_phase_icon_mode(
        view,
        phase,
        pad_f + cx_dp * s,
        pad_f + cy_dp * s,
        8.5,
        s,
        false,
        reduced,
        snapshot,
        PhaseColorMode::StdDark,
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
            slots.push_slot(build_phase_slot_mode(
                k,
                pad_f + cx_dp * s,
                pad_f + cy_dp * s,
                8.5,
                s,
                PhaseColorMode::StdDark,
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
    let mut union: Option<[i32; 4]> = None;
    for slot in island.phase_slots.iter() {
        if render_slot_into_dib(dib, &mut micro, slot, now_ms, false) {
            let b = slot.bounds_i32();
            union = Some(match union {
                None => b,
                Some(u) => [
                    u[0].min(b[0]),
                    u[1].min(b[1]),
                    u[2].max(b[2]),
                    u[3].max(b[3]),
                ],
            });
            updated += 1;
        }
    }
    drop(micro);
    if let Some(dirty) = union {
        let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, island.scale);
        let _ = island.backing.present_layered_dirty(
            &island.win,
            window_pos_from_content(island.pos, pad),
            255,
            dirty,
        )?;
    }
    Ok(updated)
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeSet;

    use super::*;
    use crate::state::{fixture_view_state, AgentPhase, AgentRowView};
    use crate::surfaces::island::MorphStage;
    use crate::surfaces::island_geom::ISLAND_SOFT;
    use crate::surfaces::island_render::render_island_frame_morphed;
    use crate::surfaces::SurfaceBacking;
    use crate::win32_sys::dib::DibSurface;
    use crate::win32_sys::window::{Win32Window, WindowSpec};

    #[test]
    fn blend_interior_fades_header_and_preserves_rounded_border() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
        let (pad, cw, ch) = (12u32, 120u32, 60u32);
        let mut dib = DibSurface::new(cw + pad * 2, ch + pad * 2)?;
        for px in dib.pixels_mut().as_chunks_mut::<4>().0 {
            *px = [200, 200, 200, 255];
        }
        let before = dib.pixels().to_vec();
        blend_interior_to_shell(
            &mut dib,
            ISLAND_SOFT.shell,
            pad,
            cw,
            ch,
            pad + 2,
            16.0,
            1.0,
            0.5,
        );
        let stride = dib.stride_bytes();
        // Header interior pixel (x=pad+40, y=pad+8) smoothly blends halfway toward shell.
        let hdr = (pad as usize + 8) * stride + (pad as usize + 40) * 4;
        assert!(dib.pixels()[hdr + 2] < 200 && dib.pixels()[hdr + 2] > ISLAND_SOFT.shell[0]);
        // Outer perimeter 1px border (top, bottom, left, right, corner) stays untouched.
        for (x, y) in [
            (pad + 60, pad),
            (pad + 60, pad + ch - 1),
            (pad, pad + 30),
            (pad + cw - 1, pad + 30),
            (pad + 2, pad + 2),
        ] {
            let off = y as usize * stride + x as usize * 4;
            assert_eq!(&dib.pixels()[off..off + 4], &before[off..off + 4]);
        }
        Ok(())
    }

    #[test]
    fn collapse_crossfade_smoothly_fades_header_without_border_dim() -> Result<(), String> {
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let mut st = (*fixture_view_state(true, false)).clone();
        st.agent_enabled = true;
        st.agent_show_island = true;
        st.agents = vec![AgentRowView {
            title: "Claude Code".to_string(),
            brand_id: "claude_code".to_string(),
            phase: AgentPhase::Running,
            status_text: "运行中".to_string(),
            is_subagent: false,
            is_last_child: true,
            elapsed_label: "00:12".to_string(),
            subagent_count: 0,
            subagent_kind: String::new(),
            elapsed_base_secs: Some(12),
            is_orca: false,
            is_bot: false,
            source: "hook".to_string(),
            workspace: None,
            remote_host: None,
        }];
        let win = Win32Window::create(&WindowSpec {
            title: "Crossfade Test",
            x: 0,
            y: 0,
            width: 420,
            height: 220,
            layered: true,
            tool_window: true,
            resizable: false,
            is_dark: true,
            surface_rgb: (20, 22, 27),
            border_rgb: (50, 54, 64),
            small_round: false,
        })?;
        let ren = SharedRenderer::new();
        let mut backing = SurfaceBacking::new();
        let collapsed = BTreeSet::new();
        let mut hits = Vec::new();
        let mut tip_hits = Vec::new();
        let mut pin = (0.0, 0.0, 0.0, 0.0);
        let mut footer = None;
        let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, 1.0) as usize;
        let mut sample =
            |backing: &mut SurfaceBacking, alpha: f32| -> Result<(u64, [u8; 4]), String> {
                render_island_frame_morphed(
                    &win,
                    backing,
                    (0, 0),
                    1.0,
                    false,
                    false,
                    0.0,
                    0.25,
                    true,
                    0,
                    0.0,
                    600.0,
                    0,
                    &collapsed,
                    &mut hits,
                    &mut tip_hits,
                    None,
                    &mut pin,
                    &mut footer,
                    392.0,
                    120.0,
                    Some(16.0),
                    MorphStage::Crossfade(alpha),
                    false,
                    true,
                    None,
                    false,
                    &st,
                    &ren,
                )?;
                let dib = backing.dib_mut().ok_or("no dib")?;
                let stride = dib.stride_bytes();
                let px = dib.pixels();
                let mut hdr_energy = 0u64;
                for y in (pad + 6)..(pad + 34) {
                    let row = y * stride;
                    for x in (pad + 8)..(pad + 384) {
                        let off = row + x * 4;
                        hdr_energy += u64::from(px[off].saturating_sub(ISLAND_SOFT.shell[2]))
                            + u64::from(px[off + 1].saturating_sub(ISLAND_SOFT.shell[1]))
                            + u64::from(px[off + 2].saturating_sub(ISLAND_SOFT.shell[0]));
                    }
                }
                let bot = (pad + 119) * stride + (pad + 196) * 4;
                Ok((hdr_energy, [px[bot], px[bot + 1], px[bot + 2], px[bot + 3]]))
            };
        let (e95, b95) = sample(&mut backing, 0.95)?;
        let (e50, b50) = sample(&mut backing, 0.50)?;
        let (e05, b05) = sample(&mut backing, 0.05)?;
        assert!(
            e95 > e50 && e50 > e05,
            "header must fade smoothly: {e95} > {e50} > {e05}"
        );
        assert_eq!(b95, b50);
        assert_eq!(b50, b05);
        Ok(())
    }
}
