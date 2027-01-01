#![forbid(unsafe_code)]

//! Rendering helpers for `FluentMenuSurface` (split to keep every file `<= 600 LOC`).

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::SemanticPalette;

use super::layered_shadow::{
    draw_layered_shadow, pad_px as shadow_pad_px, popup_shadow_spec, window_pos_from_content,
    POPUP_SHADOW_PAD_DP,
};
use super::menu::{
    MenuEntry, MenuIndicator, HOVER_RADIUS_DP, MENU_PAD_DP, OUTER_RADIUS_DP, ROW_H_DP, SEP_H_DP,
    SUMMARY_H_DP,
};
use super::{
    clear_active_rect, flush_text_rows_alpha, hex_rgb, hex_rgba, SharedRenderer, SurfaceBacking,
    TextRow,
};
use crate::render::canvas::{fill_circle, fill_rounded_rect, stroke_rounded_rect};
use crate::render::gradients::fill_v_grad_rrect;
use crate::render::icons::draw_theme_icon;
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::render::menu_icons::draw_menu_icon;
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::Win32Window;

/// Estimate menu width content-fitted and clamped to `200..=280dp`.
pub(super) fn compute_menu_width_dp(items: &[MenuEntry], state: &ViewState) -> f64 {
    use crate::main_window::controls::estimate_text_width_dp;
    let mut max_w = 200.0_f32;
    for e in items {
        if let MenuEntry::Item {
            label, indicator, ..
        } = e
        {
            let tail = match indicator {
                MenuIndicator::Toggle(_) => 42.0,
                MenuIndicator::Radio(_) => 28.0,
                MenuIndicator::None => 14.0,
            };
            max_w = max_w
                .max(MENU_PAD_DP as f32 * 2.0 + 32.0 + estimate_text_width_dp(label, 11.5) + tail);
        }
    }
    if let Some(acc) = state.active_plan() {
        let tone = state.worst_quota_tone();
        let is_global_diff = acc.tone != tone && (tone == "error" || tone == "warning");
        let pill_w = if is_global_diff { 60.0 } else { 44.0 };
        max_w = max_w.max(
            MENU_PAD_DP as f32 * 2.0
                + 28.0
                + estimate_text_width_dp(&acc.name, 11.5)
                + 16.0
                + pill_w,
        );
    }
    let sub = super::menu_summary::menu_summary_subtitle(state);
    max_w = max_w.max(MENU_PAD_DP as f32 * 2.0 + 20.0 + estimate_text_width_dp(&sub, 10.0));
    f64::from(max_w).ceil().clamp(200.0, 280.0)
}

#[inline(never)]
fn draw_toggle_switch(
    view: &mut PixmapMut<'_>,
    rx: f32,
    cy: f32,
    s: f32,
    on: bool,
    pal: &SemanticPalette,
    is_dark: bool,
) {
    let tw = 26.0 * s;
    let th = 14.0 * s;
    let x = rx - tw;
    let y = cy - th * 0.5;
    let track = if on {
        hex_rgba(pal.accent, 255)
    } else {
        crate::render::surface_tokens::rgba_color(
            crate::render::surface_tokens::SoftMainTokens::resolve(is_dark).toggle_off_track,
        )
    };
    crate::render::layout_kit::draw_switch_pill(
        view,
        x,
        y,
        tw,
        th,
        2.0 * s,
        on,
        track,
        Color::from_rgba8(255, 255, 255, 255),
    );
}

fn draw_radio_indicator(
    view: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    s: f32,
    selected: bool,
    accent: Color,
    border: Color,
) {
    stroke_rounded_rect(
        view,
        cx - 5.5 * s,
        cy - 5.5 * s,
        11.0 * s,
        11.0 * s,
        5.5 * s,
        1.2 * s,
        if selected { accent } else { border },
    );
    if selected {
        fill_circle(view, cx, cy, 3.0 * s, accent);
    }
}

#[allow(clippy::too_many_arguments, dead_code)]
pub(super) fn render_menu_frame(
    win: &Win32Window,
    backing: &mut SurfaceBacking,
    pos: (i32, i32),
    scale: f64,
    dpi_w: i32,
    dpi_h: i32,
    items: &[MenuEntry],
    selected_idx: Option<usize>,
    state: &ViewState,
    renderer: &SharedRenderer,
) -> Result<(), String> {
    render_menu_frame_opacity(
        win,
        backing,
        pos,
        scale,
        dpi_w,
        dpi_h,
        items,
        selected_idx,
        None,
        false,
        255,
        state,
        renderer,
    )
}

#[allow(clippy::too_many_arguments)]
pub(super) fn render_menu_frame_opacity(
    win: &Win32Window,
    backing: &mut SurfaceBacking,
    pos: (i32, i32),
    scale: f64,
    dpi_w: i32,
    dpi_h: i32,
    items: &[MenuEntry],
    selected_idx: Option<usize>,
    pressed_idx: Option<usize>,
    pressed_summary: bool,
    opacity: u8,
    state: &ViewState,
    renderer: &SharedRenderer,
) -> Result<(), String> {
    let is_dark = state.effective_is_dark();
    let pid = crate::render::palette_presets::palette_id_for_state(state);
    let _palette_guard = crate::render::palette_presets::PaletteFrameGuard::enter(pid);
    let pal = crate::render::palette_presets::resolve_palette_preset(is_dark, pid);
    let (cw, ch) = (dpi_w.max(1) as u32, dpi_h.max(1) as u32);
    let s = scale as f32;
    let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, scale);
    let pf = pad as f32;
    let w = cw + (pad as u32) * 2;
    let h = ch + (pad as u32) * 2;
    backing.with_single_buffer(
        w,
        h,
        |mut view| {
            clear_active_rect(&mut view, w, h);
            let radius = (OUTER_RADIUS_DP as f32) * s;
            draw_layered_shadow(
                &mut view,
                cw,
                ch,
                pad,
                radius,
                s,
                popup_shadow_spec(is_dark),
            );
            fill_v_grad_rrect(
                &mut view,
                [pf, pf, cw as f32, ch as f32, radius],
                hex_rgba(pal.card_top, 255),
                hex_rgba(pal.card_bottom, 255),
            );
            stroke_rounded_rect(
                &mut view,
                pf,
                pf,
                cw as f32,
                ch as f32,
                radius,
                1.0,
                super::surface_chrome::soft_surface_border(is_dark),
            );

            let mpad = (MENU_PAD_DP as f32) * s;
            let mut cy = pf + mpad;
            let icon_base = hex_rgba(pal.text_secondary, 255);
            let icon_hover = hex_rgba(pal.text, 255);
            let hover_bg = hex_rgba(pal.hover, 255);
            let danger_bg = hex_rgba(pal.danger_bg, 255);
            let danger_fg = hex_rgba(pal.danger_text, 255);
            let accent_col = hex_rgba(pal.accent, 255);
            let radio_ring_col = hex_rgba(pal.field_outline, 255);

            let active_bg = hex_rgba(pal.pressed, 255);
            let mut text_items: Vec<TextRow> = Vec::new();
            let mut centered_mask: u64 = 0;
            let card_w = cw as f32 - mpad * 2.0;
            let pad = pf + mpad;
            let content_right = pf + cw as f32;
            if pressed_summary {
                fill_rounded_rect(
                    &mut view,
                    pad + 0.5,
                    cy + 0.5,
                    card_w - 1.0,
                    (SUMMARY_H_DP as f32) * s - 1.0,
                    (HOVER_RADIUS_DP as f32) * s,
                    active_bg,
                );
            }
            cy += super::menu_summary::draw_menu_summary_card(
                &mut view,
                &mut text_items,
                &mut centered_mask,
                state,
                renderer,
                pal,
                is_dark,
                pad,
                cy,
                card_w,
                s,
            );
            let mut push_text =
                |text: String, x: f32, y: f32, mw: f32, rgb: (u8, u8, u8), bold: bool| {
                    let role = if bold {
                        TextRole::BodyBold
                    } else {
                        TextRole::Body
                    };
                    text_items.push((text, x / s, y / s, mw / s, role, 11.5, rgb));
                };

            for (i, entry) in items.iter().enumerate() {
                match entry {
                    MenuEntry::Separator => {
                        let sh = (SEP_H_DP as f32) * s;
                        super::surface_chrome::draw_inset_hairline_px(
                            &mut view,
                            pad + 6.0 * s,
                            cy + sh * 0.5,
                            cw as f32 - (mpad + 6.0 * s) * 2.0,
                            is_dark,
                            true,
                        );
                        cy += sh;
                    }
                    MenuEntry::Item {
                        icon,
                        label,
                        indicator,
                        theme_icon,
                        brand_id,
                        enabled,
                        danger,
                        ..
                    } => {
                        let rh = (ROW_H_DP as f32) * s;
                        let is_pressed = pressed_idx == Some(i) && *enabled;
                        let hovered = selected_idx == Some(i) && *enabled;
                        if is_pressed || hovered {
                            let ins = if is_pressed { 0.5 } else { 0.0 };
                            fill_rounded_rect(
                                &mut view,
                                pad + ins,
                                cy + ins,
                                card_w - ins * 2.0,
                                rh - ins * 2.0,
                                (HOVER_RADIUS_DP as f32) * s,
                                if *danger {
                                    danger_bg
                                } else if is_pressed {
                                    active_bg
                                } else {
                                    hover_bg
                                },
                            );
                        }
                        let ix = pad + 16.0 * s;
                        let iy = cy + rh * 0.5;
                        let ic = if *danger {
                            danger_fg
                        } else if !*enabled {
                            hex_rgba(pal.sec_btn_disabled_fg, 255)
                        } else if hovered {
                            icon_hover
                        } else {
                            icon_base
                        };
                        if let Some(bid) = brand_id.as_deref() {
                            draw_resolved_icon_dp(
                                &mut view,
                                renderer.icons,
                                IconRef::resolve(bid),
                                (ix - 7.0 * s) / s,
                                (iy - 7.0 * s) / s,
                                14.0,
                                s,
                                is_dark,
                            );
                        } else if let Some(tk) = theme_icon {
                            draw_theme_icon(&mut view, ix, iy, 14.0 * s, *tk, ic);
                        } else {
                            draw_menu_icon(&mut view, ix, iy, 15.0 * s, *icon, ic);
                        }
                        match indicator {
                            MenuIndicator::None => {}
                            MenuIndicator::Toggle(on) => {
                                draw_toggle_switch(
                                    &mut view,
                                    content_right - mpad - 8.0 * s,
                                    iy,
                                    s,
                                    *on,
                                    pal,
                                    is_dark,
                                );
                            }
                            MenuIndicator::Radio(sel) => {
                                draw_radio_indicator(
                                    &mut view,
                                    content_right - mpad - 14.0 * s,
                                    iy,
                                    s,
                                    *sel,
                                    accent_col,
                                    radio_ring_col,
                                );
                            }
                        }
                        let text_rgb = if *danger {
                            hex_rgb(pal.danger_text)
                        } else if !*enabled {
                            hex_rgb(pal.sec_btn_disabled_fg)
                        } else {
                            hex_rgb(pal.text)
                        };
                        let text_mw = match indicator {
                            MenuIndicator::Toggle(_) => card_w - 72.0 * s,
                            MenuIndicator::Radio(_) => card_w - 58.0 * s,
                            MenuIndicator::None => card_w - 42.0 * s,
                        }
                        .max(40.0 * s);
                        push_text(
                            crate::main_window::controls::fit_dp(label, text_mw / s, 12.0),
                            pad + 32.0 * s,
                            cy + 7.0 * s,
                            text_mw,
                            text_rgb,
                            false,
                        );
                        cy += rh;
                    }
                }
            }

            (text_items, centered_mask)
        },
        |dib, (text_items, centered_mask)| {
            flush_text_rows_alpha(
                dib,
                renderer.dwrite.as_ref(),
                &text_items,
                22.0,
                centered_mask,
                s,
            );
        },
    )?;
    backing.present_layered(win, window_pos_from_content(pos, pf as i32), opacity)
}

/// True 4-edge mirror flip positioning against an anchor `RECT (left, top, right, bottom)`.
pub(crate) fn compute_menu_pos_rect(
    rect: (i32, i32, i32, i32),
    size: (i32, i32),
    work_area: (i32, i32, i32, i32),
    align: super::menu::MenuAlign,
) -> (i32, i32) {
    let (w, h) = size;
    let (raw_x, raw_y) = match align {
        super::menu::MenuAlign::RightAbove => {
            let above_y = rect.1 - h - 6;
            let y = if above_y < work_area.1 + 6 {
                rect.3 + 6
            } else {
                above_y
            };
            let right_x = rect.2 - w;
            let x = if right_x < work_area.0 + 6 {
                rect.0
            } else {
                right_x
            };
            (x, y)
        }
        super::menu::MenuAlign::LeftBelow => {
            let below_y = rect.3 + 6;
            let y = if below_y + h > work_area.3 - 6 {
                rect.1 - h - 6
            } else {
                below_y
            };
            let x = if rect.0 + w > work_area.2 - 6 {
                rect.2 - w
            } else {
                rect.0
            };
            (x, y)
        }
    };
    super::clamp_to_work_area(raw_x, raw_y, w, h, work_area, 6)
}

#[cfg_attr(not(test), allow(dead_code))]
pub(crate) fn compute_menu_pos(
    anchor: (i32, i32),
    size: (i32, i32),
    work_area: (i32, i32, i32, i32),
    align: super::menu::MenuAlign,
) -> (i32, i32) {
    compute_menu_pos_rect(
        (anchor.0, anchor.1, anchor.0, anchor.1),
        size,
        work_area,
        align,
    )
}

pub(super) fn menu_total_height_dp(items: &[MenuEntry]) -> f64 {
    let body: f64 = items
        .iter()
        .map(|e| match e {
            MenuEntry::Item { .. } => ROW_H_DP,
            MenuEntry::Separator => SEP_H_DP,
        })
        .sum();
    SUMMARY_H_DP + 6.0 + body + MENU_PAD_DP * 2.0
}

pub(super) fn menu_hit_test_row(items: &[MenuEntry], scale: f64, y_px: i32) -> Option<usize> {
    let mut cy = (MENU_PAD_DP + SUMMARY_H_DP + 6.0) * scale;
    for (i, entry) in items.iter().enumerate() {
        let h = match entry {
            MenuEntry::Item { .. } => ROW_H_DP * scale,
            MenuEntry::Separator => SEP_H_DP * scale,
        };
        if (y_px as f64) >= cy && (y_px as f64) < cy + h {
            return matches!(entry, MenuEntry::Item { enabled: true, .. }).then_some(i);
        }
        cy += h;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use tiny_skia::Pixmap;
    use tpm_core::presentation::DARK_PALETTE;

    #[test]
    fn dark_off_toggle_switch_is_borderless_solid() {
        let off_rgb = (0x6D, 0x72, 0x80);
        let has_rgb = |pm: &Pixmap, target: (u8, u8, u8)| {
            pm.pixels()
                .iter()
                .any(|p| p.alpha() == 255 && (p.red(), p.green(), p.blue()) == target)
        };
        let outline_rgb = hex_rgb(DARK_PALETTE.field_outline);
        let Some(mut pm_off) = Pixmap::new(40, 24) else {
            panic!("Pixmap::new failed");
        };
        draw_toggle_switch(
            &mut pm_off.as_mut(),
            34.0,
            12.5,
            1.0,
            false,
            &DARK_PALETTE,
            true,
        );
        assert!(
            has_rgb(&pm_off, off_rgb),
            "dark OFF switch must paint solid #6D7280 track"
        );
        assert!(
            !has_rgb(&pm_off, outline_rgb),
            "dark OFF switch must be borderless (no field_outline)"
        );

        let Some(mut pm_on) = Pixmap::new(40, 24) else {
            panic!("Pixmap::new failed");
        };
        draw_toggle_switch(
            &mut pm_on.as_mut(),
            34.0,
            12.5,
            1.0,
            true,
            &DARK_PALETTE,
            true,
        );
        assert!(
            !has_rgb(&pm_on, off_rgb),
            "dark ON switch must not paint OFF track color"
        );
    }
}
