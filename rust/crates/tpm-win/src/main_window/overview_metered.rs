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
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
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
    if y + 34.0 > viewport_bottom || y + metered_h < body_y - 1.0 {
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
    if y + 56.0 <= viewport_bottom {
        push_text(
            texts,
            fit_dp(&today_str, content_w - 28.0, 14.0),
            origin_x + 14.0,
            y + 34.0,
            content_w - 28.0,
            22.0,
            TextRole::NumericBold,
            14.0,
            palette.text,
        );
    }
    if !m.accounts.is_empty() && y + 75.0 <= viewport_bottom {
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
            let is_hc = crate::render::palette_presets::active_frame_palette()
                == crate::state_dashboard::PaletteId::Hc;
            let (bg_h, bd_h, bd_a, fg_h) = match (is_dark, is_hc) {
                (true, true) => ("#2D3545", palette.border, 255, palette.text),
                (true, false) => ("#2D3545", "#4B5870", 255, palette.text),
                (false, true) => (
                    palette.hud_slot,
                    palette.border,
                    255,
                    palette.text_secondary,
                ),
                (false, false) => (
                    palette.hud_slot,
                    palette.border_subtle,
                    180,
                    palette.text_secondary,
                ),
            };
            let pill_fg = if ma.balance_alert {
                palette.warning
            } else {
                fg_h
            };
            let r = (
                cx * scale,
                (y + 58.0) * scale,
                cw * scale,
                17.0 * scale,
                8.5 * scale,
            );
            fill_rounded_rect(pm, r.0, r.1, r.2, r.3, r.4, hex_color(bg_h, 255));
            stroke_rounded_rect(pm, r.0, r.1, r.2, r.3, r.4, 1.0, hex_color(bd_h, bd_a));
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
                pill_fg,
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
        let bw = (estimate_text_width_dp(&toggle_lbl, 11.0) + 22.0).min(content_w - 130.0);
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
            hex_color(
                if ov.metered_expanded {
                    palette.button_text
                } else {
                    palette.text_secondary
                },
                255,
            ),
        );
    }
    if ov.metered_expanded && model_n > 0 {
        let bar_x = origin_x + 14.0;
        let bar_y = y + 60.0 + chips_h;
        let bar_w = content_w - 28.0;
        if bar_y + 8.0 <= viewport_bottom {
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
        }
        let mut ry = bar_y + 16.0;
        for m in m3_models.iter() {
            if ry + 24.0 <= viewport_bottom {
                let row_act = HitAction::JumpModelTokens(m.model_key.clone());
                let (ht, pt) = crate::main_window::anim::frame_hover_press(&row_act);
                if ht > 0.01 || pt > 0.01 {
                    let a = (52.0 * ht + 38.0 * pt).round().clamp(1.0, 120.0) as u8;
                    fill_rounded_rect(
                        pm,
                        (origin_x + 10.0) * scale,
                        ry * scale,
                        (content_w - 20.0) * scale,
                        24.0 * scale,
                        6.0 * scale,
                        hex_color(palette.well_inset, a),
                    );
                }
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
                let right_meta =
                    format!("{} · {:.0}%", format_tokens_compact(m.tokens), m.share_pct);
                let rmw = estimate_text_width_dp(&right_meta, 11.0);
                push_text(
                    texts,
                    right_meta,
                    origin_x + content_w - 14.0 - rmw,
                    ry + 3.0,
                    rmw + 6.0,
                    18.0,
                    TextRole::Numeric,
                    11.0,
                    palette.muted,
                );
                hits.push(HitRegion {
                    x: origin_x + 10.0,
                    y: ry,
                    w: content_w - 20.0,
                    h: 24.0,
                    action: row_act,
                    tooltip: Some(vec![
                        m.display_name.clone(),
                        "点击跳转 Token 统计并筛选此模型".to_string(),
                    ]),
                });
            }
            ry += 26.0;
        }
    }
    metered_h + 10.0
}

#[cfg(test)]
mod r9_1b2_tests {
    use super::*;
    use crate::main_window::overview_agents_rows::parent_badge_metrics;
    use crate::main_window::tab_overview::overview_rings::{
        compute_ring_grid, render_ring_grid, ring_pct_font_dp,
    };
    use crate::main_window::tab_overview::render_overview_tab_with_pulse;
    use crate::main_window::tab_tokens::{
        pulse_numeric_color, render_tokens_tab_with_pulse, TokensTabState,
    };
    use crate::render::surface_tokens::rgba_color;
    use crate::state::{
        fixture_m3_view_state, AgentPhase, AgentRowView, CardStyle, WindowQuotaView,
    };
    use crate::state_m3::AgentGroupView;
    use std::time::Instant;
    use tpm_core::presentation::resolve_palette;

    #[test]
    fn pulse_numeric_color_math_clamp_and_alpha() {
        let base = rgba_color([220, 224, 232, 180]);
        let accent = rgba_color([64, 156, 255, 255]);
        assert_eq!(pulse_numeric_color(base, accent, 0.0), base);
        assert_eq!(pulse_numeric_color(base, accent, -0.5), base);
        assert_eq!(pulse_numeric_color(base, accent, f32::NAN), base);
        let mid = pulse_numeric_color(base, accent, 0.5);
        let full = pulse_numeric_color(base, accent, 1.0);
        let over = pulse_numeric_color(base, accent, 2.5);
        assert_ne!(mid, base);
        assert_ne!(mid, full);
        assert_eq!(over, full);
        for c in [mid, full, over] {
            assert!((c.alpha() - base.alpha()).abs() < 1e-6);
        }
        assert!(mid.blue() > base.blue() && mid.blue() < full.blue());
        assert!(mid.red() < base.red() && mid.red() > full.red());
    }

    #[test]
    fn render_tokens_tab_with_pulse_tints_only_kpis_without_layout_shift() -> Result<(), String> {
        let mut pm = tiny_skia::Pixmap::new(720, 640).ok_or("Pixmap::new failed")?;
        let (state, ts, icons) = (
            fixture_m3_view_state(true),
            TokensTabState::default(),
            BrandIconPool::global(),
        );
        let (pal, now) = (resolve_palette(true), Instant::now());
        let (mut t0, mut h0, mut t1, mut h1) = (Vec::new(), Vec::new(), Vec::new(), Vec::new());
        let ch0 = render_tokens_tab_with_pulse(
            &mut pm.as_mut(),
            &mut t0,
            &mut h0,
            &state,
            &ts,
            icons,
            16.0,
            32.0,
            680.0,
            620.0,
            0.0,
            1.0,
            pal,
            now,
            0.0,
        );
        let ch1 = render_tokens_tab_with_pulse(
            &mut pm.as_mut(),
            &mut t1,
            &mut h1,
            &state,
            &ts,
            icons,
            16.0,
            32.0,
            680.0,
            620.0,
            0.0,
            1.0,
            pal,
            now,
            0.8,
        );
        assert_eq!((ch0, t0.len()), (ch1, t1.len()));
        let mut tinted = 0usize;
        for (a, b) in t0.iter().zip(t1.iter()) {
            assert_eq!(
                (&a.text, a.x, a.y, a.max_w, a.max_h, a.role, a.font_dp, a.centered),
                (&b.text, b.x, b.y, b.max_w, b.max_h, b.role, b.font_dp, b.centered)
            );
            if matches!(
                a.role,
                TextRole::Numeric
                    | TextRole::NumericBold
                    | TextRole::MetricHero
                    | TextRole::MetricKpi
            ) {
                tinted += usize::from(a.rgb != b.rgb);
            } else {
                assert_eq!(a.rgb, b.rgb);
            }
        }
        assert!(tinted > 0, "expected >=1 numeric KPI item tinted");
        Ok(())
    }

    fn mk_group(source: &str) -> AgentGroupView {
        AgentGroupView {
            id: "g".into(),
            parent: AgentRowView {
                title: "Session".into(),
                brand_id: "claude_code".into(),
                phase: AgentPhase::Running,
                status_text: "运行中".into(),
                is_subagent: false,
                is_last_child: false,
                elapsed_label: "1m".into(),
                subagent_count: 0,
                subagent_kind: String::new(),
                elapsed_base_secs: None,
                is_orca: false,
                is_bot: false,
                source: source.into(),
                workspace: None,
                remote_host: None,
            },
            subagents: Vec::new(),
            collapsed_phase: AgentPhase::Running,
            raw_status: String::new(),
            waiting_for_subagents: false,
            is_orphan: false,
        }
    }

    #[test]
    fn overview_agents_src_w_cap_is_68_dp() {
        let long_grp = mk_group("CustomLongSourceTag");
        let long_bm = parent_badge_metrics(&long_grp, false, 0);
        assert!(
            (long_bm.src_w - 68.0).abs() < 1e-4,
            "src_w={}",
            long_bm.src_w
        );
        let short_grp = mk_group("local");
        let short_bm = parent_badge_metrics(&short_grp, false, 0);
        assert!(short_bm.src_w > 0.0 && short_bm.src_w <= 68.0);
    }

    #[test]
    fn overview_ring_font_size_is_integer_across_widths() -> Result<(), String> {
        for content_w in [
            320.0_f32, 360.0, 392.0, 420.0, 480.0, 552.0, 640.0, 704.0, 920.0,
        ] {
            for win_count in 1..=5 {
                let m = compute_ring_grid(content_w, win_count, 0.0);
                let fp = ring_pct_font_dp(m.diameter);
                assert!((12.0..=14.0).contains(&fp), "fp={fp} d={}", m.diameter);
                assert!(fp.fract().abs() < 1e-6, "non-integer fp={fp}");
            }
        }
        let mut pm = tiny_skia::Pixmap::new(800, 320).ok_or("Pixmap::new failed")?;
        let pal = resolve_palette(true);
        let wins: Vec<WindowQuotaView> = (0..4)
            .map(|i| WindowQuotaView {
                label: format!("W{i}"),
                used_percent: 25.0 + i as f64 * 10.0,
                reset_label: "2h".into(),
                tone: "ok".into(),
                risk: "low".into(),
                threshold_percent: 20.0,
                ..Default::default()
            })
            .collect();
        for cw in [392.0_f32, 704.0] {
            let mut texts = Vec::new();
            render_ring_grid(
                &mut pm.as_mut(),
                &mut texts,
                &wins,
                16.0,
                16.0,
                0.0,
                cw,
                1.0,
                pal,
            );
            assert!(!texts.is_empty());
            for item in &texts {
                assert!(
                    item.font_dp.fract().abs() < 1e-6,
                    "cw={cw} item={} non-integer font_dp={}",
                    item.text,
                    item.font_dp
                );
            }
        }
        Ok(())
    }

    #[test]
    fn render_overview_tab_with_pulse_tints_numeric_without_layout_shift() -> Result<(), String> {
        let mut pm = tiny_skia::Pixmap::new(720, 640).ok_or("Pixmap::new failed")?;
        let ov = OverviewTabState::default();
        let icons = BrandIconPool::global();
        let pal = resolve_palette(true);
        for style in [CardStyle::Bar, CardStyle::Ring] {
            let mut state = (*fixture_m3_view_state(true)).clone();
            state.card_style = style;
            let (mut t0, mut h0) = (Vec::new(), Vec::new());
            let (mut t1, mut h1) = (Vec::new(), Vec::new());
            let ch0 = render_overview_tab_with_pulse(
                &mut pm.as_mut(),
                &mut t0,
                &mut h0,
                &state,
                &ov,
                icons,
                16.0,
                32.0,
                680.0,
                620.0,
                0.0,
                1.0,
                pal,
                0.0,
            );
            let ch1 = render_overview_tab_with_pulse(
                &mut pm.as_mut(),
                &mut t1,
                &mut h1,
                &state,
                &ov,
                icons,
                16.0,
                32.0,
                680.0,
                620.0,
                0.0,
                1.0,
                pal,
                0.8,
            );
            assert_eq!(ch0, ch1);
            assert_eq!(t0.len(), t1.len());
            let mut tinted = 0usize;
            for (a, b) in t0.iter().zip(t1.iter()) {
                assert_eq!(a.text, b.text);
                assert_eq!((a.x, a.y, a.max_w, a.max_h), (b.x, b.y, b.max_w, b.max_h));
                assert_eq!(
                    (a.role, a.font_dp, a.centered),
                    (b.role, b.font_dp, b.centered)
                );
                if matches!(
                    a.role,
                    TextRole::Numeric
                        | TextRole::NumericBold
                        | TextRole::MetricHero
                        | TextRole::MetricKpi
                ) {
                    if a.rgb != b.rgb {
                        tinted += 1;
                    }
                } else {
                    assert_eq!(a.rgb, b.rgb);
                }
            }
            assert!(
                tinted > 0,
                "style={style:?}: expected >=1 numeric readout tinted"
            );
        }
        Ok(())
    }
}
