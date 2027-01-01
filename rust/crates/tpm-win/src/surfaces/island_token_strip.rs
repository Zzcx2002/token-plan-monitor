#![forbid(unsafe_code)]

//! Expanded Dynamic Island 3-category Token strip (`D-36`, `<= 120 LOC`).
use super::super::TextRow;
use crate::main_window::controls::{estimate_text_width_dp, format_tokens_compact as fk};
use crate::main_window::tokens_legends::fold_three_dims;
use crate::render::{
    canvas::{fill_circle, fill_rounded_rect as frr},
    gradients::fill_h_grad_rrect,
};
use crate::state::ViewState;
use crate::win32_sys::dwrite::{DWriteEngine as Dw, TextRole as R};
use tiny_skia::{Color as C, PixmapMut};

const CS: [(u8, u8, u8); 3] = [(0x82, 0xC4, 0xFF), (0xFF, 0xCA, 0x6E), (0x68, 0xE3, 0x9A)];
const LB: [&str; 3] = ["输入", "输出", "缓存读"];
pub(super) const ISLAND_BOT_BADGE_W_DP: f32 = 34.0;

pub(in crate::surfaces) fn token_strip_height_dp(st: &ViewState, r2: bool) -> f64 {
    let (a, b, c) = fold_three_dims(st.metered.today_dims);
    let sum = a.saturating_add(b).saturating_add(c);
    if !st.metered.enabled && st.metered.today_tokens == 0 && sum == 0 && !r2 {
        return 0.0;
    }
    24.0 + if sum > 0 { 6.0 } else { 0.0 } + if r2 { 20.0 } else { 0.0 }
}

fn meas(dw: Option<&Dw>, t: &str, r: R, sz: f32, s: f32) -> f32 {
    dw.and_then(|d| d.measure_text_width_dp(t, r, sz, 200.0, 16.0, s))
        .unwrap_or_else(|| estimate_text_width_dp(t, sz))
}

/// Draw Row 1 (`今日` + `输入 / 输出 / 缓存读` + `3dp` bar + divider); `g = [x, y, w, pf, s]`.
#[inline(never)]
pub(in crate::surfaces) fn draw_token_strip_row1(
    v: &mut PixmapMut<'_>,
    tx: &mut Vec<TextRow>,
    dw: Option<&Dw>,
    st: &ViewState,
    g: [f32; 5],
    r2: bool,
) -> f32 {
    let [x, y, w, pf, s] = g;
    let (a, b, c) = fold_three_dims(st.metered.today_dims);
    let (vs, sum) = ([a, b, c], a.saturating_add(b).saturating_add(c));
    let total = st.metered.today_tokens.max(sum);
    let mut ny = y + 24.0;
    if total == 0 {
        let empty = "今日暂无 Token 用量".into();
        tx.push((empty, x, y + 5.0, w, R::Body, 10.0, (0xAB, 0xB6, 0xC7)));
    } else {
        let mut hd = String::from("今日 ");
        hd.push_str(&fk(total));
        let hw = meas(dw, &hd, R::NumericBold, 11.0, s) + 4.0;
        tx.push((hd, x, y + 4.0, hw, R::NumericBold, 11.0, (0xF8, 0xFA, 0xFC)));
        if sum > 0 {
            let ls = [0, 1, 2].map(|i| {
                let mut l = String::from(LB[i]);
                l.push(' ');
                l.push_str(&fk(vs[i]));
                l
            });
            let ws = [0, 1, 2].map(|i| meas(dw, &ls[i], R::Numeric, 10.0, s) + 2.0);
            let rem = w - hw - 6.0;
            let n = if ws[0] + ws[1] + ws[2] + 36.0 <= rem {
                3
            } else if ws[0] + ws[1] + 22.0 <= rem {
                2
            } else {
                0
            };
            let mut sx = x + w;
            for i in (0..n).rev() {
                sx -= ws[i];
                tx.push((ls[i].clone(), sx, y + 5.0, ws[i], R::Numeric, 10.0, CS[i]));
                let cc = C::from_rgba8(CS[i].0, CS[i].1, CS[i].2, 255);
                fill_circle(v, pf + (sx - 4.5) * s, pf + (y + 11.5) * s, 2.5 * s, cc);
                sx -= 14.0;
            }
            let (by, bh, mut bx) = (pf + (y + 21.0) * s, 3.0 * s, pf + x * s);
            let trk = C::from_rgba8(0x1B, 0x20, 0x2C, 255);
            frr(v, bx, by, w * s, bh, 1.5 * s, trk);
            for (i, &k) in vs.iter().enumerate() {
                let sw = if i == 2 {
                    (pf + (x + w) * s - bx).max(0.0)
                } else {
                    w * s * (k as f32 / sum as f32)
                };
                if k > 0 && sw > 0.5 {
                    let dw = sw.max(2.0 * s).min((pf + (x + w) * s - bx).max(0.0));
                    let cc = C::from_rgba8(CS[i].0, CS[i].1, CS[i].2, 255);
                    frr(v, bx, by, dw, bh, 1.5 * s, cc);
                    bx += sw;
                }
            }
            ny = y + 30.0;
        }
    }
    if r2 {
        let (h, dx, dy) = (w * 0.5 * s, pf + x * s, pf + (ny - 1.0) * s);
        let z = C::from_rgba8(255, 255, 255, 0);
        let m = C::from_rgba8(255, 255, 255, 24);
        fill_h_grad_rrect(v, [dx, dy, h, 1.0, 0.0], z, m);
        fill_h_grad_rrect(v, [dx + h, dy, h, 1.0, 0.0], m, z);
    }
    ny + 10.0
}

#[allow(clippy::too_many_arguments)]
pub(in crate::surfaces) fn draw_island_col3_leading_badges(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    tooltip_hits: &mut Vec<([f32; 4], String)>,
    row: &crate::state::AgentRowView,
    mut title_x: f32,
    r_mid: f32,
    pad_f: f32,
    s: f32,
) -> f32 {
    use super::super::island_geom::{rgb_color, rgb_tuple, ISLAND_DARK};
    use super::super::island_render::push_centered_text;
    use crate::render::layout_kit::{display_role_badge_zh, role_badge_width_dp};
    use crate::render::remote_pill::{
        draw_remote_pill_shape, normalized_remote_host, remote_host_tooltip_line, RemotePillColors,
        REMOTE_PILL_LABEL, REMOTE_PILL_SURFACE_H_DP, REMOTE_PILL_SURFACE_W_DP,
    };

    if row.is_subagent {
        let role_zh = display_role_badge_zh(&row.subagent_kind, row.is_orca);
        let rw = role_badge_width_dp(&role_zh);
        frr(
            view,
            pad_f + title_x * s,
            pad_f + (r_mid - 9.0) * s,
            rw * s,
            18.0 * s,
            5.0 * s,
            rgb_color(ISLAND_DARK.subagent_tag, 255),
        );
        push_centered_text(
            text_items,
            centered_mask,
            (
                role_zh,
                title_x,
                r_mid - 6.5,
                rw,
                R::Body,
                10.0,
                rgb_tuple(ISLAND_DARK.subagent_tag_text),
            ),
        );
        title_x += rw + 6.0;
    }
    if let Some(host) = normalized_remote_host(row.remote_host.as_deref()) {
        let py = r_mid - REMOTE_PILL_SURFACE_H_DP * 0.5;
        let colors = RemotePillColors::for_island_row_or_card(true, false);
        draw_remote_pill_shape(
            view,
            pad_f / s + title_x,
            pad_f / s + py,
            REMOTE_PILL_SURFACE_W_DP,
            REMOTE_PILL_SURFACE_H_DP,
            colors,
            s,
        );
        let fg = super::super::hex_rgb(colors.fg_hex);
        push_centered_text(
            text_items,
            centered_mask,
            (
                REMOTE_PILL_LABEL.to_string(),
                title_x,
                py + 1.0,
                REMOTE_PILL_SURFACE_W_DP,
                R::BodyBold,
                10.0,
                fg,
            ),
        );
        tooltip_hits.push((
            [
                title_x,
                py,
                REMOTE_PILL_SURFACE_W_DP,
                REMOTE_PILL_SURFACE_H_DP,
            ],
            remote_host_tooltip_line(host),
        ));
        title_x += REMOTE_PILL_SURFACE_W_DP + 4.0;
    }
    title_x
}

#[allow(clippy::too_many_arguments)]
pub(in crate::surfaces) fn draw_island_inline_badges(
    view: &mut PixmapMut<'_>,
    non_centered: &mut Vec<TextRow>,
    icons: &crate::render::brand_icons::BrandIconPool,
    row: &crate::state::AgentRowView,
    col3_x: f32,
    mut rx: f32,
    r_mid: f32,
    pad_f: f32,
    pad_dp: f32,
    s: f32,
) -> f32 {
    use super::super::island_geom::{rgb_color, rgb_tuple, ISLAND_BOT_CYAN_BG, ISLAND_BOT_CYAN_FG};
    use crate::render::icons::draw_bot_glyph;
    use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
    if row.is_orca {
        if rx - 40.0 >= col3_x + 136.0 {
            rx -= 40.0;
            frr(
                view,
                pad_f + rx * s,
                pad_f + (r_mid - 7.5) * s,
                40.0 * s,
                15.0 * s,
                7.5 * s,
                tiny_skia::Color::from_rgba8(0x15, 0x34, 0x38, 255),
            );
            if crate::render::palette_presets::active_frame_palette()
                == crate::state_dashboard::PaletteId::Hc
            {
                crate::render::canvas::stroke_rounded_rect(
                    view,
                    pad_f + rx * s,
                    pad_f + (r_mid - 7.5) * s,
                    40.0 * s,
                    15.0 * s,
                    7.5 * s,
                    1.0,
                    tiny_skia::Color::from_rgba8(0x9A, 0xA0, 0xB0, 255),
                );
            }
            draw_resolved_icon_dp(
                view,
                icons,
                IconRef::Brand("orca"),
                pad_dp + rx + 3.5,
                pad_dp + r_mid - 4.5,
                9.0,
                s,
                true,
            );
            non_centered.push((
                "Orca".into(),
                rx + 14.0,
                r_mid - 6.5,
                25.0,
                R::BodyBold,
                10.0,
                (0x67, 0xE8, 0xF9),
            ));
        } else {
            rx -= 12.0;
            draw_resolved_icon_dp(
                view,
                icons,
                IconRef::Brand("orca"),
                pad_dp + rx,
                pad_dp + r_mid - 5.5,
                11.0,
                s,
                true,
            );
        }
        rx -= 4.0;
    }
    if row.is_bot && row.phase != crate::state::AgentPhase::Idle {
        let bw = ISLAND_BOT_BADGE_W_DP;
        rx -= bw;
        let bg = rgb_color(ISLAND_BOT_CYAN_BG, 255);
        let fg = rgb_color(ISLAND_BOT_CYAN_FG, 255);
        frr(
            view,
            pad_f + rx * s,
            pad_f + (r_mid - 8.0) * s,
            bw * s,
            16.0 * s,
            8.0 * s,
            bg,
        );
        draw_bot_glyph(view, pad_f + (rx + 7.5) * s, pad_f + r_mid * s, 9.0 * s, fg);
        non_centered.push((
            "Bot".into(),
            rx + 14.0,
            r_mid - 6.5,
            bw - 16.0,
            R::BodyBold,
            10.0,
            rgb_tuple(ISLAND_BOT_CYAN_FG),
        ));
        rx -= 4.0;
    }
    rx
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::main_window::controls::fit_dp;
    use crate::render::agent_row_grid::IslandRowCols;
    use crate::render::brand_icons::BrandIconPool;
    use crate::state::{AgentPhase, AgentRowView};
    use crate::win32_sys::dwrite::DWriteEngine;

    fn mk_agent(phase: AgentPhase, is_bot: bool, is_orca: bool) -> AgentRowView {
        AgentRowView {
            title: "Orca Bot · 值班巡检".into(),
            brand_id: "codex".into(),
            phase,
            status_text: "执行中".into(),
            is_subagent: false,
            is_last_child: false,
            elapsed_label: "01:32".into(),
            subagent_count: 0,
            subagent_kind: String::new(),
            elapsed_base_secs: Some(92),
            is_orca,
            is_bot,
            source: "orca_session".into(),
            workspace: None,
            remote_host: None,
        }
    }

    #[test]
    fn bot_badge_widened_to_34dp_with_symmetric_text_box() -> Result<(), String> {
        assert!((ISLAND_BOT_BADGE_W_DP - 34.0).abs() < f32::EPSILON);
        let cols = IslandRowCols::compute(392.0, 12.0, false);
        let icons = BrandIconPool::global();
        let mut pm = tiny_skia::Pixmap::new(416, 64).ok_or("pixmap")?;
        let mut texts = Vec::new();
        let active = mk_agent(AgentPhase::Running, true, true);
        let rx_after = draw_island_inline_badges(
            &mut pm.as_mut(),
            &mut texts,
            icons,
            &active,
            cols.col3_x,
            cols.col3_right_x,
            20.0,
            12.0,
            12.0,
            1.0,
        );
        let expected_bot_x = cols.col3_right_x - 40.0 - 4.0 - 34.0;
        assert!((rx_after - (expected_bot_x - 4.0)).abs() < 1e-4);
        assert!(expected_bot_x + 34.0 <= cols.status_x);
        assert!(rx_after - cols.col3_x >= 82.0);
        let orca_row = texts
            .iter()
            .find(|r| r.0 == "Orca")
            .ok_or("missing Orca text row")?;
        assert!((orca_row.5 - 10.0).abs() < 1e-4);
        assert!((orca_row.2 - (20.0 - 6.5)).abs() < 1e-4);
        assert_eq!(orca_row.6, (0x67, 0xE8, 0xF9));
        let bot_row = texts
            .iter()
            .find(|r| r.0 == "Bot")
            .ok_or("missing Bot text row")?;
        assert!((bot_row.1 - (expected_bot_x + 14.0)).abs() < 1e-4);
        assert!((bot_row.3 - 18.0).abs() < 1e-4);

        texts.clear();
        let idle = mk_agent(AgentPhase::Idle, true, false);
        let rx_idle = draw_island_inline_badges(
            &mut pm.as_mut(),
            &mut texts,
            icons,
            &idle,
            cols.col3_x,
            cols.col3_right_x,
            20.0,
            12.0,
            12.0,
            1.0,
        );
        assert!((rx_idle - cols.col3_right_x).abs() < 1e-4);
        assert!(!texts.iter().any(|r| r.0 == "Bot"));
        Ok(())
    }

    #[test]
    fn dwrite_title_fit_avoids_premature_truncation_and_overflow() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
        let dw = DWriteEngine::try_new()?;
        let cases = [
            (
                "Claude · #2 · 执行 cargo test",
                152.0_f32,
                R::Body,
                11.0_f32,
            ),
            ("Codex · Track1Worker", 112.0_f32, R::Body, 11.0_f32),
            ("Orca Bot · 值班巡检", 103.4_f32, R::BodyBold, 12.0_f32),
        ];
        for (raw, max_w, role, sz) in cases {
            let dwrite_fit = super::super::fit_island_title(Some(&dw), raw, max_w, role, sz, 1.0);
            let coarse = fit_dp(raw, max_w, sz);
            assert!(
                dwrite_fit.chars().count() > coarse.chars().count(),
                "expected DWrite fit to beat coarse fit_dp for {raw}: got {dwrite_fit:?} vs {coarse:?}"
            );
            let mw = dw
                .measure_text_width_dp(&dwrite_fit, role, sz, 400.0, 18.0, 1.0)
                .ok_or("measure failed")?;
            assert!(mw <= max_w, "title overflow for {raw}: {mw} > {max_w}");
            let fallback = super::super::fit_island_title(None, raw, max_w, role, sz, 1.0);
            assert!(!fallback.is_empty());
        }
        Ok(())
    }
}
