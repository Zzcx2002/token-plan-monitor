#![forbid(unsafe_code)]

//! Menu, theme & main-window action dispatch helpers extracted from `app.rs`.

use std::sync::Arc;
use std::time::Instant;

use crate::collector::BackgroundCollector;
use crate::main_window::MainWindowSurface;
use crate::state::{AppPersistence, CardMeteredMode, CardPlanMode, CardStyle, ViewState};
use crate::state_m3::MainTab;
use crate::surfaces::card::DesktopCardSurface;
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::island::IslandSurface;
use crate::surfaces::menu::MenuAction;
use crate::surfaces::SharedRenderer;
use crate::win32_sys::file_dialog::resolve_export_path;

/// Dynamically show/hide Agent Dynamic Island per config flags, hysteresis, and OS-visibility self-heal.
pub(crate) fn sync_island_visibility(
    island: &mut IslandSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    island.reconcile_visibility(state, renderer);
}

#[inline(never)]
pub(crate) fn start_refresh(
    state: &mut Arc<ViewState>,
    card: &mut DesktopCardSurface,
    main_win: &mut MainWindowSurface,
    collector: &BackgroundCollector,
    renderer: &SharedRenderer,
) {
    if state.is_refreshing {
        return;
    }
    let mut next = (**state).clone();
    next.is_refreshing = true;
    *state = Arc::new(next);
    collector.trigger_refresh();
    if card.is_visible() {
        let _ = card.render(state, renderer);
    }
    if main_win.is_visible() {
        let _ = main_win.render(state, renderer);
    }
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn dispatch_menu_action(
    action: MenuAction,
    state: &mut Arc<ViewState>,
    main_win: &mut MainWindowSurface,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    hover: &mut HoverPreviewSurface,
    persistence: &mut AppPersistence,
    renderer: &SharedRenderer,
    collector: &BackgroundCollector,
    settings_mailbox: &Arc<crate::main_window::settings::async_ops::SettingsAsyncMailbox>,
    wake_hwnd_key: usize,
    now: Instant,
) -> bool {
    match action {
        MenuAction::Exit => false,
        MenuAction::Refresh => {
            start_refresh(state, card, main_win, collector, renderer);
            true
        }
        MenuAction::SelectPlan(idx) => {
            if idx < state.accounts.len() {
                let mut next = (**state).clone();
                next.active_plan_index = idx;
                *state = Arc::new(next);
                let _ = card.render(state, renderer);
            }
            true
        }
        MenuAction::ToggleCard => {
            crate::tray_ctrl::set_card_visible_logged(
                card,
                main_win,
                persistence,
                !card.is_visible(),
                false,
                state,
                renderer,
            );
            persistence.mark_dirty(now);
            true
        }
        MenuAction::ToggleIsland => {
            island.toggle_manual(state, renderer);
            true
        }
        MenuAction::ToggleTopmost => {
            toggle_topmost(state, card, main_win, persistence, renderer, now);
            true
        }
        MenuAction::ToggleCardPlanMode => {
            let mut next = (**state).clone();
            next.card_plan_mode = if next.card_plan_mode == CardPlanMode::Stacked {
                CardPlanMode::Single
            } else {
                CardPlanMode::Stacked
            };
            *state = Arc::new(next);
            persistence.appearance.card_plan_mode =
                if state.card_plan_mode == CardPlanMode::Stacked {
                    "stacked"
                } else {
                    "single"
                }
                .to_string();
            persistence.mark_dirty(now);
            let _ = card.render(state, renderer);
            true
        }
        MenuAction::ToggleCardMeteredMode => {
            let mut next = (**state).clone();
            next.card_metered_mode = if next.card_metered_mode == CardMeteredMode::Stacked {
                CardMeteredMode::Summary
            } else {
                CardMeteredMode::Stacked
            };
            *state = Arc::new(next);
            persistence.appearance.card_metered_mode =
                if state.card_metered_mode == CardMeteredMode::Stacked {
                    "stacked"
                } else {
                    "summary"
                }
                .to_string();
            persistence.mark_dirty(now);
            let _ = card.render(state, renderer);
            true
        }
        MenuAction::SetThemeSystem | MenuAction::SetThemeLight | MenuAction::SetThemeDark => {
            let pref = match action {
                MenuAction::SetThemeSystem => "system",
                MenuAction::SetThemeLight => "light",
                _ => "dark",
            };
            apply_theme(
                pref,
                state,
                persistence,
                main_win,
                card,
                island,
                hover,
                renderer,
                now,
            );
            true
        }
        MenuAction::OpenDetails => {
            main_win.overview.overview_mode = 0;
            let _ = main_win.open_tab(MainTab::Overview, None, state, renderer);
            true
        }
        MenuAction::OpenMetered => {
            main_win.overview.overview_mode = 2;
            let _ = main_win.open_tab(MainTab::Overview, None, state, renderer);
            true
        }
        MenuAction::OpenHistory => {
            let _ = main_win.open_tab(MainTab::History, None, state, renderer);
            true
        }
        MenuAction::OpenSettings => {
            if let Some(gen) = main_win.ensure_agent_probe_fresh() {
                crate::main_window::settings::async_ops::spawn_agent_probe_async(
                    gen,
                    wake_hwnd_key,
                    Arc::clone(settings_mailbox),
                );
            }
            let _ = main_win.open_tab(MainTab::Settings, None, state, renderer);
            true
        }
    }
}

pub(crate) fn next_theme(cur: &str) -> &'static str {
    match cur {
        "system" => "light",
        "light" => "dark",
        _ => "system",
    }
}

pub(crate) fn rerender_visible_surfaces(
    state: &ViewState,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    hover: &mut HoverPreviewSurface,
    menu: Option<&mut crate::surfaces::menu::FluentMenuSurface>,
    main_win: &mut MainWindowSurface,
    renderer: &SharedRenderer,
) {
    if card.is_visible() {
        let _ = card.render(state, renderer);
    }
    if island.is_visible() {
        if let Err(err) = island.render(state, renderer) {
            crate::logging::log_warn_rate_limited(
                "island",
                "rerender_err",
                std::time::Duration::from_secs(30),
                &err,
            );
        }
    }
    if hover.is_visible() {
        let _ = hover.render(state, renderer);
    }
    if let Some(m) = menu {
        if m.is_visible() {
            let _ = m.render(state, renderer);
        }
    }
    if main_win.is_visible() {
        let _ = main_win.render(state, renderer);
    }
}

fn toggle_topmost(
    state: &mut Arc<ViewState>,
    card: &mut DesktopCardSurface,
    main_win: &mut MainWindowSurface,
    persistence: &mut AppPersistence,
    renderer: &SharedRenderer,
    now: Instant,
) {
    let mut next = (**state).clone();
    next.top_most = !next.top_most;
    *state = Arc::new(next);
    card.set_topmost(state.top_most);
    persistence.widget.widget.topmost = state.top_most;
    persistence.mark_dirty(now);
    if main_win.is_visible() {
        let _ = main_win.render(state, renderer);
    }
}

pub(crate) fn toggle_card_style(
    state: &mut Arc<ViewState>,
    card: &mut DesktopCardSurface,
    main_win: &mut MainWindowSurface,
    persistence: &mut AppPersistence,
    renderer: &SharedRenderer,
    now: Instant,
) {
    let mut next = (**state).clone();
    next.card_style = if next.card_style == CardStyle::Bar {
        CardStyle::Ring
    } else {
        CardStyle::Bar
    };
    *state = Arc::new(next);
    persistence.appearance.quota_style = if state.card_style == CardStyle::Ring {
        "ring"
    } else {
        "default"
    }
    .to_string();
    persistence.mark_dirty(now);
    let _ = card.render(state, renderer);
    if main_win.is_visible() {
        let _ = main_win.render(state, renderer);
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn apply_theme(
    pref: &str,
    state: &mut Arc<ViewState>,
    persistence: &mut AppPersistence,
    main_win: &mut MainWindowSurface,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    hover: &mut HoverPreviewSurface,
    renderer: &SharedRenderer,
    now: Instant,
) {
    let mut next = (**state).clone();
    next.theme_pref = pref.to_string();
    *state = Arc::new(next);
    persistence.appearance.theme = pref.to_string();
    persistence.mark_dirty(now);
    rerender_visible_surfaces(state, card, island, hover, None, main_win, renderer);
}

pub(crate) fn drain_settings_async(
    mailbox: &crate::main_window::settings::async_ops::SettingsAsyncMailbox,
    main_win: &mut MainWindowSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    let mut dirty = false;
    if let Some((gen, snap, map)) = mailbox.take_probe() {
        if gen == main_win.settings.probe_gen {
            if let Some(s) = snap {
                main_win.settings.agents_r12b.apply_scan_snapshot(s);
            }
        }
        main_win.settings.apply_probe_results(gen, map);
        dirty = true;
    }
    if let Some((gen, report)) = mailbox.take_updates() {
        dirty |= main_win
            .settings
            .agents_r12b
            .apply_update_report(gen, report);
    }
    if let Some((gen, res)) = mailbox.take_models() {
        dirty |= crate::main_window::settings::async_ops::apply_models_results(
            &mut main_win.settings,
            gen,
            res,
        );
    }
    if let Some((gen, resp)) = mailbox.take_probe_auth() {
        dirty |= crate::main_window::settings::apply_hookup_probe_gate::apply_probe_auth_result(
            &mut main_win.settings,
            gen,
            resp,
            main_win.data_dir.as_deref(),
        );
    }
    dirty |= crate::main_window::settings::connectivity::drain_connectivity_results(
        &mut main_win.settings,
    );
    if dirty && main_win.is_visible() {
        let _ = main_win.render(state, renderer);
    }
}

/// Returns `true` when persistence became dirty and should be flushed.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_main_window_action(
    act: crate::main_window::MainWindowAction,
    state: &mut Arc<ViewState>,
    main_win: &mut MainWindowSurface,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    hover: &mut HoverPreviewSurface,
    persistence: &mut AppPersistence,
    renderer: &SharedRenderer,
    collector: &BackgroundCollector,
    settings_mailbox: &Arc<crate::main_window::settings::async_ops::SettingsAsyncMailbox>,
    wake_hwnd_key: usize,
    data_dir: &std::path::Path,
    now: Instant,
) -> bool {
    use crate::main_window::settings::async_ops::{
        spawn_agent_probe_async, spawn_agent_update_check_async, spawn_fetch_models_async,
        spawn_probe_hookup_auth_async,
    };
    use crate::main_window::MainWindowAction;

    match act {
        MainWindowAction::Hide => {
            main_win.hide();
            false
        }
        MainWindowAction::ToggleTheme | MainWindowAction::SetTheme(_) => {
            let pref = match act {
                MainWindowAction::SetTheme(p) => p,
                _ => next_theme(&state.theme_pref).to_string(),
            };
            apply_theme(
                &pref,
                state,
                persistence,
                main_win,
                card,
                island,
                hover,
                renderer,
                now,
            );
            true
        }
        MainWindowAction::RefreshNow => {
            start_refresh(state, card, main_win, collector, renderer);
            false
        }
        MainWindowAction::HistoryAccountChanged(account_id) => {
            collector.set_history_account_filter(account_id);
            false
        }
        MainWindowAction::PrefsSaved {
            default_show_card,
            retention_days,
        } => {
            persistence.sync_prefs_from_settings(default_show_card, retention_days);
            if card.is_visible() != default_show_card {
                crate::tray_ctrl::set_card_visible_logged(
                    card,
                    main_win,
                    persistence,
                    default_show_card,
                    false,
                    state,
                    renderer,
                );
            }
            collector.trigger_refresh();
            true
        }
        MainWindowAction::FetchModelsAsync { gen, req } => {
            spawn_fetch_models_async(
                gen,
                req,
                Some(data_dir.to_path_buf()),
                wake_hwnd_key,
                Arc::clone(settings_mailbox),
            );
            false
        }
        MainWindowAction::ProbeHookupAuthAsync { gen, req } => {
            spawn_probe_hookup_auth_async(gen, req, wake_hwnd_key, Arc::clone(settings_mailbox));
            false
        }
        MainWindowAction::ProbeAgentsAsync { gen } => {
            spawn_agent_probe_async(gen, wake_hwnd_key, Arc::clone(settings_mailbox));
            false
        }
        MainWindowAction::CheckAgentUpdatesAsync {
            gen,
            installed_versions,
            force_refresh,
        } => {
            spawn_agent_update_check_async(
                gen,
                installed_versions,
                force_refresh,
                data_dir.to_path_buf(),
                wake_hwnd_key,
                Arc::clone(settings_mailbox),
            );
            false
        }
        MainWindowAction::ToggleCardStyle => {
            toggle_card_style(state, card, main_win, persistence, renderer, now);
            true
        }
        MainWindowAction::ToggleTopmost => {
            toggle_topmost(state, card, main_win, persistence, renderer, now);
            true
        }
        MainWindowAction::HookupMenu => {
            let _ = main_win.open_tab(MainTab::Hookup, None, state, renderer);
            false
        }
        MainWindowAction::ExportReady { kind, contents } => {
            let ext = kind.rsplit('.').next().unwrap_or("txt");
            let exp_dir = data_dir.join("exports");
            let _ = std::fs::create_dir_all(&exp_dir);
            match resolve_export_path(main_win.window().hwnd(), &kind, ext, &exp_dir) {
                Some(path) => match std::fs::write(&path, contents.as_bytes()) {
                    Ok(()) => {
                        let msg = format!("已导出：{}", path.display());
                        main_win.settings.status_feedback = Some((msg.clone(), false));
                        main_win.set_export_feedback(msg, false);
                    }
                    Err(e) => {
                        let msg = format!("导出失败：{e}");
                        main_win.settings.status_feedback = Some((msg.clone(), true));
                        main_win.set_export_feedback(msg, true);
                    }
                },
                None => {
                    let msg = "已取消导出".to_string();
                    main_win.settings.status_feedback = Some((msg.clone(), false));
                    main_win.set_export_feedback(msg, false);
                }
            }
            let _ = main_win.render(state, renderer);
            false
        }
        MainWindowAction::SetDashboardDensity(d) => {
            apply_dashboard_pref_extra(
                &mut persistence.appearance.extra,
                crate::state_dashboard::PREF_KEY_DASHBOARD_DENSITY,
                d.slug(),
            );
            persistence.mark_dirty(now);
            *state = with_dashboard_ui_prefs(state, |p| p.density = d);
            if main_win.is_visible() {
                let _ = main_win.render(state, renderer);
            }
            true
        }
        MainWindowAction::SetColorPalette(p) => {
            apply_dashboard_pref_extra(
                &mut persistence.appearance.extra,
                crate::state_dashboard::PREF_KEY_COLOR_PALETTE,
                p.slug(),
            );
            persistence.mark_dirty(now);
            *state = with_dashboard_ui_prefs(state, |ui| ui.palette = p);
            rerender_visible_surfaces(state, card, island, hover, None, main_win, renderer);
            true
        }
        MainWindowAction::None => false,
    }
}

pub(crate) fn apply_dashboard_pref_extra(
    extra: &mut std::collections::BTreeMap<String, serde_json::Value>,
    key: &str,
    slug: &str,
) {
    extra.insert(key.to_string(), serde_json::Value::String(slug.to_string()));
}

pub(crate) fn with_dashboard_ui_prefs(
    state: &Arc<ViewState>,
    update: impl FnOnce(&mut crate::state_dashboard::DashboardUiPrefs),
) -> Arc<ViewState> {
    let mut next = (**state).clone();
    let m3 = next
        .m3
        .get_or_insert_with(|| Arc::new(crate::state_m3::M3ViewData::default()));
    update(&mut Arc::make_mut(m3).dashboard.ui_prefs);
    Arc::new(next)
}
