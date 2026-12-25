#![forbid(unsafe_code)]

//! Metered overview card renderer extracted from `tab_overview.rs` to keep every file `<= 600 LOC`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_inset_group_card, draw_seam, estimate_text_width_dp, fit_dp,
    format_tokens_compact, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_overview::OverviewTabState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color};
use crate::state::ViewState;
use crate::surfaces::format_cost;
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_metered_overview_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ov: &OverviewTabState,
    icons: &BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    y: f32,
    content_w: f32,
    body_y: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let m3_models = state
        .m3
        .as_ref()
        .map(|m| m.metered_models.as_slice())
        .unwrap_or(&[]);
    let model_n = m3_models.len();
    let chips_h = if !state.metered.accounts.is_empty() {
        22.0
    } else {
        0.0
    };
    let breakdown_h = if ov.metered_expanded && model_n > 0 {
        22.0 + model_n as f32 * 26.0
    } else {
        0.0
    };
    let metered_h = 68.0 + chips_h + breakdown_h;
    if y > viewport_bottom || y + metered_h < body_y - 1.0 {
        return metered_h + 10.0;
    }
    draw_inset_group_card(pm, origin_x, y, content_w, metered_h, scale, palette);
    push_text(
        texts,
        "按量消费概览",
        origin_x + 14.0,
        y + 11.0,
        140.0,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    let m = &state.metered;
    let today_fmt = format_cost(&m.currency_symbol, m.today_cost, m.is_estimated);
    let month_fmt = format_cost(&m.currency_symbol, m.month_cost, m.is_estimated);
    let rate = if m.live_tok_s > 0.0 {
        format!(" · {:.1} tok/s", m.live_tok_s)
    } else {
        String::new()
    };
    let today_str = format!(
        "今日 {today_fmt} · 本月 {month_fmt} · {}{rate}",
        format_tokens_compact(m.today_tokens)
    );
    push_text(
        texts,
        fit_dp(&today_str, content_w - 28.0, 13.5),
        origin_x + 14.0,
        y + 34.0,
        content_w - 28.0,
        22.0,
        TextRole::NumericBold,
        13.5,
        palette.text,
    );
    if !m.accounts.is_empty() {
        let mut cx = origin_x + 14.0;
        for ma in m.accounts.iter().take(4) {
            let bal_txt = if let Some(b) = ma.balance {
                format!(
                    "{} 余额 {}",
                    ma.name,
                    format_cost(&m.currency_symbol, b, false)
                )
            } else if let Some(p) = ma.points_balance {
                format!("{} {} 积分", ma.name, p.round_dp(0))
            } else {
                format!(
                    "{} {}",
                    ma.name,
                    format_cost(&m.currency_symbol, ma.today_cost, ma.is_estimated)
                )
            };
            let icon_dp = 12.0_f32;
            let cw =
                (estimate_text_width_dp(&bal_txt, 10.0) + icon_dp + 16.0).min(content_w - 28.0);
            if cx + cw > origin_x + content_w - 10.0 {
                break;
            }
            fill_rounded_rect(
                pm,
                cx * scale,
                (y + 58.0) * scale,
                cw * scale,
                17.0 * scale,
                8.5 * scale,
                hex_color(palette.hud_slot, 255),
            );
            crate::render::layout_kit::draw_resolved_icon_dp(
                pm,
                icons,
                crate::render::layout_kit::IconRef::resolve(&ma.brand_id),
                cx + 5.0,
                y + 60.5,
                icon_dp,
                scale,
                is_dark,
            );
            push_text(
                texts,
                fit_dp(&bal_txt, (cw - icon_dp - 13.0).max(16.0), 10.0),
                cx + icon_dp + 9.0,
                y + 59.0,
                (cw - icon_dp - 11.0).max(16.0),
                15.0,
                TextRole::Numeric,
                10.0,
                if ma.balance_alert {
                    palette.warning
                } else {
                    palette.text_secondary
                },
            );
            cx += cw + 5.0;
        }
    }
    if model_n > 0 {
        let toggle_lbl = if ov.metered_expanded {
            format!("  收起模型拆解 ({model_n})")
        } else {
            format!("  按模型拆解 ({model_n})")
        };
        let bw = (estimate_text_width_dp(&toggle_lbl, 11.5) + 22.0).min(content_w - 130.0);
        let bx = origin_x + content_w - bw - 12.0;
        draw_action_button(
            pm,
            texts,
            hits,
            bx,
            y + 9.0,
            bw,
            24.0,
            scale,
            &toggle_lbl,
            ov.metered_expanded,
            HitAction::ToggleMeteredBreakdown,
            palette,
        );
        crate::render::icons::draw_chevron(
            pm,
            (bx + 11.0) * scale,
            (y + 21.0) * scale,
            9.0 * scale,
            ov.metered_expanded,
            hex_color(palette.text_secondary, 255),
        );
    }
    if ov.metered_expanded && model_n > 0 {
        let bar_x = origin_x + 14.0;
        let bar_y = y + 60.0 + chips_h;
        let bar_w = content_w - 28.0;
        draw_seam(
            pm,
            origin_x + 12.0,
            bar_y - 4.0,
            content_w - 24.0,
            scale,
            palette,
        );
        let total_tok: u64 = m3_models.iter().map(|m| m.tokens).sum::<u64>().max(1);
        let dim_hex = [
            palette.metered_official,
            palette.metered_cache,
            palette.metered_estimate,
            palette.metered_reasoning,
            palette.metered_points,
        ];
        fill_rounded_rect(
            pm,
            bar_x * scale,
            bar_y * scale,
            bar_w * scale,
            8.0 * scale,
            4.0 * scale,
            hex_color(palette.trough, 255),
        );
        let mut sx = bar_x;
        for (i, m) in m3_models.iter().enumerate() {
            let sw = (m.tokens as f32 / total_tok as f32 * bar_w).max(2.0);
            fill_rounded_rect(
                pm,
                sx * scale,
                bar_y * scale,
                sw.min(bar_x + bar_w - sx) * scale,
                8.0 * scale,
                3.0 * scale,
                hex_color(dim_hex[i % 5], 255),
            );
            sx += sw;
        }
        let mut ry = bar_y + 16.0;
        for m in m3_models.iter() {
            crate::render::layout_kit::draw_resolved_icon_dp(
                pm,
                icons,
                crate::render::layout_kit::IconRef::resolve(&m.brand_id),
                origin_x + 14.0,
                ry + 4.0,
                14.0,
                scale,
                is_dark,
            );
            push_text(
                texts,
                fit_dp(&m.display_name, content_w - 196.0, 12.0),
                origin_x + 34.0,
                ry + 3.0,
                content_w - 196.0,
                18.0,
                TextRole::SubheadLatin,
                12.0,
                palette.text,
            );
            let right_meta = format!("{} · {:.0}%", format_tokens_compact(m.tokens), m.share_pct);
            let rmw = estimate_text_width_dp(&right_meta, 11.5);
            push_text(
                texts,
                right_meta,
                origin_x + content_w - 14.0 - rmw,
                ry + 3.0,
                rmw + 6.0,
                18.0,
                TextRole::Numeric,
                11.5,
                palette.muted,
            );
            hits.push(HitRegion {
                x: origin_x + 10.0,
                y: ry,
                w: content_w - 20.0,
                h: 24.0,
                action: HitAction::JumpModelTokens(m.model_key.clone()),
                tooltip: Some(vec![
                    m.display_name.clone(),
                    "点击跳转 Token 统计并筛选此模型".to_string(),
                ]),
            });
            ry += 26.0;
        }
    }
    metered_h + 10.0
}
