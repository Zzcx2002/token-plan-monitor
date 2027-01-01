#![forbid(unsafe_code)]

//! Two-pass L3 overlay engine (`+0` extra `Pixmap`, `+0 GDI`, `+0 HWND`).

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::SemanticPalette;

pub(crate) use crate::main_window::body_clip::{
    layout_select_popup, try_queue_select_popup, OverlayFrameGuard, SELECT_POPUP_PAD_DP,
    SELECT_POPUP_ROW_H_DP,
};
pub(crate) use crate::main_window::chrome::{
    layout_export_toast, layout_hover_tooltip, ExportToastSpec, HoverTooltipSpec,
};
use crate::main_window::chrome::{paint_export_toast, paint_hover_tooltip};
use crate::main_window::controls::{
    fit_dp, push_text, push_text_centered, HitAction, HitRegion, TextBufItem,
};
#[cfg(test)]
pub(crate) use crate::main_window::overlay_anim::SELECT_POPUP_MAX_H_DP;
use crate::main_window::sidebar_layout::ShellLayout;
pub(crate) use crate::main_window::widgets::{layout_rail_tooltip, RailTooltipSpec};
#[cfg(test)]
pub(crate) use crate::main_window::widgets::{
    rail_tooltip_width_dp, RAIL_LABELS, RAIL_TOOLTIP_SLIDE_DP,
};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color, rgb_color, stroke_rounded_rect};
use crate::render::icons::draw_checkmark;
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::surfaces::dib_pixmap_mut;
use crate::win32_sys::dib::DibSurface;
use crate::win32_sys::dwrite::{DWriteEngine, TextRole};

pub(crate) const OVERLAY_SHADOW_PAD_DP: f32 = 8.0;
pub(crate) const SELECT_POPUP_RADIUS_DP: f32 = 10.0;

#[derive(Debug, Clone)]
pub(crate) struct SelectPopupSpec {
    pub x: f32,
    pub anchor_top: f32,
    pub anchor_bottom: f32,
    pub w: f32,
    pub items: Vec<(String, bool, HitAction)>,
    pub brand_ids: Vec<String>,
    pub is_dark: bool,
}

#[derive(Debug, Default)]
pub(crate) struct OverlayQueue {
    pub vp_top: f32,
    pub vp_bot: f32,
    pub win_w: f32,
    pub select_popups: Vec<SelectPopupSpec>,
    pub rail_tooltip: Option<RailTooltipSpec>,
    pub export_toast: Option<ExportToastSpec>,
}

#[derive(Debug, Clone)]
pub(crate) struct LaidOutSelectPopup {
    pub rect: [f32; 4],
    pub first_row: usize,
    pub visible_rows: usize,
    pub max_scroll: f32,
    pub scroll_y: f32,
    pub spec: SelectPopupSpec,
    pub reveal_rect: Option<[f32; 4]>,
    pub interactive: bool,
}

#[derive(Debug, Default)]
pub(crate) struct OverlayLayout {
    pub select_popups: Vec<LaidOutSelectPopup>,
    pub rail_tooltip: Option<RailTooltipSpec>,
    pub hover_tooltip: Option<HoverTooltipSpec>,
    pub export_toast: Option<ExportToastSpec>,
    pub overlay_rects_px: Vec<[i32; 4]>,
    pub bbox_dp: Option<[f32; 4]>,
}

impl OverlayLayout {
    pub(crate) fn is_empty(&self) -> bool {
        self.select_popups.is_empty()
            && self.rail_tooltip.is_none()
            && self.hover_tooltip.is_none()
            && self.export_toast.is_none()
    }

    pub(crate) fn hit_contains_popup(&self, x: f32, y: f32) -> bool {
        self.select_popups
            .iter()
            .filter(|p| p.interactive)
            .any(|p| {
                let [rx, ry, rw, rh] = p.rect;
                x >= rx && x <= rx + rw && y >= ry && y <= ry + rh
            })
    }

    pub(crate) fn primary_select_scroll_info(&self) -> Option<([f32; 4], f32)> {
        self.select_popups
            .iter()
            .find(|p| p.interactive)
            .map(|p| (p.rect, p.max_scroll))
    }

    pub(crate) fn record_external_rect(&mut self, r: [f32; 4], s: f32) -> [i32; 4] {
        self.record_rect(r, s)
    }

    fn record_rect(&mut self, r: [f32; 4], s: f32) -> [i32; 4] {
        self.bbox_dp = Some(self.bbox_dp.map_or(r, |[bx, by, bw, bh]| {
            let (x0, y0) = (bx.min(r[0]), by.min(r[1]));
            let (x1, y1) = ((bx + bw).max(r[0] + r[2]), (by + bh).max(r[1] + r[3]));
            [x0, y0, (x1 - x0).max(0.0), (y1 - y0).max(0.0)]
        }));
        let x0 = (r[0] * s).floor() as i32;
        let y0 = (r[1] * s).floor() as i32;
        let x1 = ((r[0] + r[2]) * s).ceil() as i32;
        let y1 = ((r[1] + r[3]) * s).ceil() as i32;
        let px = [x0, y0, (x1 - x0).max(0), (y1 - y0).max(0)];
        self.overlay_rects_px.push(px);
        px
    }

    #[cfg(any(test, feature = "ui-snapshot"))]
    pub(crate) fn push_hover_tooltip(
        &mut self,
        lines: &[String],
        hx: f32,
        hy: f32,
        win_w: f32,
        win_h: f32,
        scale: f32,
    ) -> Option<[i32; 4]> {
        self.push_hover_tooltip_offset(lines, hx, hy, win_w, win_h, scale, 0.0)
    }

    #[allow(clippy::too_many_arguments)]
    pub(crate) fn push_hover_tooltip_offset(
        &mut self,
        lines: &[String],
        hx: f32,
        hy: f32,
        win_w: f32,
        win_h: f32,
        scale: f32,
        dy_dp: f32,
    ) -> Option<[i32; 4]> {
        let mut spec = layout_hover_tooltip(lines, hx, hy, win_w, win_h)?;
        if dy_dp > 0.01 {
            spec.rect[1] = (spec.rect[1] + dy_dp).min((win_h - spec.rect[3] - 8.0).max(8.0));
        }
        let px = self.record_rect(spec.rect, scale);
        self.hover_tooltip = Some(spec);
        Some(px)
    }

    pub(crate) fn swizzle_bbox_px(&self, dw: u32, dh: u32, s: f32) -> (u32, u32, u32, u32) {
        let Some([x, y, w, h]) = self.bbox_dp.filter(|r| r[2] > 0.0 && r[3] > 0.0) else {
            return (0, 0, 0, 0);
        };
        let p = OVERLAY_SHADOW_PAD_DP;
        let x0 = (((x - p) * s).floor().max(0.0) as u32).min(dw);
        let y0 = (((y - p) * s).floor().max(0.0) as u32).min(dh);
        let x1 = (((x + w + p) * s).ceil().max(0.0) as u32).min(dw);
        let y1 = (((y + h + p) * s).ceil().max(0.0) as u32).min(dh);
        (x0, y0, x1.saturating_sub(x0), y1.saturating_sub(y0))
    }
}

#[inline]
fn fill_rr(pm: &mut PixmapMut<'_>, r: [f32; 4], rad: f32, s: f32, c: Color) {
    fill_rounded_rect(pm, r[0] * s, r[1] * s, r[2] * s, r[3] * s, rad * s, c);
}

pub(super) fn draw_popup_shadow(
    pm: &mut PixmapMut<'_>,
    r: [f32; 4],
    rad: f32,
    s: f32,
    is_dark: bool,
) {
    let (rgb, layers) = if is_dark {
        ((0, 0, 0), [(8.0, 8.0, 28), (5.0, 4.0, 38), (2.0, 1.0, 48)])
    } else {
        (
            (15, 23, 42),
            [(8.0, 8.0, 10), (5.0, 4.0, 16), (2.0, 1.0, 22)],
        )
    };
    for (sp, dy, a) in layers {
        let sr = [r[0] - sp, r[1] + dy - sp, r[2] + sp * 2.0, r[3] + sp];
        fill_rr(pm, sr, rad + sp * 0.5, s, rgb_color(rgb, a));
    }
}

pub(crate) fn draw_l3_panel(
    pm: &mut PixmapMut<'_>,
    r: [f32; 4],
    rad: f32,
    border: Option<Color>,
    s: f32,
    is_dark: bool,
) {
    let pid = crate::render::palette_presets::active_frame_palette();
    let pal = crate::render::palette_presets::resolve_palette_preset(is_dark, pid);
    let fill = hex_color(pal.card_elevated, 255);
    let bd = border.unwrap_or_else(|| {
        if pid == crate::state_dashboard::PaletteId::Hc {
            hex_color(pal.border, 255)
        } else if is_dark {
            rgb_color((255, 255, 255), 26)
        } else {
            rgb_color((15, 23, 42), 20)
        }
    });
    draw_popup_shadow(pm, r, rad, s, is_dark);
    fill_rr(pm, r, rad, s, fill);
    stroke_rounded_rect(pm, r[0] * s, r[1] * s, r[2] * s, r[3] * s, rad * s, 1.0, bd);
}

pub(crate) fn layout_overlays(
    queue: &OverlayQueue,
    shell: &ShellLayout,
    scale: f32,
    popup_scroll: f32,
) -> OverlayLayout {
    let mut out = OverlayLayout::default();
    let vp_top = if queue.vp_top > 0.0 {
        queue.vp_top
    } else {
        shell.clip_top
    };
    let vp_bot = if queue.vp_bot > 0.0 {
        queue.vp_bot
    } else {
        shell.viewport_bottom
    };
    let win_w = if queue.win_w > 0.0 {
        queue.win_w
    } else {
        shell.win_w
    };
    for spec in &queue.select_popups {
        let (rect, first_row, visible_rows, max_scroll, scroll_y) = layout_select_popup(
            spec.x,
            spec.anchor_top,
            spec.anchor_bottom,
            spec.w,
            spec.items.len(),
            vp_top,
            vp_bot,
            win_w,
            popup_scroll,
            shell.sidebar_w,
        );
        out.record_rect(rect, scale);
        out.select_popups.push(LaidOutSelectPopup {
            rect,
            first_row,
            visible_rows,
            max_scroll,
            scroll_y,
            spec: spec.clone(),
            reveal_rect: None,
            interactive: true,
        });
    }
    if let Some(rt) = &queue.rail_tooltip {
        out.record_rect(rt.rect, scale);
        out.rail_tooltip = Some(rt.clone());
    }
    if let Some(et) = &queue.export_toast {
        out.record_rect(et.rect, scale);
        out.export_toast = Some(et.clone());
    }
    out
}

#[allow(clippy::too_many_arguments)]
fn paint_select_popup(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    p: &LaidOutSelectPopup,
    icons: Option<&BrandIconPool>,
    hover_pos: Option<(f32, f32)>,
    scale: f32,
    palette: &SemanticPalette,
) {
    let [x, y, w, h] = p.reveal_rect.unwrap_or(p.rect);
    let is_dark = palette.name == "dark";
    let (pad, rh) = (SELECT_POPUP_PAD_DP, SELECT_POPUP_ROW_H_DP);
    draw_l3_panel(
        pm,
        [x, y, w, h],
        SELECT_POPUP_RADIUS_DP,
        None,
        scale,
        is_dark,
    );
    if p.interactive {
        hits.push(HitRegion {
            x,
            y,
            w,
            h,
            action: HitAction::None,
            tooltip: None,
        });
    }
    let has_icons = icons.is_some() && p.spec.brand_ids.iter().any(|s| !s.is_empty());
    let gutter = if p.max_scroll > 0.5 && p.reveal_rect.is_none() {
        6.0
    } else {
        0.0
    };
    let (rx, rw) = (x + pad, (w - pad * 2.0 - gutter).max(20.0));
    let tx = if has_icons { x + 32.0 } else { x + 12.0 };
    let tw = (w - (tx - x) - 24.0 - gutter).max(20.0);
    let (sel_fill, sel_hex, is_hc) =
        crate::main_window::overlay_anim::select_popup_selected_style(is_dark);
    let iter = p
        .spec
        .items
        .iter()
        .enumerate()
        .skip(p.first_row)
        .take(p.visible_rows);
    for (vi, (idx, (lbl, sel, act))) in iter.enumerate() {
        let ry = p.rect[1] + pad + vi as f32 * rh;
        if p.reveal_rect.is_some() && (ry < y + pad - 0.5 || ry + rh > y + h - pad + 0.5) {
            continue;
        }
        let hov = p.interactive
            && hover_pos
                .is_some_and(|(hx, hy)| hx >= rx && hx <= rx + rw && hy >= ry && hy <= ry + rh);
        let (ht, pt) = if p.interactive {
            crate::main_window::anim::frame_hover_press_or(act, hov)
        } else {
            (0.0, 0.0)
        };
        let eff_h = if hov { ht.max(0.25) } else { ht };
        let ins = crate::main_window::anim::press_inset_px(pt, scale) / scale.max(0.5);
        if *sel {
            fill_rr(
                pm,
                [rx + ins, ry + ins, rw - ins * 2.0, rh - ins * 2.0],
                6.0,
                scale,
                sel_fill,
            );
            if is_hc {
                let r = [rx + ins, ry + ins, rw - ins * 2.0, rh - ins * 2.0];
                stroke_rounded_rect(
                    pm,
                    r[0] * scale,
                    r[1] * scale,
                    r[2] * scale,
                    r[3] * scale,
                    6.0 * scale,
                    1.0,
                    hex_color(sel_hex, 255),
                );
            }
            let cx = (x + w - 16.0 - gutter) * scale;
            draw_checkmark(
                pm,
                cx,
                (ry + rh * 0.5) * scale,
                10.0 * scale,
                hex_color(sel_hex, 255),
            );
        } else if eff_h > 0.01 || pt > 0.01 {
            let base_a = if is_dark { 18.0 } else { 13.0 };
            let ha = (base_a * eff_h + 14.0 * pt).round().clamp(1.0, 48.0) as u8;
            let hov_fill = if is_dark {
                rgb_color((255, 255, 255), ha)
            } else {
                rgb_color((15, 23, 42), ha)
            };
            fill_rr(
                pm,
                [rx + ins, ry + ins, rw - ins * 2.0, rh - ins * 2.0],
                6.0,
                scale,
                hov_fill,
            );
        }
        if let Some((pool, bid)) = icons
            .zip(p.spec.brand_ids.get(idx))
            .filter(|(_, b)| !b.is_empty())
        {
            draw_resolved_icon_dp(
                pm,
                pool,
                IconRef::resolve(bid),
                x + 12.0,
                ry + 7.0,
                14.0,
                scale,
                p.spec.is_dark,
            );
        }
        let role = if *sel {
            TextRole::BodyBold
        } else {
            TextRole::Body
        };
        let fg = if *sel { sel_hex } else { palette.text };
        push_text(
            texts,
            fit_dp(lbl, tw, 12.0),
            tx,
            ry + 6.0,
            tw,
            18.0,
            role,
            12.0,
            fg,
        );
        if p.interactive {
            hits.push(HitRegion {
                x: rx,
                y: ry,
                w: rw,
                h: rh,
                action: act.clone(),
                tooltip: None,
            });
        }
    }
    if p.max_scroll > 0.5 && p.reveal_rect.is_none() {
        let trk = (h - 12.0).max(16.0);
        let th = (trk * (trk / (p.spec.items.len() as f32 * rh).max(1.0))).clamp(16.0, trk);
        let ty = y + 6.0 + (trk - th) * (p.scroll_y / p.max_scroll).clamp(0.0, 1.0);
        let tc = if is_dark {
            rgb_color((255, 255, 255), 88)
        } else {
            rgb_color((15, 23, 42), 72)
        };
        fill_rr(pm, [x + w - 5.0, ty, 3.0, th], 1.5, scale, tc);
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_overlays_pass2(
    dib: &mut DibSurface,
    layout: &OverlayLayout,
    overlay_texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    icons: &BrandIconPool,
    dwrite: Option<&DWriteEngine>,
    hover_pos: Option<(f32, f32)>,
    h_dp: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> Result<(), String> {
    if layout.is_empty() {
        return Ok(());
    }
    let (rx0, ry0, rw, rh) = layout.swizzle_bbox_px(dib.width(), dib.height(), scale);
    if rw == 0 || rh == 0 {
        return Ok(());
    }
    overlay_texts.clear();
    dib.gdi_flush();
    dib.swizzle_rect_in_place(rx0, ry0, rw, rh);
    {
        let mut pmut = dib_pixmap_mut(dib)?;
        for popup in &layout.select_popups {
            paint_select_popup(
                &mut pmut,
                overlay_texts,
                hits,
                popup,
                Some(icons),
                hover_pos,
                scale,
                palette,
            );
        }
        if let Some(rt) = &layout.rail_tooltip {
            crate::main_window::sidebar::draw_rail_tooltip(
                &mut pmut,
                overlay_texts,
                rt,
                scale,
                palette,
            );
        }
        if let Some(ht) = &layout.hover_tooltip {
            paint_hover_tooltip(&mut pmut, overlay_texts, ht, scale, palette);
        }
        if let Some(et) = &layout.export_toast {
            paint_export_toast(&mut pmut, overlay_texts, et, scale, palette);
        }
    }
    dib.swizzle_rect_in_place(rx0, ry0, rw, rh);
    if !overlay_texts.is_empty() {
        crate::main_window::chrome::set_body_clip_bottom(h_dp);
        crate::main_window::chrome::draw_main_texts(dib, overlay_texts, dwrite, scale);
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn enqueue_or_draw_select_popup(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    anchor_top: f32,
    anchor_bottom: f32,
    w: f32,
    scale: f32,
    items: &[(String, bool, HitAction)],
    icon_ctx: Option<(&BrandIconPool, bool, &[&str])>,
    palette: &SemanticPalette,
) {
    let brand_ids = icon_ctx.map_or_else(Vec::new, |(_, _, ids)| {
        ids.iter().map(|s| (*s).to_string()).collect()
    });
    let is_dark = icon_ctx.map_or_else(|| palette.name == "dark", |(_, d, _)| d);
    let spec = SelectPopupSpec {
        x,
        anchor_top,
        anchor_bottom,
        w,
        items: items.to_vec(),
        brand_ids,
        is_dark,
    };
    if try_queue_select_popup(&spec) {
        return;
    }
    let inv = 1.0 / scale.max(0.5);
    let (vh, vw) = (pm.height() as f32 * inv, pm.width() as f32 * inv);
    let (sidebar_w, _, _) = crate::main_window::body_clip::current_edit_x_bounds();
    let (rect, first_row, visible_rows, max_scroll, scroll_y) = layout_select_popup(
        x,
        anchor_top,
        anchor_bottom,
        w,
        items.len(),
        0.0,
        vh,
        vw,
        0.0,
        sidebar_w,
    );
    let laid = LaidOutSelectPopup {
        rect,
        first_row,
        visible_rows,
        max_scroll,
        scroll_y,
        spec,
        reveal_rect: None,
        interactive: true,
    };
    paint_select_popup(
        pm,
        texts,
        hits,
        &laid,
        icon_ctx.map(|(p, _, _)| p),
        None,
        scale,
        palette,
    );
}

pub(crate) fn draw_rail_tooltip(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    spec: &RailTooltipSpec,
    scale: f32,
    pal: &SemanticPalette,
) {
    let [tx, ty, tw, _] = spec.rect;
    draw_l3_panel(pm, spec.rect, 6.0, None, scale, pal.name == "dark");
    let w = (tw - 14.0).max(20.0);
    push_text_centered(
        texts,
        fit_dp(spec.label, w, 11.0),
        tx + 7.0,
        ty + 5.0,
        w,
        14.0,
        TextRole::BodyBold,
        11.0,
        pal.text,
    );
}

#[cfg(test)]
#[path = "overlay_tests.rs"]
mod tests;
