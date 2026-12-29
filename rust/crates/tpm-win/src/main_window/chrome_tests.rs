use super::*;
use rust_decimal::Decimal;

#[test]
fn sanitized_export_strips_secrets_and_includes_sections() {
    let mut st = SettingsState {
        acc_key: "tp-MUST-NOT-APPEAR".to_string(),
        met_edit_key: "sk-MUST-NOT-APPEAR".to_string(),
        met_edit_label: "DeepSeek".to_string(),
        met_edit_base_url: "https://api.deepseek.com".to_string(),
        ..SettingsState::default()
    };
    let mut prefs = tpm_core::schema::metered::MeteredPreferences::default();
    crate::main_window::settings::page_metered_crud::upsert_metered_account_with(
        &mut st,
        &mut prefs,
        |_| Ok(None),
        |_, _, _| Ok(()),
    )
    .unwrap_or(None);
    assert_eq!(prefs.accounts.len(), 1);
    let out = build_sanitized_export_json(&st, None);
    assert!(out.contains("\"sanitized\": true"));
    assert!(out.contains("\"metered\""));
    assert!(out.contains("\"agents\""));
    assert!(!out.contains("tp-MUST-NOT-APPEAR"));
    assert!(!out.contains("sk-MUST-NOT-APPEAR"));
}

#[test]
fn format_cost_tooltip_and_compact_billion_work() {
    assert_eq!(
        crate::surfaces::format_cost("¥", Decimal::from_i128_with_scale(123456, 2), false),
        "¥1,234.56"
    );
    assert_eq!(
        crate::surfaces::format_cost("$", Decimal::from_i128_with_scale(50, 2), true),
        "≈$0.50"
    );
    assert_eq!(
        crate::main_window::controls::format_tokens_compact(2_500_000_000),
        "2.50B"
    );
    let st = crate::state::fixture_view_state(true, false);
    let tip = crate::surfaces::tray::format_tray_tooltip(&st);
    assert!(tip.encode_utf16().count() <= 127);
    assert!(tip.contains("Claude Pro"));
    assert!(tip.contains("Agent"));
}

#[test]
fn token_and_history_range_filters_narrow_results() {
    let mut st = (*crate::state::fixture_m3_view_state(true)).clone();
    let m3 = st.m3.as_mut().map(std::sync::Arc::make_mut);
    if let Some(d) = m3 {
        let now_ep = chrono::Utc::now().timestamp();
        d.token_stats.models[0].recent_epoch = now_ep;
        d.token_stats.models[1].recent_epoch = now_ep - 10 * 86_400;
        d.token_stats.models[2].recent_epoch = 0;
        let mut ts = crate::main_window::tab_tokens::TokensTabState {
            range: crate::state_m3::TokenRange::Today,
            ..Default::default()
        };
        let today = ts.filtered_models(&d.token_stats.models);
        assert!(today.iter().any(|m| m.model_key == "claude-opus-4-6"));
        assert!(!today.iter().any(|m| m.model_key == "gpt-5.3-codex"));
        assert!(!today
            .iter()
            .any(|m| m.model_key == d.token_stats.models[2].model_key));
        ts.range = crate::state_m3::TokenRange::Days30;
        assert!(ts.filtered_models(&d.token_stats.models).len() >= 2);
        let h24 = crate::main_window::history_table::filter_plan_samples(
            &d.history,
            crate::state_m3::HistoryRange::Hours24,
        );
        assert!(h24.len() <= 6);
    }
}

#[test]
fn island_auto_visibility_tracks_idle_and_enabled_flags() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = crate::surfaces::SharedRenderer::new();
    let mut island = crate::surfaces::island::IslandSurface::new(20, 20, true, true)?;
    let mut st = (*crate::state::fixture_view_state(true, false)).clone();
    crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
    assert!(island.is_visible());
    // First empty frame with unchanged agent_island_show_idle=false holds anti-vanish hysteresis.
    st.agents.clear();
    crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
    assert!(island.is_visible());
    st.agent_island_show_idle = true;
    crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
    assert!(island.is_visible());
    // Config toggle true -> false bypasses hysteresis and hides immediately.
    st.agent_island_show_idle = false;
    crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
    assert!(!island.is_visible());
    st.agent_island_show_idle = true;
    crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
    assert!(island.is_visible());
    st.agent_show_island = false;
    crate::app_dispatch::sync_island_visibility(&mut island, &st, &renderer);
    assert!(!island.is_visible());
    Ok(())
}

#[test]
fn main_close_hides_to_tray_and_collapsible_uses_vector_arrow() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = crate::surfaces::SharedRenderer::new();
    let st = crate::state::fixture_m3_view_state(true);
    let mut mw = crate::main_window::MainWindowSurface::new(40, 40, None, true)?;
    mw.open_tab(MainTab::Overview, None, &st, &renderer)?;
    let act = crate::main_window::actions::apply_hit_action(
        &mut mw,
        HitAction::ChromeClose,
        10.0,
        &st,
        &renderer,
    );
    assert_eq!(act, crate::main_window::MainWindowAction::Hide);
    mw.hide();
    assert!(!mw.is_visible());

    // Collapsible header must emit zero tofu-prone Unicode arrows in text items.
    let mut pm = tiny_skia::Pixmap::new(400, 60).ok_or("Pixmap failed")?;
    let mut texts = Vec::new();
    let mut hits = Vec::new();
    let pal = tpm_core::presentation::resolve_palette(true);
    crate::main_window::settings::components::draw_collapsible_header(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        "account:advanced",
        0.0,
        0.0,
        320.0,
        "高级项",
        None,
        None,
        false,
        1.0,
        pal,
    );
    assert!(texts
        .iter()
        .all(|t| !t.text.contains('▸') && !t.text.contains('▾')));

    // Tray menu RightAbove anchor follows cursor near bottom-right taskbar corner.
    let mut menu = crate::surfaces::menu::FluentMenuSurface::new(true)?;
    menu.show_at(
        (1860, 1020),
        (0, 0, 1920, 1040),
        &st,
        true,
        true,
        &renderer,
        false,
        crate::surfaces::menu::MenuAlign::RightAbove,
    )?;
    assert!(menu.is_visible());
    assert!(menu.pos().0 < 1860 && menu.pos().1 < 1020);
    menu.hide();
    Ok(())
}
