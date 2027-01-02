#![forbid(unsafe_code)]

//! Rich top summary card renderer extracted from `menu_render.rs`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{display_remaining, headroom_level, SemanticPalette};

use super::menu::SUMMARY_H_DP;
use super::{hex_rgb, hex_rgba, trailing_text_x, SharedRenderer, TextRow};
use crate::render::app_icon::{draw_app_icon, AppIconStatus};
use crate::render::canvas::{draw_progress_bar, fill_rounded_rect};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;

/// Build the tray menu summary subtitle line (shared by width estimation & rendering).
pub(super) fn menu_summary_subtitle(state: &ViewState) -> String {
    let met_txt = if state.metered.enabled {
        crate::render::layout_kit::concat3(
            "按量 ",
            &super::format_cost(
                &state.metered.currency_symbol,
                state.metered.today_cost,
                state.metered.is_estimated,
            ),
            " · ",
        )
    } else {
        String::new()
    };
    let mut sum_sub = crate::render::layout_kit::concat2(&met_txt, "Agent ");
    crate::render::layout_kit::push_u64_dec(
        &mut sum_sub,
        (state.agents.len() + state.agent_overflow) as u64,
    );
    sum_sub.push_str(" · ");
    sum_sub.push_str(&state.updated_label);
    sum_sub
}

/// Draw the tray menu's top summary card and return the vertical advance in physical pixels.
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_menu_summary_card(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    state: &ViewState,
    renderer: &SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    pad: f32,
    cy: f32,
    card_w: f32,
    s: f32,
) -> f32 {
    let mut push_text = |text: String, x: f32, y: f32, mw: f32, rgb: (u8, u8, u8), bold: bool| {
        let role = if bold {
            TextRole::BodyBold
        } else {
            TextRole::Body
        };
        text_items.push((text, x / s, y / s, mw / s, role, 11.5, rgb));
    };

    // Rich top summary card: brand icon + status pill + spaced quota bar (`>= 4dp` gap) + subtitle.
    let sum_h = (SUMMARY_H_DP as f32) * s;
    fill_rounded_rect(
        view,
        pad,
        cy,
        card_w,
        sum_h,
        8.0 * s,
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
        draw_resolved_icon_dp(
            view,
            renderer.icons,
            IconRef::resolve(&acc.brand_id),
            (pad + 8.0 * s) / s,
            (cy + 6.5 * s) / s,
            16.0,
            s,
            is_dark,
        );
        push_text(
            crate::main_window::controls::fit_dp(
                &acc.name,
                ((card_w - pill_w - 44.0 * s) / s).max(40.0),
                11.5,
            ),
            pad + 28.0 * s,
            cy + 6.0 * s,
            (card_w - pill_w - 44.0 * s).max(40.0 * s),
            hex_rgb(pal.text),
            true,
        );
        if let Some(wq) = acc.windows.first() {
            let rem = display_remaining(wq.used_percent);
            let lvl = headroom_level(wq.used_percent, &wq.tone, &wq.risk, wq.threshold_percent);
            draw_progress_bar(
                view,
                pad + 10.0 * s,
                cy + 32.0 * s,
                card_w - 58.0 * s,
                4.5 * s,
                rem,
                wq.threshold_percent,
                lvl,
                pal,
            );
            let pct_txt = crate::render::layout_kit::format_pct_rounded(rem);
            let (px_dp, pmw_dp) = trailing_text_x(
                renderer.dwrite.as_ref(),
                &pct_txt,
                TextRole::Numeric,
                11.0,
                42.0,
                18.0,
                s,
                (pad + card_w - 8.0 * s) / s,
            );
            text_items.push((
                pct_txt,
                px_dp,
                (cy + 27.5 * s) / s,
                pmw_dp,
                TextRole::Numeric,
                11.0,
                hex_rgb(pal.text_secondary),
            ));
        }
    } else {
        draw_app_icon(
            view,
            pad + 8.0 * s,
            cy + 6.5 * s,
            16.0 * s,
            AppIconStatus::Ok,
        );
        push_text(
            "Token Plan Monitor".to_string(),
            pad + 28.0 * s,
            cy + 6.0 * s,
            (card_w - pill_w - 44.0 * s).max(40.0 * s),
            hex_rgb(pal.text),
            true,
        );
    }
    let pill_x = pad + card_w - pill_w - 8.0 * s;
    fill_rounded_rect(
        view,
        pill_x,
        cy + 6.0 * s,
        pill_w,
        17.0 * s,
        8.5 * s,
        hex_rgba(pill_bg, 255),
    );
    let idx = text_items.len();
    if idx < 64 {
        *centered_mask |= 1u64 << idx;
    }
    let pill_w_dp = (pill_w / s - 4.0).max(16.0);
    text_items.push((
        crate::main_window::controls::fit_dp(pill_label, pill_w_dp, 10.0),
        pill_x / s,
        (cy + 7.5 * s) / s,
        pill_w / s,
        TextRole::BodyBold,
        10.0,
        hex_rgb(pill_fg),
    ));
    let sum_sub = menu_summary_subtitle(state);
    let sub_w_dp = ((card_w - 20.0 * s) / s).max(20.0);
    text_items.push((
        crate::main_window::controls::fit_dp(&sum_sub, sub_w_dp, 10.0),
        (pad + 10.0 * s) / s,
        (cy + 45.0 * s) / s,
        sub_w_dp,
        TextRole::Body,
        10.0,
        hex_rgb(pal.muted),
    ));
    sum_h + 6.0 * s
}
