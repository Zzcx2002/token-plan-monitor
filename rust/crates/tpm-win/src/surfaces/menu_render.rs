#![forbid(unsafe_code)]

//! Rendering helpers for `FluentMenuSurface` (split to keep every file `<= 600 LOC`).

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::{display_remaining, headroom_level, resolve_palette};

use super::menu::{
    MenuEntry, MenuIndicator, HOVER_RADIUS_DP, MENU_PAD_DP, OUTER_RADIUS_DP, ROW_H_DP, SEP_H_DP,
    SUMMARY_H_DP,
};
use super::{clear_active_rect, hex_rgb, hex_rgba, SharedRenderer, SurfaceBacking};
use crate::render::canvas::{
    draw_progress_bar, fill_circle, fill_rounded_rect, stroke_rounded_rect,
};
use crate::render::icons::draw_theme_icon;
use crate::render::menu_icons::draw_menu_icon;
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::Win32Window;

/// Estimate menu width clamped to `252..=296dp` from entries and summary.
pub(super) fn compute_menu_width_dp(items: &[MenuEntry], state: &ViewState) -> f64 {
    let mut max_chars = 16usize;
    for e in items {
        if let MenuEntry::Item { label, .. } = e {
            max_chars = max_chars.max(label.chars().count());
        }
    }
    if let Some(acc) = state.active_plan() {
        max_chars = max_chars.max(acc.name.chars().count() + 8);
    }
    let est = 92.0 + max_chars as f64 * 9.5;
    est.clamp(252.0, 296.0)
}

fn draw_toggle_switch(
    view: &mut PixmapMut<'_>,
    rx: f32,
    cy: f32,
    s: f32,
    on: bool,
    accent: Color,
    track_off: Color,
) {
    let tw = 26.0 * s;
    let th = 14.0 * s;
    let x = rx - tw;
    let y = cy - th * 0.5;
    fill_rounded_rect(
        view,
        x,
        y,
        tw,
        th,
        th * 0.5,
        if on { accent } else { track_off },
    );
    let kx = if on { rx - 7.0 * s } else { x + 7.0 * s };
    fill_circle(view, kx, cy, 5.0 * s, Color::from_rgba8(255, 255, 255, 255));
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

#[allow(clippy::too_many_arguments)]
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
    let is_dark = state.effective_is_dark();
    let pal = resolve_palette(is_dark);
    let (w, h) = (dpi_w.max(1) as u32, dpi_h.max(1) as u32);
    let s = scale as f32;
    let (dib, pm) = backing.ensure(w, h)?;
    clear_active_rect(pm, w, h);

    let mut view: PixmapMut<'_> = pm.as_mut();
    let radius = (OUTER_RADIUS_DP as f32) * s;
    fill_rounded_rect(
        &mut view,
        0.0,
        0.0,
        w as f32,
        h as f32,
        radius,
        hex_rgba(pal.card, 255),
    );
    stroke_rounded_rect(
        &mut view,
        0.5,
        0.5,
        w as f32 - 1.0,
        h as f32 - 1.0,
        radius,
        1.0,
        hex_rgba(pal.border, 255),
    );

    let pad = (MENU_PAD_DP as f32) * s;
    let mut cy = pad;
    let icon_base = hex_rgba(pal.text_secondary, 255);
    let icon_hover = hex_rgba(pal.text, 255);
    let hover_bg = hex_rgba(pal.hover, 255);
    let danger_bg = hex_rgba(pal.danger_bg, 255);
    let danger_fg = hex_rgba(pal.danger_text, 255);
    let seam_col = hex_rgba(pal.seam, 255);
    let accent_col = hex_rgba(pal.accent, 255);
    let track_off = hex_rgba(pal.seg_track, 255);
    let border_col = hex_rgba(pal.border, 255);

    type MenuTextRow = (String, f32, f32, f32, (u8, u8, u8), bool);
    let mut text_items: Vec<MenuTextRow> = Vec::new();

    // Rich top summary card: brand icon + status pill + quota bar + metered & Agent lines.
    let sum_h = (SUMMARY_H_DP as f32) * s;
    let card_w = w as f32 - pad * 2.0;
    fill_rounded_rect(
        &mut view,
        pad,
        cy,
        card_w,
        sum_h,
        6.0 * s,
        hex_rgba(pal.hud_slot, 255),
    );
    let tone = state.worst_quota_tone();
    let (pill_label, pill_hex) = match tone {
        "error" => ("危急", pal.error),
        "warning" => ("偏低", pal.warning),
        "ok" => ("正常", pal.success),
        _ => ("未配置", pal.muted),
    };
    if let Some(acc) = state.active_plan() {
        renderer.icons.draw_into(
            &mut view,
            &acc.brand_id,
            is_dark,
            pad + 8.0 * s,
            cy + 8.0 * s,
            16.0 * s,
        );
        text_items.push((
            acc.name.clone(),
            pad + 28.0 * s,
            cy + 6.0 * s,
            card_w - 84.0 * s,
            hex_rgb(pal.text),
            true,
        ));
        if let Some(wq) = acc.windows.first() {
            let rem = display_remaining(wq.used_percent);
            let lvl = headroom_level(wq.used_percent, &wq.tone, &wq.risk, wq.threshold_percent);
            draw_progress_bar(
                &mut view,
                pad + 10.0 * s,
                cy + 28.0 * s,
                card_w - 64.0 * s,
                4.5 * s,
                rem,
                wq.threshold_percent,
                lvl,
                pal,
            );
            text_items.push((
                format!("{rem:.0}%"),
                pad + card_w - 48.0 * s,
                cy + 22.0 * s,
                40.0 * s,
                hex_rgb(pal.text_secondary),
                false,
            ));
        }
    } else {
        text_items.push((
            "Token Plan Monitor".to_string(),
            pad + 10.0 * s,
            cy + 6.0 * s,
            card_w - 68.0 * s,
            hex_rgb(pal.text),
            true,
        ));
    }
    fill_rounded_rect(
        &mut view,
        pad + card_w - 50.0 * s,
        cy + 7.0 * s,
        42.0 * s,
        15.0 * s,
        7.5 * s,
        hex_rgba(pill_hex, 48),
    );
    text_items.push((
        pill_label.to_string(),
        pad + card_w - 42.0 * s,
        cy + 7.0 * s,
        36.0 * s,
        hex_rgb(pill_hex),
        true,
    ));
    let met_txt = if state.metered.enabled {
        format!(
            "按量 {} · ",
            super::format_cost(
                &state.metered.currency_symbol,
                state.metered.today_cost,
                state.metered.is_estimated
            )
        )
    } else {
        String::new()
    };
    let sum_sub = format!(
        "{met_txt}Agent {} · {}",
        state.agents.len() + state.agent_overflow,
        state.updated_label
    );
    text_items.push((
        sum_sub,
        pad + 10.0 * s,
        cy + 40.0 * s,
        card_w - 20.0 * s,
        hex_rgb(pal.muted),
        false,
    ));
    cy += sum_h + 6.0 * s;

    for (i, entry) in items.iter().enumerate() {
        match entry {
            MenuEntry::Separator => {
                let sh = (SEP_H_DP as f32) * s;
                fill_rounded_rect(
                    &mut view,
                    pad + 6.0 * s,
                    cy + sh * 0.5,
                    w as f32 - (pad + 6.0 * s) * 2.0,
                    1.0,
                    0.0,
                    seam_col,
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
                let hovered = selected_idx == Some(i) && *enabled;
                if hovered {
                    fill_rounded_rect(
                        &mut view,
                        pad,
                        cy,
                        card_w,
                        rh,
                        (HOVER_RADIUS_DP as f32) * s,
                        if *danger { danger_bg } else { hover_bg },
                    );
                }
                let ix = pad + 16.0 * s;
                let iy = cy + rh * 0.5;
                let ic = if *danger {
                    danger_fg
                } else if !*enabled {
                    hex_rgba(pal.muted, 150)
                } else if hovered {
                    icon_hover
                } else {
                    icon_base
                };
                if let Some(bid) = brand_id.as_deref() {
                    renderer.icons.draw_into(
                        &mut view,
                        bid,
                        is_dark,
                        ix - 7.0 * s,
                        iy - 7.0 * s,
                        14.0 * s,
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
                            w as f32 - pad - 8.0 * s,
                            iy,
                            s,
                            *on,
                            accent_col,
                            track_off,
                        );
                    }
                    MenuIndicator::Radio(sel) => {
                        draw_radio_indicator(
                            &mut view,
                            w as f32 - pad - 14.0 * s,
                            iy,
                            s,
                            *sel,
                            accent_col,
                            border_col,
                        );
                    }
                }
                let text_rgb = if *danger {
                    hex_rgb(pal.danger_text)
                } else if !*enabled {
                    hex_rgb(pal.muted)
                } else {
                    hex_rgb(pal.text)
                };
                text_items.push((
                    label.clone(),
                    pad + 32.0 * s,
                    cy + 7.0 * s,
                    card_w - 64.0 * s,
                    text_rgb,
                    false,
                ));
                cy += rh;
            }
        }
    }

    let (pw, ph) = (pm.width(), pm.height());
    if let Some(dw) = renderer.dwrite.as_ref() {
        let ppd = scale as f32;
        for (text, x, y, mw, rgb, bold) in &text_items {
            let _ = dw.draw_text_grayscale_dpi(
                pm.data_mut(),
                pw,
                ph,
                text,
                *x / ppd,
                *y / ppd,
                *mw / ppd,
                22.0,
                if *bold {
                    TextRole::BodyBold
                } else {
                    TextRole::Body
                },
                11.5,
                ppd,
                (rgb.0, rgb.1, rgb.2, 255),
            );
        }
        dib.copy_from_rgba_premul_strided(pm.data(), pw, w, h);
    } else {
        dib.copy_from_rgba_premul_strided(pm.data(), pw, w, h);
        for (text, x, y, _, rgb, bold) in &text_items {
            let _ = dib.draw_gdi_fallback_text_alpha(
                text,
                *x as i32,
                *y as i32,
                (11.5 * s).round() as i32,
                (rgb.0, rgb.1, rgb.2, 255),
                *bold,
            );
        }
    }
    backing.present_layered(win, pos, 255)
}

pub(crate) fn compute_menu_pos(
    anchor: (i32, i32),
    size: (i32, i32),
    work_area: (i32, i32, i32, i32),
    align: super::menu::MenuAlign,
) -> (i32, i32) {
    let (w, h) = size;
    let (raw_x, raw_y) = match align {
        super::menu::MenuAlign::RightAbove => {
            let above_y = anchor.1 - h - 6;
            let y = if above_y < work_area.1 + 6 {
                anchor.1 + 6
            } else {
                above_y
            };
            (anchor.0 - w, y)
        }
        super::menu::MenuAlign::LeftBelow => {
            let below_y = anchor.1 + 6;
            let y = if below_y + h > work_area.3 - 6 {
                anchor.1 - h - 6
            } else {
                below_y
            };
            (anchor.0, y)
        }
    };
    super::clamp_to_work_area(raw_x, raw_y, w, h, work_area, 6)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::surfaces::menu::MenuAlign;

    #[test]
    fn mixed_dpi_menu_geometry_reclamps_within_work_area() {
        let work = (1920, 0, 3840, 1080);
        let anchor = (3830, 1060);
        let p1 = compute_menu_pos(anchor, (260, 380), work, MenuAlign::RightAbove);
        let p2 = compute_menu_pos(anchor, (520, 760), work, MenuAlign::RightAbove);
        assert_eq!(p1, (3570, 674));
        assert!(p2.0 + 520 <= work.2 - 6 && p2.1 + 760 <= work.3 - 6 && p2.1 >= work.1 + 6);
    }
}
