#![forbid(unsafe_code)]

//! Wave H3 Stage 2 (`C2`) regression tests covering `HIG-31/33/42..45`,
//! `P3-WIN-02`, `DC-1`, `DC-5`, and `D4-P2-09`.

use std::fs;
use std::path::PathBuf;

use tiny_skia::Pixmap;

use crate::main_window::bento_overview_hero::render_bento_hero;
use crate::main_window::bento_plan_card::{bento_plan_card_height, render_bento_plan_card};
use crate::main_window::controls::{HitAction, TextBufItem};
use crate::main_window::settings::SettingsState;
use crate::main_window::tab_overview::{render_overview_tab_with_pulse, OverviewTabState};
use crate::render::brand_icons::BrandIconPool;
use crate::render::palette_presets::{
    resolve_palette_preset, resolve_sidebar_tokens, PaletteFrameGuard,
};
use crate::state::{fixture_m3_view_state, PlanAccountView, WindowQuotaView};
use crate::state_dashboard::PaletteId;
use crate::surfaces::card::card_anim::{HOVER_IN_S, HOVER_OUT_S};

fn tmp_dir(tag: &str) -> PathBuf {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let d = std::env::temp_dir().join(format!("tpm-h3-c2-{tag}-{nanos}"));
    let _ = fs::create_dir_all(&d);
    d
}

#[test]
fn hig31_33_45_palettes_status_ok_and_sidebar_accent_locked() {
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Hc).well_inset,
        "#E2E4EB"
    );
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Hc).field,
        "#E2E4EB"
    );
    for id in [
        PaletteId::Blue,
        PaletteId::Graphite,
        PaletteId::Indigo,
        PaletteId::Teal,
        PaletteId::Warm,
    ] {
        let l = resolve_palette_preset(false, id);
        let d = resolve_palette_preset(true, id);
        assert_eq!((l.status_ok_text, l.status_ok_tint), ("#166534", "#ECFDF5"));
        assert_eq!((d.status_ok_text, d.status_ok_tint), ("#6EE79C", "#183B28"));
    }
    let hc_d = resolve_palette_preset(true, PaletteId::Hc);
    assert_eq!(
        (hc_d.status_ok_text, hc_d.status_ok_tint),
        ("#7EEFA6", "#183E2B")
    );
    let sb = resolve_sidebar_tokens(false, PaletteId::Blue);
    assert_eq!(sb.indicator, [0x00, 0x60, 0xD1, 255]);
    assert_eq!(sb.active_icon, [0x00, 0x60, 0xD1, 255]);
    assert!((HOVER_IN_S - 0.090).abs() < 1e-5);
    assert!((HOVER_OUT_S - 0.140).abs() < 1e-5);
}

#[test]
fn p3_win_02_critical_5pct_footer_prioritizes_low_headroom_over_reset_label() -> Result<(), String>
{
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let vs = fixture_m3_view_state(true);
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let ov = OverviewTabState::default();
    let acc = PlanAccountView {
        id: "crit-1".to_string(),
        name: "Bailian Coding".to_string(),
        brand_id: "bailian".to_string(),
        tone: "warning".to_string(),
        windows: vec![WindowQuotaView {
            label: "5h".to_string(),
            used_percent: 95.0,
            threshold_percent: 90.0,
            tone: "warning".to_string(),
            reset_label: "42m".to_string(),
            risk: "余量偏紧".to_string(),
            quota: None,
            used: None,
            burn_rate_pct_per_hour: None,
            eta_seconds: None,
            time_progress: None,
        }],
        last_error: None,
        is_stale: false,
        stale_hint: None,
        updated_hint: None,
        plan_name: Some("Coding Plan".to_string()),
        plan_tier: Some("Plus".to_string()),
        plan_tier_source: None,
    };
    let h = bento_plan_card_height(&acc);
    let mut pm = Pixmap::new(420, (h + 20.0) as u32).ok_or("pm")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    render_bento_plan_card(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &vs,
        &ov,
        BrandIconPool::global(),
        &acc,
        0,
        true,
        PaletteId::Blue,
        12.0,
        12.0,
        360.0,
        h,
        1.0,
        pal,
    );
    assert!(texts.iter().any(|t| t.text.contains("余量偏紧")));
    Ok(())
}

#[test]
fn hig43_44_narrow_sort_visible_and_empty_hero_hides_timeline() -> Result<(), String> {
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let pal = resolve_palette_preset(false, PaletteId::Blue);
    let mut pm = Pixmap::new(400, 120).ok_or("pm")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let ov = OverviewTabState::default();
    let vs = fixture_m3_view_state(false);
    let _ = render_overview_tab_with_pulse(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &vs,
        &ov,
        BrandIconPool::global(),
        12.0,
        12.0,
        300.0,
        120.0,
        0.0,
        1.0,
        pal,
        0.0,
    );
    assert!(hits
        .iter()
        .any(|h| h.action == HitAction::ToggleOverviewSort));

    let mut empty = (*fixture_m3_view_state(false)).clone();
    empty.accounts.clear();
    let mut pm2 = Pixmap::new(960, 260).ok_or("pm2")?;
    let (mut t2, mut h2) = (Vec::<TextBufItem>::new(), Vec::new());
    let _ = render_bento_hero(
        &mut pm2.as_mut(),
        &mut t2,
        &mut h2,
        &empty,
        false,
        PaletteId::Blue,
        12.0,
        12.0,
        900.0,
        1.0,
        pal,
    );
    assert!(!h2
        .iter()
        .any(|h| matches!(h.action, HitAction::DrillDownPlanHistory(_))));
    Ok(())
}

#[test]
fn d4_p2_09_explicit_empty_enabled_agents_survives_hydrate() -> Result<(), String> {
    let dir = tmp_dir("agents-empty");
    fs::write(
        dir.join("agents.json"),
        r#"{"schema_version":1,"agents":{"catalog_version":3,"enabled":true,"enabled_agents":[],"custom_agents":[{"agent_id":"custom:my-bot","label":"MyBot","pattern":"mybot"}]}}"#,
    )
    .map_err(|e| e.to_string())?;
    let mut st = SettingsState::default();
    st.hydrate_from_data_dir(&dir);
    assert!(st.enabled_agents.is_empty());
    assert_eq!(st.agent_custom_keywords, "mybot");
    let _ = fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn c_win_03b_heatmap_tooltip_anchor_zero_overlap_2_and_3_lines() -> Result<(), String> {
    use crate::main_window::bento_heatmap::{
        heatmap_tooltip_anchor_above, heatmap_tooltip_anchor_for_cell, HEATMAP_CARD_H_DP,
        HEATMAP_RIGHT_COL_OFFSET_DP,
    };
    use crate::main_window::chrome::layout_hover_tooltip;

    let (gx, header_bottom) = (228.0_f32, 770.0_f32);
    let two_lines = vec![
        "2026-12-29".to_string(),
        "Token 24.39M · 花费 ¥18.64".to_string(),
    ];
    let three_lines = vec![
        "2026-12-29".to_string(),
        "Token 24.39M".to_string(),
        "请求数 256 次".to_string(),
    ];
    let check = |lines: &[String], ax: f32, ay: f32, win_w: f32, win_h: f32, hb: f32| {
        let spec = layout_hover_tooltip(lines, ax, ay, win_w, win_h)
            .ok_or_else(|| "tooltip layout none".to_string())?;
        let [tx, ty, tw, th] = spec.rect;
        // Zero overlap with attribution summary line, heatmap header [hb-34..hb], and 12x7 grid [hb+14..hb+102].
        assert!(
            ty >= hb + 104.0,
            "tooltip top {ty} overlaps grid/header/summary (hb={hb}): {:?}",
            spec.rect
        );
        // Inside heatmap card bottom with >= 6dp clearance (hb + HEATMAP_CARD_H_DP - 6.0).
        assert!(
            ty + th <= hb + HEATMAP_CARD_H_DP - 6.0,
            "tooltip bottom {} lacks 6dp margin in card {} (hb={hb}): {:?}",
            ty + th,
            HEATMAP_CARD_H_DP,
            spec.rect
        );
        // Horizontal bounds: >= 6dp left of right-hand legend/summary column (rx = gx + 183.0).
        assert!(tx >= gx, "tooltip left {tx} < gx {gx}");
        assert!(
            tx + tw <= gx + HEATMAP_RIGHT_COL_OFFSET_DP - 6.0,
            "tooltip right {} lacks 6dp margin left of right col {}: {:?}",
            tx + tw,
            gx + HEATMAP_RIGHT_COL_OFFSET_DP,
            spec.rect
        );
        Ok::<(), String>(())
    };
    for lines in [&two_lines, &three_lines] {
        let (ax0, ay0) = heatmap_tooltip_anchor_above(gx, header_bottom);
        check(lines, ax0, ay0, 960.0, 1080.0, header_bottom)?;
        for col in [0usize, 5, 11] {
            let (ax, ay) = heatmap_tooltip_anchor_for_cell(gx, header_bottom, col * 7, lines);
            check(lines, ax, ay, 960.0, 1080.0, header_bottom)?;
        }
    }
    // Compatibility with r11_snapshot_tests.rs 920x760 viewport (scroll_y applied so hb = 572.0).
    let (ax_r11, ay_r11) = heatmap_tooltip_anchor_above(88.0, 572.0);
    let r11_spec = layout_hover_tooltip(&two_lines, ax_r11, ay_r11, 920.0, 760.0)
        .ok_or_else(|| "r11 tooltip none".to_string())?;
    assert!(r11_spec.rect[1] >= 572.0 + 104.0 && r11_spec.rect[1] + r11_spec.rect[3] <= 736.0);
    Ok(())
}

#[test]
fn w_h3_p3_01_ak_sk_banner_never_splits_mid_token() {
    use crate::main_window::settings::page_hookup_banners::account_key_pool_hint;
    use crate::main_window::settings::wrap_zh_lines_dp;

    for provider in ["volcengine", "bailian"] {
        let st = SettingsState {
            acc_provider: provider.to_string(),
            ..SettingsState::default()
        };
        let hint = account_key_pool_hint(&st);
        assert!(hint.contains("AK/SK"));
        for w in [480.0_f32, 560.0, 620.0, 660.0, 700.0] {
            let lines = wrap_zh_lines_dp(&hint, w, 11.0);
            for line in &lines {
                assert!(
                    !line.ends_with("AK"),
                    "provider={provider} w={w} split AK across lines: {lines:?}"
                );
                assert!(
                    !line.starts_with("/SK"),
                    "provider={provider} w={w} orphaned /SK: {lines:?}"
                );
            }
        }
    }
}

fn hex_rgb_u8(hex: &str) -> Result<(u8, u8, u8), String> {
    let h = hex.strip_prefix('#').unwrap_or(hex);
    if h.len() != 6 {
        return Err(format!("invalid hex: {hex}"));
    }
    let parse = |s: &str| u8::from_str_radix(s, 16).map_err(|e| e.to_string());
    Ok((parse(&h[0..2])?, parse(&h[2..4])?, parse(&h[4..6])?))
}

fn wcag_ratio(fg: &str, bg: &str) -> Result<f64, String> {
    let lum = |hex: &str| -> Result<f64, String> {
        let (r, g, b) = hex_rgb_u8(hex)?;
        let ch = |v: u8| {
            let s = v as f64 / 255.0;
            if s <= 0.03928 {
                s / 12.92
            } else {
                ((s + 0.055) / 1.055).powf(2.4)
            }
        };
        Ok(0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b))
    };
    let (l1, l2) = (lum(fg)?, lum(bg)?);
    Ok((l1.max(l2) + 0.05) / (l1.min(l2) + 0.05))
}

#[test]
fn f08_desktop_card_unconfigured_hover_and_hc_light_subcontainer_invariants() -> Result<(), String>
{
    use crate::surfaces::card::DesktopCardSurface;
    use crate::surfaces::card_render::CardHitAction;
    use crate::surfaces::SharedRenderer;

    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    let renderer = SharedRenderer::new();
    let mut card = DesktopCardSurface::new(80, 80, 340, 148, false, true)?;
    let mut empty = (*crate::state::fixture_view_state(false, false)).clone();
    empty.accounts.clear();
    empty.agents.clear();
    card.show(&empty, &renderer)?;
    card.on_dpi_changed(96, &empty, &renderer);
    card.on_size(340, 148, &empty, &renderer);
    assert!(card.backing_allocated());
    let g = crate::surfaces::card_chrome::card_chrome_layout(340.0, 148.0, 1.0);
    assert!(card.set_hover(g.dot_cx.round() as i32, 14) && card.clear_hover());
    assert_eq!(card.hit_test(60, 136), CardHitAction::None);
    card.hide();

    let hc_l = resolve_palette_preset(false, PaletteId::Hc);
    assert_eq!(hc_l.well_inset, "#E2E4EB");
    assert_eq!(hc_l.card, "#FFFFFF");
    assert!(wcag_ratio(hc_l.border, hc_l.card)? >= 4.5);
    assert!(wcag_ratio(hc_l.text, hc_l.well_inset)? >= 7.0);
    Ok(())
}

#[test]
fn h4a_c4a_r01_r02_f09_f10_regressions() -> Result<(), String> {
    use crate::main_window::bento_heatmap::HEATMAP_BEFORE_NOTE;
    use crate::main_window::settings::page_account::render_account_page;
    use crate::render::palette_presets::resolve_token_trend_colors;

    assert_eq!(HEATMAP_BEFORE_NOTE, "早于数据起始日的格子以虚线占位");
    for is_dark in [false, true] {
        for id in PaletteId::ALL {
            let p = resolve_palette_preset(is_dark, id);
            let cols = resolve_token_trend_colors(is_dark, id);
            assert_ne!(cols[0], cols[1], "{is_dark}/{id:?}");
            assert_ne!(cols[1], cols[2], "{is_dark}/{id:?}");
            assert_ne!(cols[0], cols[2], "{is_dark}/{id:?}");
            let min_r = if id == PaletteId::Hc { 4.5 } else { 3.0 };
            for (ci, c) in cols.iter().enumerate() {
                let r = wcag_ratio(c, p.card)?;
                assert!(
                    r >= min_r,
                    "{is_dark}/{id:?} trend[{ci}]({c}) vs {} = {r:.2} < {min_r}",
                    p.card
                );
            }
        }
    }

    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let mut st = SettingsState {
        acc_provider: "volcengine".to_string(),
        ..SettingsState::default()
    };
    st.expanded_sections.insert("account:advanced".to_string());
    let mut pm = Pixmap::new(640, 1200).ok_or("pm")?;
    let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
    let _ = render_account_page(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &mut edits,
        &st,
        None,
        true,
        20.0,
        20.0,
        560.0,
        0.0,
        1200.0,
        1.0,
        pal,
    );
    let gx = 42.0_f32;
    let url_edit = edits
        .iter()
        .find(|e| e.placeholder.starts_with("https://"))
        .ok_or("url placeholder missing")?;
    assert_eq!(url_edit.placeholder, "https://…");
    let first_scope = hits
        .iter()
        .find(|h| matches!(h.action, HitAction::SettingsSelectAccountScope(_)))
        .ok_or("scope hit missing")?;
    assert!(
        first_scope.x >= gx + 50.0,
        "scope segmented bar x={} too close to label gx={gx}",
        first_scope.x
    );
    Ok(())
}
