#![forbid(unsafe_code)]

//! Wave R10A automated gates (`G-R10-LAYOUT`, `G-R10-ICON`).

use std::fs;
use std::path::Path;

use tiny_skia::{Color, Pixmap};
use tpm_core::presentation::tokens::{SIDEBAR_DARK_BG, SIDEBAR_LIGHT_BG};
use tpm_core::presentation::DARK_PALETTE;

use super::gate_r10_tests::{cr, hex_rgb};

#[path = "gate_r10_p12_tests.rs"]
mod p12_tests;
use crate::main_window::body_clip::SETTINGS_SUBTAB_BAR_H_DP;
use crate::main_window::controls::{HitAction, HitRegion};
use crate::main_window::settings::page_account::render_account_page;
use crate::main_window::settings::page_prefs::render_prefs_page;
use crate::main_window::settings::SettingsState;
use crate::main_window::tab_history::{render_history_tab, HistoryTabState};
use crate::main_window::tab_overview::{render_overview_tab_with_pulse, OverviewTabState};
use crate::main_window::tab_tokens::{render_tokens_tab_with_pulse, TokensTabState};
use crate::main_window::tokens_kpi::render_token_kpis;
use crate::render::app_icon::{
    draw_app_icon, draw_app_icon_variant, draw_tray_mono_t, AppIconStatus, AppIconVariant,
};
use crate::render::brand_icons::{BrandIconPool, DARK_PAIR_IDS};
use crate::render::menu_icons::optical_stroke_w;
use crate::state::{fixture_m3_view_state, AgentPhase, CardPlanMode, CardStyle, CardTabMode};
use crate::state_m3::{HistoryMode, TokenDims};
use crate::surfaces::card::CardHitAction;
use crate::surfaces::card_render::card_render_metered::stacked_plan_row_geom;
use crate::surfaces::card_render::draw_card_body_centered;
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::hover_render::hover_content_height_dp;
use crate::surfaces::menu_summary::draw_menu_summary_card;
use crate::surfaces::{SharedRenderer, TextRow};

fn decode_png_rgba(path: &Path) -> Result<(u32, u32, Vec<u8>), String> {
    let bytes = fs::read(path).map_err(|e| format!("read {}: {e}", path.display()))?;
    let mut dec = png::Decoder::new(bytes.as_slice());
    dec.set_transformations(png::Transformations::normalize_to_color8());
    let mut reader = dec.read_info().map_err(|e| e.to_string())?;
    let mut buf = vec![0u8; reader.output_buffer_size()];
    let info = reader.next_frame(&mut buf).map_err(|e| e.to_string())?;
    Ok((info.width, info.height, buf[..info.buffer_size()].to_vec()))
}

fn opaque_margin_pct(w: u32, h: u32, rgba: &[u8]) -> f64 {
    let (mut min_x, mut min_y, mut max_x, mut max_y) = (w, h, 0u32, 0u32);
    for y in 0..h {
        for x in 0..w {
            if rgba[(y as usize * w as usize + x as usize) * 4 + 3] > 16 {
                min_x = min_x.min(x);
                min_y = min_y.min(y);
                max_x = max_x.max(x);
                max_y = max_y.max(y);
            }
        }
    }
    let m = min_x
        .max(min_y)
        .max(w.saturating_sub(1 + max_x))
        .max(h.saturating_sub(1 + max_y));
    f64::from(m) / f64::from(w.min(h)) * 100.0
}

#[test]
fn gate_r10_3_layout_thresholds() -> Result<(), String> {
    let mut st = (*fixture_m3_view_state(true)).clone();
    let icons = BrandIconPool::global();
    let mut pm = Pixmap::new(760, 680).ok_or("Pixmap::new")?;
    let body_y = 32.0_f32;
    assert_eq!(SETTINGS_SUBTAB_BAR_H_DP, 46.0);

    for (cw, exp_tb) in [(704.0_f32, 28.0_f32), (400.0_f32, 26.0_f32)] {
        let (mut ov_t, mut ov_h) = (Vec::new(), Vec::new());
        let ov = OverviewTabState::default();
        let _ = render_overview_tab_with_pulse(
            &mut pm.as_mut(),
            &mut ov_t,
            &mut ov_h,
            &st,
            &ov,
            icons,
            16.0,
            body_y + 8.0,
            cw,
            640.0,
            0.0,
            1.0,
            &DARK_PALETTE,
            0.0,
        );
        let first_h = ov_h.first().ok_or("missing overview toolbar hit")?;
        let exp_hit_h = (exp_tb - 6.0).max(24.0);
        let exp_hit_y = body_y + 8.0 + 3.0 - (exp_hit_h - (exp_tb - 6.0)) * 0.5;
        assert!((first_h.y - exp_hit_y).abs() < 0.01);
        assert_eq!(first_h.h, exp_hit_h);
        if cw == 704.0 {
            let card_y = body_y + 8.0 + exp_tb + 6.0;
            let seam_y = card_y + 36.0;
            let win_lbl = ov_t
                .iter()
                .find(|t| t.text.contains("5h") && t.y >= card_y)
                .ok_or("missing 5h window label")?;
            assert!(
                win_lbl.y - seam_y >= 10.0 - 0.01,
                "gap={}",
                win_lbl.y - seam_y
            );
        }
        let (mut tk_t, mut tk_h) = (Vec::new(), Vec::new());
        let ts = TokensTabState::default();
        let _ = render_tokens_tab_with_pulse(
            &mut pm.as_mut(),
            &mut tk_t,
            &mut tk_h,
            &st,
            &ts,
            icons,
            16.0,
            body_y + 8.0,
            cw,
            640.0,
            0.0,
            1.0,
            &DARK_PALETTE,
            std::time::Instant::now(),
            0.0,
        );
        assert_eq!(tk_h.first().map(|r| r.h), Some((exp_tb - 6.0).max(24.0)));
    }

    let (mut kt, _) = (Vec::new(), Vec::<HitRegion>::new());
    let kh = render_token_kpis(
        &mut pm.as_mut(),
        &mut kt,
        TokenDims::default(),
        0,
        16.0,
        40.0,
        704.0,
        32.0,
        640.0,
        1.0,
        &DARK_PALETTE,
    );
    assert_eq!(kh, 76.0 + 8.0 + 2.0);

    let cfg = SettingsState {
        acc_provider: "volcengine".into(),
        ..SettingsState::default()
    };
    let (mut at, mut ah, mut ae) = (Vec::new(), Vec::new(), Vec::new());
    let page_h = render_account_page(
        &mut pm.as_mut(),
        &mut at,
        &mut ah,
        &mut ae,
        &cfg,
        Some(icons),
        true,
        16.0,
        78.0,
        680.0,
        78.0,
        640.0,
        1.0,
        &DARK_PALETTE,
    );
    assert_eq!(ae.len(), 3);
    assert!(page_h > 300.0, "account page_h={page_h}");
    let last_edit_bot = ae.iter().map(|e| e.y_px + e.h_px).max().unwrap_or(0) as f32;
    let first_btn = ah
        .iter()
        .find(|r| r.y > last_edit_bot)
        .ok_or("missing account footer btn")?;
    let adv_hdr = ah
        .iter()
        .find(|r| {
            r.y > first_btn.y + first_btn.h
                && matches!(&r.action, HitAction::SettingsToggleSection(k) if k == "account:advanced")
        })
        .ok_or("missing account:advanced header hit")?;
    assert!(
        (adv_hdr.y - (first_btn.y + first_btn.h + 22.0)).abs() <= 1.0,
        "fields_h drift: adv_hdr.y={} btn_bot={}",
        adv_hdr.y,
        first_btn.y + first_btn.h
    );

    // Real render_history_tab: toolbar heights, "重置" clearance, "告警线" pill clearance.
    for (cw, exp_tb) in [(704.0_f32, 28.0_f32), (400.0_f32, 26.0_f32)] {
        pm.fill(Color::TRANSPARENT);
        let (mut ht_t, mut ht_h) = (Vec::new(), Vec::new());
        let mut ht_st = HistoryTabState {
            mode: HistoryMode::Plans,
            ..HistoryTabState::default()
        };
        let _ = render_history_tab(
            &mut pm.as_mut(),
            &mut ht_t,
            &mut ht_h,
            &st,
            &mut ht_st,
            icons,
            16.0,
            body_y + 8.0,
            cw,
            640.0,
            0.0,
            1.0,
            &DARK_PALETTE,
        );
        let h0 = ht_h.first().ok_or("missing history toolbar hit")?;
        let exp_hit_h = (exp_tb - 6.0).max(24.0);
        let exp_hit_y = body_y + 8.0 + 3.0 - (exp_hit_h - (exp_tb - 6.0)) * 0.5;
        assert!((h0.y - exp_hit_y).abs() < 0.01);
        assert_eq!(h0.h, exp_hit_h);
        if cw == 704.0 {
            let y100 = ht_t.iter().find(|t| t.text == "100%").ok_or("no 100%")?.y;
            let y0 = ht_t.iter().find(|t| t.text == "0%").ok_or("no 0%")?.y;
            let (plot_y, plot_h) = (y100 + 6.0, (y0 + 6.0) - (y100 + 6.0));
            let chart_top = plot_y - 26.0;
            let rst = ht_t.iter().find(|t| t.text == "重置").ok_or("no 重置")?;
            let rst_top = rst.y - 1.0;
            assert!(
                rst_top - chart_top >= 4.0,
                "rst_top gap={}",
                rst_top - chart_top
            );
            assert!(
                plot_y - (rst_top + 14.0) >= 4.0,
                "rst_bot gap={}",
                plot_y - (rst_top + 14.0)
            );
            let alert = ht_t
                .iter()
                .find(|t| t.text.contains("告警线"))
                .ok_or("no 告警线")?;
            let thresh_pct = st.m3.as_ref().map_or(10.0, |m| m.history.threshold_pct);
            let thresh_y = plot_y + plot_h * (1.0 - thresh_pct as f32 / 100.0);
            assert!(
                thresh_y - (alert.y + 14.0) >= 4.0,
                "alert gap={}",
                thresh_y - (alert.y + 14.0)
            );
            let ty = thresh_y.round().clamp(0.0, 679.0) as u32;
            let warn_px = (60..700u32)
                .filter(|&x| {
                    (ty.saturating_sub(1)..=(ty + 1).min(679)).any(|y| {
                        let p = &pm.data()[(y as usize * 760 + x as usize) * 4..];
                        p[0] > p[2].saturating_add(50)
                            && p[1] > p[2].saturating_add(20)
                            && p[0] > 120
                    })
                })
                .count();
            assert!(
                warn_px > 20,
                "dashed warning line missing at y={ty}: {warn_px}"
            );
        }
    }

    // Real render_prefs_page: "主题模式" vs "悬浮卡形态" right-edge alignment <= 1.0dp.
    let (mut pt, mut ph, mut pe) = (Vec::new(), Vec::new(), Vec::new());
    let mut st_bar = st.clone();
    st_bar.card_style = CardStyle::Bar;
    let _ = render_prefs_page(
        &mut pm.as_mut(),
        &mut pt,
        &mut ph,
        &mut pe,
        &cfg,
        &st_bar,
        16.0,
        78.0,
        680.0,
        78.0,
        640.0,
        1.0,
        &DARK_PALETTE,
    );
    let theme_r = ph
        .iter()
        .find(|r| matches!(&r.action, HitAction::SettingsSetTheme(s) if s == "dark"))
        .ok_or("missing theme dark hit")?;
    let style_r = ph
        .iter()
        .find(|r| matches!(r.action, HitAction::ToggleCardStyle))
        .ok_or("missing card style hit")?;
    assert!(
        ((theme_r.x + theme_r.w) - (style_r.x + style_r.w)).abs() <= 1.0,
        "prefs right edge drift: theme={} style={}",
        theme_r.x + theme_r.w,
        style_r.x + style_r.w
    );

    // Real stacked plans renderer (3 accounts at 384x244) + stacked_plan_row_geom contract.
    let renderer = SharedRenderer::new();
    let mut st_no_ag = st.clone();
    st_no_ag.agents.clear();
    let delta = hover_content_height_dp(&st, 328.0) - hover_content_height_dp(&st_no_ag, 328.0);
    assert!((delta - (24.0 + 12.0 - 6.0)).abs() <= 0.01);
    assert!(st.agents.iter().any(|a| a.phase != AgentPhase::Idle));

    let mut st3 = st.clone();
    st3.card_tab_mode = CardTabMode::Plans;
    st3.card_plan_mode = CardPlanMode::Stacked;
    while st3.accounts.len() < 3 {
        let mut a = st3.accounts[0].clone();
        a.id = format!("pad-{}", st3.accounts.len());
        a.name = format!("示例账号 {}", st3.accounts.len() + 1);
        st3.accounts.push(a);
    }
    let mut card_pm = Pixmap::new(384, 244).ok_or("card Pixmap::new")?;
    let (mut ct, mut cmask, mut row_hits) = (Vec::new(), 0u64, Vec::new());
    draw_card_body_centered(
        &mut card_pm.as_mut(),
        &mut ct,
        &mut cmask,
        &mut row_hits,
        &st3,
        &renderer,
        &DARK_PALETTE,
        true,
        384.0,
        244.0,
        1.0,
    );
    let plan_rows: Vec<_> = row_hits
        .iter()
        .filter(|(_, _, a)| matches!(a, CardHitAction::PlanRow(_)))
        .collect();
    assert_eq!(plan_rows.len(), 3, "expected 3 stacked plan rows");
    let last_row_bot = plan_rows.iter().map(|r| r.1).fold(0.0_f64, f64::max);
    let body_bot = 244.0 - 34.0;
    assert!(
        last_row_bot > 150.0 && body_bot - last_row_bot <= 16.0,
        "stacked plans bottom void={}",
        body_bot - last_row_bot
    );
    let (nx, nw, bar_opt, sx) = stacked_plan_row_geom(360.0, 12.0, 56.0);
    assert!(nw >= 110.0, "name_w={nw}");
    let (bx, bw) = bar_opt.ok_or("missing stacked plan bar")?;
    assert!(bw >= 36.0 && bx - (nx + nw) >= 4.0 && sx - (bx + bw) >= 4.0);
    p12_tests::assert_stacked_plans_4row_no_truncation(&st, &renderer)?;

    // Real HoverPreview top/bottom inner padding symmetry <= 2.0dp.
    {
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let mut hover = HoverPreviewSurface::new(true)?;
        let (hw, hh, hbgra) = hover.test_render_bgra(&st, 1.0, &renderer)?;
        let px_at = |x: u32, y: u32| -> [u8; 4] {
            let off = (y as usize * hw as usize + x as usize) * 4;
            [hbgra[off], hbgra[off + 1], hbgra[off + 2], hbgra[off + 3]]
        };
        let cx = hw / 2;
        let card_top = (0..hh)
            .find(|&y| px_at(cx, y)[3] == 255)
            .ok_or("no hover top")?;
        let card_bot = (0..hh)
            .rev()
            .find(|&y| px_at(cx, y)[3] == 255)
            .ok_or("no hover bot")?;
        let cy = (card_top + card_bot) / 2;
        let card_l = (0..hw)
            .find(|&x| px_at(x, cy)[3] == 255)
            .ok_or("no hover left")?;
        let card_r = (0..hw)
            .rev()
            .find(|&x| px_at(x, cy)[3] == 255)
            .ok_or("no hover right")?;
        let (bg_t, bg_b) = (px_at(cx, card_top + 2), px_at(cx, card_bot - 2));
        let span = (card_bot - card_top).saturating_sub(4).max(1) as f32;
        let (mut first_c, mut last_c): (Option<u32>, Option<u32>) = (None, None);
        for y in (card_top + 2)..(card_bot - 1) {
            let t = (y - (card_top + 2)) as f32 / span;
            let bg = [
                (f32::from(bg_t[0]) + (f32::from(bg_b[0]) - f32::from(bg_t[0])) * t).round() as u8,
                (f32::from(bg_t[1]) + (f32::from(bg_b[1]) - f32::from(bg_t[1])) * t).round() as u8,
                (f32::from(bg_t[2]) + (f32::from(bg_b[2]) - f32::from(bg_t[2])) * t).round() as u8,
            ];
            let has_ink = ((card_l + 12)..(card_r - 12)).any(|x| {
                let p = px_at(x, y);
                p[0].abs_diff(bg[0]) >= 6 || p[1].abs_diff(bg[1]) >= 6 || p[2].abs_diff(bg[2]) >= 6
            });
            if has_ink {
                first_c.get_or_insert(y);
                last_c = Some(y);
            }
        }
        let top_pad = first_c.ok_or("no hover content")? - (card_top + 1);
        let bot_pad = (card_bot - 1) - last_c.ok_or("no hover content")?;
        assert!(
            top_pad >= 8 && bot_pad >= 8 && (top_pad as i32 - bot_pad as i32).abs() <= 2,
            "hover pad asymmetry: top={top_pad} bot={bot_pad}"
        );
    }

    // Real TrayMenu summary pill bottom derived from rendered pixels.
    st.accounts.truncate(1);
    pm.fill(Color::TRANSPARENT);
    let (mut mt, mut mask) = (Vec::<TextRow>::new(), 0u64);
    let _ = draw_menu_summary_card(
        &mut pm.as_mut(),
        &mut mt,
        &mut mask,
        &st,
        &renderer,
        &DARK_PALETTE,
        true,
        6.0,
        6.0,
        250.0,
        1.0,
    );
    let pill_labels = ["全局危急", "危急", "全局偏低", "偏低", "正常", "未配置"];
    let pill_row = mt
        .iter()
        .find(|r| pill_labels.contains(&r.0.as_str()))
        .ok_or("missing tray status pill text")?;
    let pill_x = (pill_row.1 + pill_row.3 * 0.5).round() as u32;
    let hud = hex_rgb(DARK_PALETTE.hud_slot)?;
    let pill_bot = (6..60u32)
        .filter(|&y| {
            let p = pm.data()[(y as usize * 760 + pill_x as usize) * 4..][..4].to_vec();
            p[3] > 200
                && p[0]
                    .abs_diff(hud.0)
                    .max(p[1].abs_diff(hud.1))
                    .max(p[2].abs_diff(hud.2))
                    >= 6
        })
        .max()
        .ok_or("missing tray pill fill pixels")? as f32
        + 1.0;
    let pct_top = mt
        .iter()
        .find(|r| r.0.ends_with('%'))
        .map(|r| r.2)
        .ok_or("missing tray pct")?;
    assert!(
        pill_bot > 18.0 && pct_top - pill_bot >= 4.0,
        "tray summary gap={} (pill_bot={pill_bot} pct_top={pct_top})",
        pct_top - pill_bot
    );
    Ok(())
}

#[test]
fn gate_r10_4_icon_and_brand_gates() -> Result<(), String> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
    for rel in [
        "assets/brand/app_icon_master.svg",
        "assets/brand/app_icon_optical_16.svg",
        "rust/crates/tpm-win/src/render/app_icon.rs",
    ] {
        let s = fs::read_to_string(root.join(rel)).map_err(|e| e.to_string())?;
        let low = s.to_ascii_lowercase();
        assert!(
            !low.contains("#7e8799") && !low.contains("fedropshadow"),
            "{rel}"
        );
        if rel.ends_with(".svg") {
            assert!(
                !low.contains("stroke=")
                    && !low.contains("radialgradient")
                    && !low.contains("<filter")
                    && !low.contains("<mask")
                    && !low.contains("<clippath"),
                "{rel}"
            );
        }
    }
    let gen_src =
        fs::read_to_string(root.join("scripts/generate_app_icon.py")).map_err(|e| e.to_string())?;
    assert!(
        !gen_src.contains("make_brand_icon") && !gen_src.contains("site\" / \"public"),
        "generate_app_icon.py must not write site/public or use legacy fallback"
    );
    for rel in ["assets/app.png", "assets/brand/app_icon_1024.png"] {
        let (w, h, rgba) = decode_png_rgba(&root.join(rel))?;
        let m = opaque_margin_pct(w, h, &rgba);
        assert!((7.5..=9.5).contains(&m), "{rel} margin={m:.2}%");
        assert_eq!(rgba[3], 0, "{rel} corner alpha");
    }
    for sz in [16u32, 24, 64] {
        let mut pm = Pixmap::new(sz, sz).ok_or("Pixmap::new")?;
        draw_app_icon(&mut pm.as_mut(), 0.0, 0.0, sz as f32, AppIconStatus::Ok);
        let m = opaque_margin_pct(sz, sz, pm.data());
        let expected = if sz <= 26 { 3.5..=9.0 } else { 7.5..=9.5 };
        assert!(expected.contains(&m), "sz={sz} margin={m:.2}%");
    }
    let (dark_bg, light_bg) = (hex_rgb(SIDEBAR_DARK_BG)?, hex_rgb(SIDEBAR_LIGHT_BG)?);
    assert!(cr(hex_rgb("#2080C9")?, light_bg) >= 3.5);
    assert!(cr(hex_rgb("#2080C9")?, dark_bg) >= 3.5);
    assert!(cr(hex_rgb("#14161B")?, light_bg) >= 15.0);
    assert!(cr(hex_rgb("#F4F6FA")?, dark_bg) >= 15.0);
    for (variant, bg) in [
        (AppIconVariant::ClearLight, light_bg),
        (AppIconVariant::Deep, dark_bg),
    ] {
        let mut pm = Pixmap::new(64, 64).ok_or("borderless Pixmap::new")?;
        pm.fill(Color::from_rgba8(bg.0, bg.1, bg.2, 255));
        draw_app_icon_variant(&mut pm.as_mut(), 0.0, 0.0, 64.0, variant);
        let rgb_at = |x: usize, y: usize| {
            let p = &pm.data()[(y * 64 + x) * 4..];
            (p[0], p[1], p[2])
        };
        assert_eq!(rgb_at(32, 2), bg, "unexpected halo outside squircle");
        assert_ne!(rgb_at(32, 8), bg, "missing squircle top dome");
    }
    let mut mono = Pixmap::new(16, 16).ok_or("mono Pixmap::new")?;
    draw_tray_mono_t(&mut mono.as_mut(), 0.0, 0.0, 16.0, true);
    let mpx = mono.pixel(8, 8).ok_or("mono center")?;
    assert_eq!((mpx.red(), mpx.green(), mpx.blue()), (0xF4, 0xF6, 0xFA));

    let pool = BrandIconPool::global();
    for id in [
        "openclaw",
        "qoder",
        "qwen",
        "trae",
        "codex",
        "gemini_cli",
        "kiro",
    ] {
        assert!(DARK_PAIR_IDS.contains(&id), "missing dark pair for {id}");
    }
    for id in [
        "openclaw",
        "qoder",
        "qwen",
        "trae",
        "codex",
        "gemini_cli",
        "kiro",
        "volcengine",
    ] {
        for (is_dark, bgs) in [
            (false, ["#FFFFFF", "#F2F2F5"]),
            (true, ["#18191D", "#25262B"]),
        ] {
            for bg_hex in bgs {
                let bg = hex_rgb(bg_hex)?;
                let mut pm = Pixmap::new(20, 20).ok_or("Pixmap::new")?;
                pm.fill(Color::from_rgba8(bg.0, bg.1, bg.2, 255));
                assert!(pool.draw_into_shaped(
                    &mut pm.as_mut(),
                    id,
                    is_dark,
                    id == "openclaw",
                    0.0,
                    0.0,
                    20.0
                ));
                let peak = pm
                    .pixels()
                    .iter()
                    .map(|p| cr((p.red(), p.green(), p.blue()), bg))
                    .fold(1.0_f64, f64::max);
                assert!(peak >= 3.0, "{id} dark={is_dark} {bg_hex} CR={peak:.2}");
            }
        }
    }
    for sz in [10.0_f32, 12.0, 14.0, 16.0, 18.0, 24.0, 32.0, 48.0] {
        assert!((optical_stroke_w(sz) - (sz * 0.085).clamp(1.1, 2.4)).abs() < 1e-6);
    }
    Ok(())
}
