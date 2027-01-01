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
        assert_eq!((d.status_ok_text, d.status_ok_tint), ("#6EE79C", "#14291E"));
    }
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
            reset_label: "00:42 后重置".to_string(),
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
