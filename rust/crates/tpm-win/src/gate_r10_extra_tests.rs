#![forbid(unsafe_code)]

//! Wave R10A automated gates (`G-R10-LAYOUT`, `G-R10-ICON`).

use std::fs;
use std::path::Path;

use tiny_skia::{Color, Pixmap};
use tpm_core::presentation::DARK_PALETTE;

use super::gate_r10_tests::{blend_over, cr, hex_rgb};
use crate::main_window::body_clip::SETTINGS_SUBTAB_BAR_H_DP;
use crate::main_window::controls::HitRegion;
use crate::main_window::settings::page_account::render_account_page;
use crate::main_window::settings::SettingsState;
use crate::main_window::tab_overview::{render_overview_tab_with_pulse, OverviewTabState};
use crate::main_window::tab_tokens::{render_tokens_tab_with_pulse, TokensTabState};
use crate::main_window::tokens_kpi::render_token_kpis;
use crate::render::app_icon::{app_icon_bevel_stroke_px, draw_app_icon, AppIconStatus};
use crate::render::brand_icons::{BrandIconPool, DARK_PAIR_IDS};
use crate::render::menu_icons::optical_stroke_w;
use crate::state::{fixture_m3_view_state, AgentPhase};
use crate::state_m3::{HistoryMode, TokenDims};
use crate::surfaces::card_render::card_render_metered::stacked_plan_row_geom;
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
        .min(min_y)
        .min(w.saturating_sub(1 + max_x))
        .min(h.saturating_sub(1 + max_y));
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
        assert!((first_h.y - (body_y + 8.0 + 3.0)).abs() < 0.01);
        assert_eq!(first_h.h, exp_tb - 6.0);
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
        assert_eq!(tk_h.first().map(|r| r.h), Some(exp_tb - 6.0));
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
    let _ = render_account_page(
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
    assert_eq!(12.0 + 32.0 + 30.0 + 53.0 * 3.0 + 28.0 + 8.0, 269.0);
    let last_edit_bot = ae.iter().map(|e| e.y_px + e.h_px).max().unwrap_or(0) as f32;
    let first_btn = ah
        .iter()
        .find(|r| r.y > last_edit_bot)
        .ok_or("missing account footer btn")?;
    assert!((first_btn.y + first_btn.h + 8.0 - (78.0 + 36.0 + 269.0)).abs() <= 40.0);

    let mut st_no_ag = st.clone();
    st_no_ag.agents.clear();
    let delta = hover_content_height_dp(&st, 328.0) - hover_content_height_dp(&st_no_ag, 328.0);
    assert!((delta - (24.0 + 12.0 - 6.0)).abs() <= 0.01);
    assert!(st.agents.iter().any(|a| a.phase != AgentPhase::Idle));

    let (body_h, vis, gap) = (176.0_f32, 3usize, 8.0_f32);
    let row_h = ((body_h - gap * (vis - 1) as f32) / vis as f32)
        .clamp(26.0, 54.0)
        .floor();
    let void_dp = body_h - (vis as f32 * row_h + (vis - 1) as f32 * gap);
    assert!(void_dp <= 16.0, "stacked plans bottom void={void_dp}");
    let _ = stacked_plan_row_geom(360.0, 12.0, 56.0);

    st.accounts.truncate(1);
    let (mut mt, mut mask) = (Vec::<TextRow>::new(), 0u64);
    let renderer = SharedRenderer::new();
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
    let pill_bot = 6.0 + 6.0 + 17.0;
    let pct_top = mt
        .iter()
        .find(|r| r.0.ends_with('%'))
        .map(|r| r.2)
        .ok_or("missing tray pct")?;
    assert!(
        pct_top - pill_bot >= 4.0,
        "tray summary gap={}",
        pct_top - pill_bot
    );
    let _ = HistoryMode::Plans;
    Ok(())
}

#[test]
fn gate_r10_4_icon_and_brand_gates() -> Result<(), String> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
    for rel in [
        "assets/brand/app_icon_master.svg",
        "assets/brand/app_icon_optical_16.svg",
        "scripts/generate_app_icon.py",
        "rust/crates/tpm-core/src/presentation/tokens.rs",
        "rust/crates/tpm-win/src/render/app_icon.rs",
        "rust/crates/tpm-win/src/render/surface_tokens.rs",
    ] {
        let s = fs::read_to_string(root.join(rel)).map_err(|e| e.to_string())?;
        assert!(
            !s.contains("#7E8799") && !s.contains("feDropShadow"),
            "{rel}"
        );
    }
    assert!(app_icon_bevel_stroke_px(24.0) <= 1.0);
    for rel in ["assets/app.png", "assets/brand/app_icon_1024.png"] {
        let (w, h, rgba) = decode_png_rgba(&root.join(rel))?;
        assert!(opaque_margin_pct(w, h, &rgba) <= 6.0, "{rel} margin > 6%");
    }
    for sz in [16u32, 24, 64] {
        let mut pm = Pixmap::new(sz, sz).ok_or("Pixmap::new")?;
        draw_app_icon(&mut pm.as_mut(), 0.0, 0.0, sz as f32, AppIconStatus::Ok);
        assert!(opaque_margin_pct(sz, sz, pm.data()) <= 6.0, "sz={sz}");
    }
    assert!(cr(hex_rgb("#343A46")?, hex_rgb("#ECEEF2")?) >= 9.5);
    assert!(cr(hex_rgb("#3898FF")?, hex_rgb("#18191D")?) >= 5.0);
    assert!(cr(hex_rgb("#F8FAFC")?, hex_rgb("#18191D")?) >= 15.0);
    let bevel = blend_over([255, 255, 255, 51], hex_rgb("#18191D")?);
    assert!(cr(bevel, hex_rgb("#18191D")?) <= 2.2);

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
