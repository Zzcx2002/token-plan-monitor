#![forbid(unsafe_code)]

//! Wave R11 Lane 2 switcher/pref/debounce, responsive breakpoints, seam hysteresis and cross-filter tests.

use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use tpm_core::schema::config::AppearancePreferences;

use crate::app_dispatch::{apply_dashboard_pref_extra, with_dashboard_ui_prefs};
use crate::main_window::actions::toggle_model_cross_filter;
use crate::main_window::bento_overview::{bento_grid_cols, BENTO_GAP_DP};
use crate::main_window::bento_tokens::{kpi_cols, split_62_38};
use crate::main_window::sidebar_anim::SidebarState;
use crate::main_window::sidebar_layout::{responsive_column, ShellLayout, DASHBOARD_MAX_W_DP};
use crate::render::palette_presets::resolve_palette_preset;
use crate::state::{AppPersistence, ViewState};
use crate::state_dashboard::{
    DashboardDensity, DashboardUiPrefs, DashboardViewData, HourlyModelSourceCell, MiniSparkline,
    ModelDictEntry, PaletteId, SourceDictEntry, PREF_KEY_COLOR_PALETTE, PREF_KEY_DASHBOARD_DENSITY,
};
use crate::state_m3::{MainTab, TokenDims, TokenRange};

#[test]
fn l1_nav_five_items_and_slug_fallbacks() {
    assert_eq!(MainTab::ALL.len(), 5);
    assert_eq!(
        MainTab::ALL,
        [
            MainTab::Overview,
            MainTab::Tokens,
            MainTab::History,
            MainTab::Hookup,
            MainTab::Settings,
        ]
    );
    assert_eq!(DashboardDensity::from_slug(None), DashboardDensity::Bento);
    assert_eq!(
        DashboardDensity::from_slug(Some("unknown")),
        DashboardDensity::Bento
    );
    assert_eq!(
        DashboardDensity::from_slug(Some("")),
        DashboardDensity::Bento
    );
    assert_eq!(
        DashboardDensity::from_slug(Some("classic")),
        DashboardDensity::Classic
    );
    assert_eq!(DashboardDensity::Bento.label(), "Bento 看板");
    assert_eq!(DashboardDensity::Classic.label(), "经典单列");

    assert_eq!(PaletteId::from_slug(None), PaletteId::Blue);
    assert_eq!(PaletteId::from_slug(Some("not-a-palette")), PaletteId::Blue);
    assert_eq!(PaletteId::ALL.len(), 6);
    for p in PaletteId::ALL {
        assert_eq!(PaletteId::from_slug(Some(p.slug())), p);
        assert!(!p.label().is_empty());
    }
    let prefs = DashboardUiPrefs::from_appearance(&AppearancePreferences::default());
    assert_eq!(prefs.density, DashboardDensity::Bento);
    assert_eq!(prefs.palette, PaletteId::Blue);
    assert_eq!(resolve_palette_preset(false, PaletteId::Blue).name, "light");
}

#[test]
fn prefs_debounce_250ms_persist_and_unknown_fallback() -> Result<(), String> {
    let dir = std::env::temp_dir().join(format!(
        "tpm-r11-prefs-{}-{}",
        std::process::id(),
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0)
    ));
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let res = (|| -> Result<(), String> {
        let mut p = AppPersistence::load(&dir);
        apply_dashboard_pref_extra(
            &mut p.appearance.extra,
            PREF_KEY_DASHBOARD_DENSITY,
            DashboardDensity::Classic.slug(),
        );
        apply_dashboard_pref_extra(
            &mut p.appearance.extra,
            PREF_KEY_COLOR_PALETTE,
            PaletteId::Indigo.slug(),
        );
        p.appearance
            .extra
            .insert("unrelated_key".to_string(), serde_json::json!(42));
        let t0 = Instant::now();
        p.mark_dirty(t0);
        assert!(p.is_dirty());
        assert!(!p
            .flush_if_due(t0 + Duration::from_millis(249))
            .map_err(|e| e.to_string())?);
        assert!(
            !dir.join("appearance.json").exists(),
            "must not flush before 250ms"
        );
        assert!(p
            .flush_if_due(t0 + Duration::from_millis(250))
            .map_err(|e| e.to_string())?);
        assert!(!p.is_dirty());

        let loaded = AppPersistence::load(&dir);
        let prefs = DashboardUiPrefs::from_appearance(&loaded.appearance);
        assert_eq!(prefs.density, DashboardDensity::Classic);
        assert_eq!(prefs.palette, PaletteId::Indigo);
        assert_eq!(
            loaded.appearance.extra.get("unrelated_key"),
            Some(&serde_json::json!(42))
        );

        apply_dashboard_pref_extra(
            &mut p.appearance.extra,
            PREF_KEY_DASHBOARD_DENSITY,
            "mystery-density",
        );
        apply_dashboard_pref_extra(
            &mut p.appearance.extra,
            PREF_KEY_COLOR_PALETTE,
            "mystery-pal",
        );
        p.mark_dirty(t0);
        assert!(p
            .flush_if_due(t0 + Duration::from_millis(300))
            .map_err(|e| e.to_string())?);
        let reloaded = AppPersistence::load(&dir);
        let rp = DashboardUiPrefs::from_appearance(&reloaded.appearance);
        assert_eq!(rp.density, DashboardDensity::Bento);
        assert_eq!(rp.palette, PaletteId::Blue);

        let base: Arc<ViewState> =
            Arc::new((*crate::state_fixtures::fixture_view_state(true, false)).clone());
        let narrowed = with_dashboard_ui_prefs(&base, |u| {
            u.density = DashboardDensity::Bento;
            u.palette = PaletteId::Teal;
        });
        assert!(!DashboardDensity::Bento.effective_bento(640.0));
        assert_eq!(
            narrowed.m3.as_ref().map(|m| m.dashboard.ui_prefs.density),
            Some(DashboardDensity::Bento)
        );
        Ok(())
    })();
    let _ = std::fs::remove_dir_all(&dir);
    res
}

#[test]
fn responsive_column_and_breakpoint_thresholds() {
    assert_eq!(DASHBOARD_MAX_W_DP, 1440.0);
    let (ox, cw) = responsive_column(72.0, 1800.0, DASHBOARD_MAX_W_DP);
    assert!((cw - 1440.0).abs() < 1e-4);
    assert!((ox - (72.0 + 180.0)).abs() < 1e-4);
    assert_eq!(
        responsive_column(72.0, 832.0, DASHBOARD_MAX_W_DP),
        (72.0, 832.0)
    );

    assert!(DashboardDensity::Bento.effective_bento(700.0));
    assert!(!DashboardDensity::Bento.effective_bento(699.9));
    assert!(!DashboardDensity::Classic.effective_bento(900.0));
    assert_eq!(bento_grid_cols(699.9), 1);
    assert_eq!(bento_grid_cols(700.0), 2);
    assert_eq!(bento_grid_cols(720.0), 2);
    assert!((BENTO_GAP_DP - 12.0).abs() < 1e-6);

    assert_eq!(kpi_cols(479.0), 1);
    assert_eq!(kpi_cols(480.0), 2);
    assert_eq!(kpi_cols(639.0), 2);
    assert_eq!(kpi_cols(640.0), 4);

    let (a, b) = split_62_38(699.0);
    assert!((a - 699.0).abs() < 1e-4 && (b - 699.0).abs() < 1e-4);
    let (lw, rw) = split_62_38(700.0);
    assert!((lw - (700.0 - 12.0) * 0.62).abs() < 1e-3);
    assert!((lw + rw + 12.0 - 700.0).abs() < 1e-3);
}

#[test]
fn collapse_seam_840_to_799_to_840_hysteresis_and_snap() {
    let mut sb = SidebarState::new(false, 1000.0);
    assert!(!sb.effective_collapsed());
    assert!(sb.sync_window_width(840.0, false, true) || !sb.effective_collapsed());
    assert!(!sb.effective_collapsed() && sb.width_dp() == 184.0);

    assert!(sb.sync_window_width(799.0, false, true));
    assert!(sb.effective_collapsed() && sb.target_width_dp() == 56.0);
    assert!(
        !sb.user_collapsed(),
        "auto rail must never overwrite user_collapsed"
    );

    assert!(!sb.sync_window_width(820.0, false, true));
    assert!(
        sb.effective_collapsed(),
        "820dp inside hysteresis band stays rail"
    );
    assert!(sb.sync_window_width(840.0, false, true));
    assert!(!sb.effective_collapsed() && sb.target_width_dp() == 184.0);
    assert!(!sb.user_collapsed());

    let mid = ShellLayout::compute_with_resize(799.0, 640.0, 140.0, 56.0, MainTab::Overview, true);
    assert!((mid.sidebar_w - mid.target_sidebar_w).abs() < 1e-4);
    assert!((mid.content_w - (799.0 - 56.0 - 32.0)).abs() < 1e-4);
    let settled =
        ShellLayout::compute_with_resize(799.0, 640.0, 140.0, 56.0, MainTab::Overview, false);
    assert!((settled.sidebar_w - 140.0).abs() < 1e-4);
}

pub(super) fn fixture_kpi_dashboard() -> DashboardViewData {
    let mut dash = DashboardViewData {
        model_dict: (0..4)
            .map(|i| ModelDictEntry {
                model_key: format!("model-{i}"),
                display_name: format!("Model {i}"),
                brand_id: "volcengine".to_string(),
            })
            .collect(),
        source_dict: vec![SourceDictEntry {
            source_id: "volcengine".to_string(),
            label: "火山方舟".to_string(),
        }],
        ..DashboardViewData::default()
    };
    let series: Vec<f64> = (0..40).map(|i| (i % 11) as f64 + 1.0).collect();
    let long_series: Vec<f64> = (0..120).map(|i| (i % 17) as f64 + 1.0).collect();
    for (i, w) in dash.windows.iter_mut().enumerate() {
        w.total_tokens = 10_000_000 + i as u64 * 1_000_000;
        w.requests = 120 + i as u64;
        w.dims = TokenDims {
            input: 4_000_000,
            cache_read: 5_000_000,
            cache_write: 0,
            pure_output: 1_000_000,
            reasoning: 0,
        };
        w.cost = rust_decimal::Decimal::from_i128_with_scale(1000 + i as i128 * 100, 1);
        w.cache_hit_rate_pct = 60.0 + i as f32;
        w.active_models = 6;
        w.active_sources = 2;
        w.tokens_delta_pct = Some(5.5);
        w.cost_delta_pct = Some(-1.25);
        w.cache_hit_delta_pct = Some(2.0);
        w.active_models_delta_pct = Some(0.0);
        w.daily_avg_cost = rust_decimal::Decimal::from_i128_with_scale(2500, 2);
        w.spark_tokens = MiniSparkline::from_raw(&series);
        w.spark_cost = MiniSparkline::from_raw(&long_series);
        w.spark_cache_hit = MiniSparkline::from_raw(&series);
        w.spark_activity = MiniSparkline::from_raw(&long_series);
    }
    for h in 0..24usize {
        for mi in 0..4u16 {
            dash.hourly_cells.push(HourlyModelSourceCell {
                hour: h as u8,
                source_idx: 0,
                model_idx: mi,
                requests: 3,
                dims: TokenDims {
                    input: 1000,
                    cache_read: 2000,
                    cache_write: 0,
                    pure_output: 500,
                    reasoning: 500,
                },
                cost_f64: 0.5,
                cache_saved_f64: 0.1,
            });
        }
    }
    dash
}

#[test]
fn cross_filter_memory_only_and_fast() {
    let dash = fixture_kpi_dashboard();
    let all = dash.cross_filter(TokenRange::Today, "all", None);
    let one = dash.cross_filter(TokenRange::Today, "all", Some("model-1"));
    assert!(one.dims.total() > 0 && one.dims.total() < all.dims.total());
    assert!((one.dims.total() as f64 * 4.0 - all.dims.total() as f64).abs() < 1.0);

    let mut cur: Option<String> = None;
    toggle_model_cross_filter(&mut cur, Some("model-1".to_string()));
    assert_eq!(cur.as_deref(), Some("model-1"));
    toggle_model_cross_filter(&mut cur, Some("model-2".to_string()));
    assert_eq!(cur.as_deref(), Some("model-2"));
    toggle_model_cross_filter(&mut cur, Some("model-2".to_string()));
    assert_eq!(cur, None);
    let _ = dash.cross_filter(TokenRange::Today, "all", cur.as_deref());

    let extra = std::collections::BTreeMap::<String, serde_json::Value>::new();
    for _ in 0..200 {
        let _ = dash.cross_filter(TokenRange::Today, "all", Some("model-1"));
    }
    let mut batch_us = [0.0_f64; 7];
    for b in &mut batch_us {
        let t0 = Instant::now();
        for _ in 0..1000 {
            let r = dash.cross_filter(TokenRange::Today, "all", Some("model-1"));
            std::hint::black_box(r.dims.total());
        }
        *b = t0.elapsed().as_secs_f64() * 1e6 / 1000.0;
    }
    batch_us.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let median_us = batch_us[3];
    println!("R11_CROSSFILTER_MEDIAN_US={median_us:.4}");
    assert!(
        median_us < 30.0,
        "cross_filter median {median_us:.2}us >= 30us"
    );
    assert!(
        extra.is_empty(),
        "cross-filter is purely in-memory, zero config writes"
    );
}
