#![forbid(unsafe_code)]

//! Tab 1 (`概览` / Overview) renderer:
//! - Multi-plan switcher (`<=4` -> `SegmentedBar` with `"全部 (N)"`; `>4` -> `"全部"` + `FluentSelect`)
//! - Quota window cards (4-tier gradient bars/rings, threshold markers, reset countdowns, `"接入 Agent ▾"`)
//! - Metered overview card (collapsible `"▸ 按模型拆解 (N)"` / `"▾ 收起模型拆解 (N)"`, `8dp` `StackedBreakdownBar`, clickable rows)
//! - Agent panel (`overview_agents::render_agent_panel`).

use std::collections::BTreeSet;

use tiny_skia::PixmapMut;
use tpm_core::presentation::{headroom_level, SemanticPalette};

use crate::main_window::controls::{
    draw_action_button, draw_fluent_select, draw_fluent_select_popup, draw_segmented_bar,
    estimate_text_width_dp, fit_dp, format_tokens_compact, push_text, HitAction, HitRegion,
    TextBufItem,
};
use crate::main_window::overview_agents::render_agent_panel;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{
    draw_card, draw_progress_bar, draw_quota_ring, fill_rounded_rect, hex_color,
};
use crate::state::{CardStyle, ViewState};
use crate::win32_sys::dwrite::TextRole;

#[derive(Debug, Default)]
pub struct OverviewTabState {
    pub selected_plan: Option<usize>,
    pub plan_dropdown_open: bool,
    pub metered_expanded: bool,
    pub agents_expand_all: bool,
    pub expanded_subagents: BTreeSet<String>,
}

const BREAKDOWN_COLORS: [usize; 5] = [0, 1, 2, 3, 4];

#[allow(clippy::too_many_arguments)]
pub fn render_overview_tab(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ov: &OverviewTabState,
    icons: &BrandIconPool,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_bottom: f32,
    scroll_y: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let mut y = start_y - scroll_y;
    let is_dark = state.effective_is_dark();

    // 1. Multi-plan switcher: <=4 -> SegmentedBar; >4 -> "全部" toggle + FluentSelect.
    if !state.accounts.is_empty() {
        if state.accounts.len() <= 4 {
            let mut items: Vec<(String, HitAction)> = Vec::with_capacity(state.accounts.len() + 1);
            items.push((
                format!("全部 ({})", state.accounts.len()),
                HitAction::SelectPlan(None),
            ));
            for (i, acc) in state.accounts.iter().enumerate() {
                items.push((acc.name.clone(), HitAction::SelectPlan(Some(i))));
            }
            let refs: Vec<(&str, HitAction)> =
                items.iter().map(|(s, a)| (s.as_str(), a.clone())).collect();
            let active_idx = ov.selected_plan.map(|i| i + 1).unwrap_or(0);
            draw_segmented_bar(
                pm, texts, hits, origin_x, y, content_w, 30.0, 8.0, scale, &refs, active_idx, None,
                palette,
            );
            y += 38.0;
        } else {
            draw_action_button(
                pm,
                texts,
                hits,
                origin_x,
                y,
                74.0,
                28.0,
                scale,
                "全部",
                ov.selected_plan.is_none(),
                HitAction::SelectPlan(None),
                palette,
            );
            let cur_label = ov
                .selected_plan
                .and_then(|i| state.accounts.get(i))
                .map(|a| a.name.as_str())
                .unwrap_or("选择套餐…");
            draw_fluent_select(
                pm,
                texts,
                hits,
                origin_x + 82.0,
                y,
                (content_w - 82.0).max(120.0),
                28.0,
                scale,
                cur_label,
                ov.plan_dropdown_open,
                false,
                HitAction::TogglePlanDropdown,
                palette,
            );
            y += 36.0;
        }
    }

    // 2. Quota window cards.
    if state.accounts.is_empty() {
        draw_card(
            pm,
            origin_x * scale,
            y * scale,
            content_w * scale,
            64.0 * scale,
            14.0 * scale,
            hex_color(palette.card, 255),
            hex_color(palette.border, 255),
        );
        push_text(
            texts,
            "尚未配置套餐账号，可在“设置”中添加",
            origin_x + 14.0,
            y + 22.0,
            content_w - 28.0,
            20.0,
            TextRole::Body,
            13.0,
            palette.muted,
        );
        y += 74.0;
    } else {
        for (idx, acc) in state.accounts.iter().enumerate() {
            if let Some(sel) = ov.selected_plan {
                if sel != idx {
                    continue;
                }
            }
            let win_count = acc.windows.len().max(1);
            let card_h = match state.card_style {
                CardStyle::Ring => 138.0_f32,
                CardStyle::Bar => 48.0 + win_count as f32 * 36.0,
            };
            draw_card(
                pm,
                origin_x * scale,
                y * scale,
                content_w * scale,
                card_h * scale,
                14.0 * scale,
                hex_color(palette.card, 255),
                hex_color(palette.border, 255),
            );
            draw_brand_icon(
                pm,
                icons,
                &acc.brand_id,
                origin_x + 12.0,
                y + 12.0,
                16.0,
                scale,
                is_dark,
            );
            push_text(
                texts,
                fit_dp(&acc.name, content_w - 150.0, 14.0),
                origin_x + 34.0,
                y + 10.0,
                content_w - 150.0,
                20.0,
                TextRole::SubheadLatin,
                14.0,
                palette.text,
            );
            draw_action_button(
                pm,
                texts,
                hits,
                origin_x + content_w - 102.0,
                y + 8.0,
                90.0,
                24.0,
                scale,
                "接入 Agent ▾",
                false,
                HitAction::HookupMenu(idx),
                palette,
            );

            match state.card_style {
                CardStyle::Bar => {
                    let mut wy = y + 40.0;
                    for w in &acc.windows {
                        let rem = (100.0 - w.used_percent).clamp(0.0, 100.0);
                        let lvl =
                            headroom_level(w.used_percent, &w.tone, &w.risk, w.threshold_percent);
                        push_text(
                            texts,
                            &w.label,
                            origin_x + 14.0,
                            wy,
                            60.0,
                            16.0,
                            TextRole::BodyBold,
                            12.0,
                            palette.text_secondary,
                        );
                        let meta = if w.reset_label.is_empty() {
                            format!("剩余 {:.0}%", rem)
                        } else {
                            format!("剩余 {:.0}% · 重置 {}", rem, w.reset_label)
                        };
                        let mw = estimate_text_width_dp(&meta, 11.5);
                        push_text(
                            texts,
                            meta,
                            origin_x + content_w - 14.0 - mw,
                            wy,
                            mw + 8.0,
                            16.0,
                            TextRole::Numeric,
                            11.5,
                            palette.muted,
                        );
                        draw_progress_bar(
                            pm,
                            (origin_x + 14.0) * scale,
                            (wy + 19.0) * scale,
                            (content_w - 28.0) * scale,
                            7.0 * scale,
                            rem,
                            w.threshold_percent,
                            lvl,
                            palette,
                        );
                        wy += 36.0;
                    }
                }
                CardStyle::Ring => {
                    let col_w = (content_w - 28.0) / win_count as f32;
                    for (wi, w) in acc.windows.iter().enumerate() {
                        let rem = (100.0 - w.used_percent).clamp(0.0, 100.0);
                        let lvl =
                            headroom_level(w.used_percent, &w.tone, &w.risk, w.threshold_percent);
                        let cx = origin_x + 14.0 + col_w * (wi as f32 + 0.5);
                        draw_quota_ring(
                            pm,
                            cx * scale,
                            (y + 72.0) * scale,
                            56.0 * scale,
                            5.0 * scale,
                            rem,
                            w.threshold_percent,
                            lvl,
                            palette,
                        );
                        let pct_str = format!("{:.0}%", rem);
                        let pw = estimate_text_width_dp(&pct_str, 13.0);
                        push_text(
                            texts,
                            pct_str,
                            cx - pw * 0.5,
                            y + 64.0,
                            pw + 6.0,
                            18.0,
                            TextRole::NumericBold,
                            13.0,
                            palette.text,
                        );
                        let lbl = if w.reset_label.is_empty() {
                            w.label.clone()
                        } else {
                            format!("{} · {}", w.label, w.reset_label)
                        };
                        let lw = estimate_text_width_dp(&lbl, 11.0);
                        push_text(
                            texts,
                            lbl,
                            cx - lw * 0.5,
                            y + 106.0,
                            col_w - 6.0,
                            16.0,
                            TextRole::Numeric,
                            11.0,
                            palette.muted,
                        );
                    }
                }
            }
            y += card_h + 10.0;
        }
    }

    // 3. Metered overview card with collapsible model breakdown & 8dp StackedBreakdownBar.
    let m3_models = state
        .m3
        .as_ref()
        .map(|m| m.metered_models.as_slice())
        .unwrap_or(&[]);
    let model_n = m3_models.len();
    let breakdown_h = if ov.metered_expanded && model_n > 0 {
        22.0 + model_n as f32 * 26.0
    } else {
        0.0
    };
    let metered_h = 74.0 + breakdown_h;
    draw_card(
        pm,
        origin_x * scale,
        y * scale,
        content_w * scale,
        metered_h * scale,
        14.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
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
    let today_str = format!(
        "{}{:.2}  ·  {} Tokens",
        state.metered.currency_symbol,
        state.metered.today_cost,
        format_tokens_compact(state.metered.today_tokens)
    );
    push_text(
        texts,
        today_str,
        origin_x + 14.0,
        y + 34.0,
        content_w - 28.0,
        22.0,
        TextRole::NumericBold,
        16.0,
        palette.text,
    );
    if model_n > 0 {
        let toggle_lbl = if ov.metered_expanded {
            format!("▾ 收起模型拆解 ({model_n})")
        } else {
            format!("▸ 按模型拆解 ({model_n})")
        };
        let bw = (estimate_text_width_dp(&toggle_lbl, 11.5) + 18.0).min(content_w - 130.0);
        draw_action_button(
            pm,
            texts,
            hits,
            origin_x + content_w - bw - 12.0,
            y + 9.0,
            bw,
            24.0,
            scale,
            &toggle_lbl,
            ov.metered_expanded,
            HitAction::ToggleMeteredBreakdown,
            palette,
        );
    }
    if ov.metered_expanded && model_n > 0 {
        let bar_x = origin_x + 14.0;
        let bar_y = y + 66.0;
        let bar_w = content_w - 28.0;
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
                hex_color(dim_hex[BREAKDOWN_COLORS[i % 5]], 255),
            );
            sx += sw;
        }
        let mut ry = bar_y + 18.0;
        for (i, m) in m3_models.iter().enumerate() {
            fill_rounded_rect(
                pm,
                (origin_x + 14.0) * scale,
                (ry + 7.0) * scale,
                8.0 * scale,
                8.0 * scale,
                4.0 * scale,
                hex_color(dim_hex[BREAKDOWN_COLORS[i % 5]], 255),
            );
            push_text(
                texts,
                fit_dp(&m.display_name, content_w - 190.0, 12.0),
                origin_x + 28.0,
                ry + 3.0,
                content_w - 190.0,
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
    y += metered_h + 10.0;

    // 4. Agent panel.
    y += render_agent_panel(
        pm,
        texts,
        hits,
        state,
        ov,
        icons,
        origin_x,
        y,
        content_w,
        viewport_bottom,
        scale,
        palette,
    );

    if ov.plan_dropdown_open && state.accounts.len() > 4 {
        let opts: Vec<(String, bool, HitAction)> = state
            .accounts
            .iter()
            .enumerate()
            .map(|(i, acc)| {
                (
                    acc.name.clone(),
                    ov.selected_plan == Some(i),
                    HitAction::SelectPlan(Some(i)),
                )
            })
            .collect();
        draw_fluent_select_popup(
            pm,
            texts,
            hits,
            origin_x + 82.0,
            start_y - scroll_y + 30.0,
            (content_w - 82.0).max(160.0),
            scale,
            &opts,
            palette,
        );
    }

    (y + scroll_y) - start_y
}

#[allow(clippy::too_many_arguments)]
pub fn draw_brand_icon(
    pm: &mut PixmapMut<'_>,
    icons: &BrandIconPool,
    brand_id: &str,
    x: f32,
    y: f32,
    size_dp: f32,
    scale: f32,
    is_dark: bool,
) {
    let _ = icons.draw_into(pm, brand_id, is_dark, x * scale, y * scale, size_dp * scale);
}
