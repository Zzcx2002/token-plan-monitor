#![forbid(unsafe_code)]

//! Pure geometry and text-budget helpers extracted from `card_render_metered.rs`.

use crate::main_window::controls::estimate_text_width_dp;
use crate::render::layout_kit::TypeTier;

pub(crate) fn metered_summary_subtext(tokens_str: &str, tok_s: f64, avail_w: f32) -> String {
    if avail_w < 36.0 {
        return String::new();
    }
    let meta_dp = TypeTier::Meta.font_dp();
    let full = format!("{tokens_str} Token · {tok_s:.1} tok/s");
    if estimate_text_width_dp(&full, meta_dp) <= avail_w {
        return full;
    }
    full.split_once(" · ")
        .filter(|(m, _)| estimate_text_width_dp(m, meta_dp) <= avail_w)
        .map_or_else(String::new, |(m, _)| m.to_string())
}

#[cfg(test)]
pub(crate) fn stacked_plan_row_geom(
    card_w: f32,
    pad_dp: f32,
    sum_w: f32,
) -> (f32, f32, Option<(f32, f32)>, f32) {
    stacked_plan_row_geom_adaptive(card_w, pad_dp, sum_w, None)
}

/// Available name-column width budget before clamping to `desired_name_w`.
pub(crate) fn stacked_plan_name_budget(card_w: f32, pad_dp: f32, sum_w: f32) -> f32 {
    let name_x = pad_dp + 28.0;
    let right_edge = pad_dp + card_w - 8.0;
    let sum_x = (right_edge - sum_w).max(name_x + 44.0);
    let avail_left = (sum_x - name_x).max(40.0);
    let max_name_with_bar = avail_left - (36.0 + 6.0 + 8.0);
    if max_name_with_bar >= 48.0 {
        max_name_with_bar.min((card_w * 0.42).max(96.0)).max(48.0)
    } else {
        (sum_x - 6.0 - name_x).max(40.0)
    }
}

pub(crate) fn stacked_plan_row_geom_adaptive(
    card_w: f32,
    pad_dp: f32,
    sum_w: f32,
    desired_name_w: Option<f32>,
) -> (f32, f32, Option<(f32, f32)>, f32) {
    let name_x = pad_dp + 28.0;
    let right_edge = pad_dp + card_w - 8.0;
    let sum_x = (right_edge - sum_w).max(name_x + 44.0);
    let avail_left = (sum_x - name_x).max(40.0);
    let max_name_with_bar = avail_left - (36.0 + 6.0 + 8.0);
    if max_name_with_bar >= 48.0 {
        let nw = match desired_name_w {
            Some(dw) => dw.clamp(48.0, max_name_with_bar.min((card_w * 0.42).max(96.0))),
            None => (avail_left - 58.0)
                .min((card_w * 0.36).clamp(88.0, 136.0))
                .max(48.0),
        };
        let bar_x = name_x + nw + 6.0;
        let bar_w = sum_x - 8.0 - bar_x;
        (name_x, nw, Some((bar_x, bar_w)), sum_x)
    } else {
        (name_x, (sum_x - 6.0 - name_x).max(40.0), None, sum_x)
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn compute_resize_step(
    min_px: [i32; 2],
    work: (i32, i32, i32, i32),
    cur_px: [i32; 2],
    cur_h_dp: f64,
    dh: f64,
    w_dp: f64,
    scale: f64,
    flags: [bool; 2],
) -> ([i32; 2], Option<[i32; 2]>) {
    let ([min_w, min_h], [cw0, ch0], [pres, force_h]) = (min_px, cur_px, flags);
    let (ww, wh) = ((work.2 - work.0).max(1), (work.3 - work.1).max(1));
    let th = ((dh * scale).round() as i32).clamp(min_h, wh);
    let tw = ((w_dp * scale).ceil() as i32).min(ww);
    let need_h = if force_h {
        ch0 <= 0 || th != ch0
    } else {
        (dh - cur_h_dp).abs() > 0.75
    };
    let need = if !pres || need_h || (cw0 > 0 && cw0 < min_w) {
        let cw = if pres && cw0 > 0 { cw0 } else { tw }.max(min_w).min(ww);
        (!pres || cw != cw0 || th != ch0).then_some([cw, th])
    } else {
        None
    };
    ([tw, th], need)
}
