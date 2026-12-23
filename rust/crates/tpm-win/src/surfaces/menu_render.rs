#![forbid(unsafe_code)]

//! Rendering helpers for `FluentMenuSurface` (split to keep every file `<= 600 LOC`).

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::{display_remaining, headroom_level, resolve_palette};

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
    let (cw, ch) = (dpi_w.max(1) as u32, dpi_h.max(1) as u32);
    let s = scale as f32;
    let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, scale);
    let pf = pad as f32;
    let pdp = pf / s;
    let w = cw + (pad as u32) * 2;
    let h = ch + (pad as u32) * 2;
    backing.with_scratch(renderer, w, h, |dib, pm| {
        clear_active_rect(pm, w, h);

        let mut view: PixmapMut<'_> = pm.as_mut();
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
        fill_rounded_rect(
            &mut view,
            pf,
            pf,
            cw as f32,
            ch as f32,
            radius,
            hex_rgba(pal.card, 255),
        );
        stroke_rounded_rect(
            &mut view,
            pf + 0.5,
            pf + 0.5,
            cw as f32 - 1.0,
            ch as f32 - 1.0,
            radius,
            1.0,
            hex_rgba(pal.border, 255),
        );

        let mpad = (MENU_PAD_DP as f32) * s;
        let mut cy = pf + mpad;
        let icon_base = hex_rgba(pal.text_secondary, 255);
        let icon_hover = hex_rgba(pal.text, 255);
        let hover_bg = hex_rgba(pal.hover, 255);
        let danger_bg = hex_rgba(pal.danger_bg, 255);
        let danger_fg = hex_rgba(pal.danger_text, 255);
        let seam_col = hex_rgba(pal.seam, 255);
        let accent_col = hex_rgba(pal.accent, 255);
        let track_off = hex_rgba(pal.seg_track, 255);
        let radio_ring_col = hex_rgba(pal.field_outline, 255);

        let mut text_items: Vec<TextRow> = Vec::new();
        let mut push_text =
            |text: String, x: f32, y: f32, mw: f32, rgb: (u8, u8, u8), bold: bool| {
                let role = if bold {
                    TextRole::BodyBold
                } else {
                    TextRole::Body
                };
                text_items.push((text, x / s, y / s, mw / s, role, 11.5, rgb));
            };

        // Rich top summary card: brand icon + status pill + quota bar + metered & Agent lines.
        let sum_h = (SUMMARY_H_DP as f32) * s;
        let card_w = cw as f32 - mpad * 2.0;
        let pad = pf + mpad;
        let content_right = pf + cw as f32;
        let _ = pdp;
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
        let active_tone = state.active_plan().map(|a| a.tone.as_str()).unwrap_or(tone);
        let is_global_diff = active_tone != tone && (tone == "error" || tone == "warning");
        let (pill_label, pill_bg, pill_fg) = match tone {
            "error" if is_global_diff => ("全局危急", pal.status_error_tint, pal.status_error_text),
            "error" => ("危急", pal.status_error_tint, pal.status_error_text),
            "warning" if is_global_diff => {
                ("全局偏低", pal.status_warning_tint, pal.status_warning_text)
            }
            "warning" => ("偏低", pal.status_warning_tint, pal.status_warning_text),
            "ok" => ("正常", pal.status_ok_tint, pal.status_ok_text),
            _ => ("未配置", pal.well_inset, pal.muted),
        };
        let pill_w = if is_global_diff { 60.0 * s } else { 44.0 * s };
        if let Some(acc) = state.active_plan() {
            renderer.icons.draw_into(
                &mut view,
                &acc.brand_id,
                is_dark,
                pad + 8.0 * s,
                cy + 8.0 * s,
                16.0 * s,
            );
            push_text(
                crate::main_window::controls::fit_dp(
                    &acc.name,
                    ((card_w - pill_w - 42.0 * s) / s).max(40.0),
                    11.5,
                ),
                pad + 28.0 * s,
                cy + 6.0 * s,
                (card_w - pill_w - 42.0 * s).max(40.0 * s),
                hex_rgb(pal.text),
                true,
            );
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
                push_text(
                    format!("{rem:.0}%"),
                    pad + card_w - 48.0 * s,
                    cy + 22.0 * s,
                    40.0 * s,
                    hex_rgb(pal.text_secondary),
                    false,
                );
            }
        } else {
            push_text(
                "Token Plan Monitor".to_string(),
                pad + 10.0 * s,
                cy + 6.0 * s,
                card_w - 68.0 * s,
                hex_rgb(pal.text),
                true,
            );
        }
        fill_rounded_rect(
            &mut view,
            pad + card_w - pill_w - 8.0 * s,
            cy + 6.0 * s,
            pill_w,
            17.0 * s,
            8.5 * s,
            hex_rgba(pill_bg, 255),
        );
        push_text(
            pill_label.to_string(),
            pad + card_w - pill_w - 2.0 * s,
            cy + 6.5 * s,
            pill_w - 10.0 * s,
            hex_rgb(pill_fg),
            true,
        );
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
        push_text(
            sum_sub,
            pad + 10.0 * s,
            cy + 40.0 * s,
            card_w - 20.0 * s,
            hex_rgb(pal.muted),
            false,
        );
        cy += sum_h + 6.0 * s;

        for (i, entry) in items.iter().enumerate() {
            match entry {
                MenuEntry::Separator => {
                    let sh = (SEP_H_DP as f32) * s;
                    fill_rounded_rect(
                        &mut view,
                        pad + 6.0 * s,
                        cy + sh * 0.5,
                        cw as f32 - (mpad + 6.0 * s) * 2.0,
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
                                content_right - mpad - 8.0 * s,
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
                        hex_rgb(pal.muted)
                    } else {
                        hex_rgb(pal.text)
                    };
                    push_text(
                        label.clone(),
                        pad + 32.0 * s,
                        cy + 7.0 * s,
                        card_w - 64.0 * s,
                        text_rgb,
                        false,
                    );
                    cy += rh;
                }
            }
        }

        flush_text_rows_alpha(
            dib,
            pm,
            w,
            h,
            renderer.dwrite.as_ref(),
            &text_items,
            22.0,
            s,
        );
    })?;
    backing.present_layered(win, window_pos_from_content(pos, pf as i32), 255)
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

    #[test]
    fn menu_keyboard_nav_and_outer_ring_close() -> Result<(), String> {
        use crate::surfaces::menu::{FluentMenuSurface, MenuAction, VK_END, VK_HOME, VK_SPACE};
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = SharedRenderer::new();
        let mut state = (*crate::state::fixture_view_state(true, false)).clone();
        state.is_refreshing = true;
        let mut menu = FluentMenuSurface::new(true)?;
        assert!(!menu.backing_allocated());
        menu.show_at(
            (400, 600),
            (0, 0, 1920, 1040),
            &state,
            true,
            true,
            &renderer,
            false,
            MenuAlign::RightAbove,
        )?;
        assert!(menu.is_visible());
        assert!(menu.backing_allocated());
        assert_eq!(menu.outer_ring_max_alpha(), Some(0));
        assert!(menu.shadow_pad_px() >= 10);
        assert!(menu.content_size_px().0 > 200);
        assert!((252.0..=296.0).contains(&menu.width_dp()));
        assert_eq!(menu.selected_action(), Some(MenuAction::SelectPlan(0)));
        menu.on_key(VK_END, &state, &renderer);
        assert_eq!(menu.selected_action(), Some(MenuAction::Exit));
        menu.on_key(VK_HOME, &state, &renderer);
        let act = menu.on_key(VK_SPACE, &state, &renderer);
        assert_eq!(act, Some(MenuAction::SelectPlan(0)));
        assert!(!menu.is_visible());
        assert!(!menu.backing_allocated());
        // G5: clicking outer shadow ring closes FluentMenu.
        menu.show_at(
            (400, 600),
            (0, 0, 1920, 1040),
            &state,
            true,
            true,
            &renderer,
            false,
            MenuAlign::RightAbove,
        )?;
        assert!(menu.on_click(1, 1).is_none());
        assert!(!menu.is_visible());
        Ok(())
    }
}
