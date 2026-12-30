#![forbid(unsafe_code)]

use super::*;

#[test]
fn pref_slugs_parse_and_fallback_cleanly() {
    let mut app = AppearancePreferences::default();
    let prefs = DashboardUiPrefs::from_appearance(&app);
    assert_eq!(prefs.density, DashboardDensity::Bento);
    assert_eq!(prefs.palette, PaletteId::Blue);

    app.extra.insert(
        PREF_KEY_DASHBOARD_DENSITY.into(),
        serde_json::json!("unknown_v9"),
    );
    app.extra
        .insert(PREF_KEY_COLOR_PALETTE.into(), serde_json::json!("bad_slug"));
    let fallback = DashboardUiPrefs::from_appearance(&app);
    assert_eq!(fallback.density, DashboardDensity::Bento);
    assert_eq!(fallback.palette, PaletteId::Blue);

    app.extra.insert(
        PREF_KEY_DASHBOARD_DENSITY.into(),
        serde_json::json!("classic"),
    );
    app.extra
        .insert(PREF_KEY_COLOR_PALETTE.into(), serde_json::json!("hc"));
    let parsed = DashboardUiPrefs::from_appearance(&app);
    assert_eq!(parsed.density, DashboardDensity::Classic);
    assert_eq!(parsed.palette, PaletteId::Hc);
    for id in PaletteId::ALL {
        assert_eq!(PaletteId::from_slug(Some(id.slug())), id);
    }
    assert_eq!(
        DashboardDensity::from_slug(Some(DashboardDensity::Classic.slug())),
        DashboardDensity::Classic
    );
}

#[test]
fn delta_pct_edge_cases_and_sparkline_safety() {
    assert_eq!(compute_period_delta_pct(100.0, 0.0, true), None);
    assert_eq!(compute_period_delta_pct(100.0, -5.0, true), None);
    assert_eq!(compute_period_delta_pct(100.0, 50.0, false), None);
    assert_eq!(compute_period_delta_pct(f64::NAN, 50.0, true), None);
    assert_eq!(compute_period_delta_pct(100.0, f64::INFINITY, true), None);
    assert_eq!(compute_period_delta_pct(150.0, 100.0, true), Some(50.0));
    assert_eq!(
        compute_window_delta_pct(TokenRange::Session, 150.0, 100.0, true),
        None
    );
    assert_eq!(
        compute_window_delta_pct(TokenRange::Days7, 75.0, 100.0, true),
        Some(-25.0)
    );
    let sp = MiniSparkline::from_raw(&[0.0, f64::NAN, -1.0, 0.0]);
    assert_eq!(sp.len, 4);
    assert!(sp.points[..4].iter().all(|v| v.is_finite() && *v == 0.0));
    let many: Vec<f64> = (1..=48).map(|i| i as f64).collect();
    let sp2 = MiniSparkline::from_raw(&many);
    assert_eq!(sp2.len, 24);
    assert!((sp2.points[23] - 1.0).abs() < 1e-6);
}

#[test]
fn effective_bento_never_mutates_persisted_pref() {
    let data = DashboardViewData::default();
    assert_eq!(data.ui_prefs.density, DashboardDensity::Bento);
    assert!(!data.effective_bento(552.0));
    assert!(!data.effective_bento(579.9));
    assert_eq!(data.ui_prefs.density, DashboardDensity::Bento);
    assert!(data.effective_bento(580.0));
    assert!(data.effective_bento(612.0));
    assert!(data.effective_bento(700.0));
    assert!(data.effective_bento(920.0));
}

#[test]
fn sparse_cell_sizes_and_cross_filter_accuracy() {
    assert_eq!(std::mem::size_of::<DailyModelSourceCell>(), 64);
    assert_eq!(std::mem::size_of::<HourlyModelSourceCell>(), 64);
    let mut d = DashboardViewData::default();
    d.model_dict.push(ModelDictEntry {
        model_key: "m0".into(),
        display_name: "M0".into(),
        brand_id: String::new(),
    });
    d.model_dict.push(ModelDictEntry {
        model_key: "m1".into(),
        display_name: "M1".into(),
        brand_id: String::new(),
    });
    d.source_dict.push(SourceDictEntry {
        source_id: "local_log".into(),
        label: "Local".into(),
    });
    d.source_dict.push(SourceDictEntry {
        source_id: "local_proxy".into(),
        label: "Proxy".into(),
    });
    d.daily_cells.push(DailyModelSourceCell {
        day_offset: 0,
        source_idx: 0,
        model_idx: 0,
        requests: 2,
        dims: TokenDims {
            input: 100,
            cache_read: 100,
            ..TokenDims::default()
        },
        cost_f64: 1.5,
        cache_saved_f64: 0.5,
    });
    d.daily_cells.push(DailyModelSourceCell {
        day_offset: 10,
        source_idx: 1,
        model_idx: 1,
        requests: 3,
        dims: TokenDims {
            input: 300,
            ..TokenDims::default()
        },
        cost_f64: 2.5,
        cache_saved_f64: 0.0,
    });
    d.hourly_cells.push(HourlyModelSourceCell {
        hour: 9,
        source_idx: 0,
        model_idx: 0,
        requests: 1,
        dims: TokenDims {
            input: 50,
            pure_output: 25,
            ..TokenDims::default()
        },
        cost_f64: 0.4,
        cache_saved_f64: 0.1,
    });

    let r7 = d.cross_filter(TokenRange::Days7, "all", None);
    assert_eq!((r7.dims.total(), r7.requests), (200, 2));
    assert!((r7.cache_hit_rate_pct - 50.0).abs() < 1e-3);
    let r30 = d.cross_filter(TokenRange::Days30, "local_proxy", Some("m1"));
    assert_eq!((r30.dims.total(), r30.requests), (300, 3));
    let rt = d.cross_filter(TokenRange::Today, "local_log", Some("m0"));
    assert_eq!((rt.dims.total(), rt.series_tokens[9]), (75, 75));
    assert_eq!(d.cross_filter(TokenRange::Session, "all", None).requests, 0);
}
