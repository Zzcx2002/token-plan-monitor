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

/// Dynamically show/hide Agent Dynamic Island per config flags and active agents.
pub(crate) fn sync_island_visibility(
    island: &mut IslandSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    island.clear_manual_hide_if_cfg_changed(state.agent_enabled, state.agent_show_island);
    let want_visible = !island.is_manually_hidden()
        && state.agent_enabled
        && state.agent_show_island
        && (state.agent_island_show_idle || !state.agents.is_empty());
    if want_visible && !island.is_visible() {
        let _ = island.show(state, renderer);
    } else if !want_visible && island.is_visible() {
        island.hide();
    } else if island.is_visible() {
        let _ = island.render(state, renderer);
    }
}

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
    now: Instant,
) -> bool {
    match action {
        MenuAction::Exit => false,
        MenuAction::Refresh => {
            if !state.is_refreshing {
                collector.trigger_refresh();
            }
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
            if card.is_visible() {
                card.hide();
                persistence.widget.widget.visible = false;
            } else {
                let _ = card.show(state, renderer);
                persistence.widget.widget.visible = true;
            }
            persistence.mark_dirty(now);
            true
        }
        MenuAction::ToggleIsland => {
            island.toggle_manual(state, renderer);
            true
        }
        MenuAction::ToggleTopmost => {
            let mut next = (**state).clone();
            next.top_most = !next.top_most;
            *state = Arc::new(next);
            card.set_topmost(state.top_most);
            persistence.widget.widget.topmost = state.top_most;
            persistence.mark_dirty(now);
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
        MenuAction::SetThemeSystem => {
            apply_theme(
                "system",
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
        MenuAction::SetThemeLight => {
            apply_theme(
                "light",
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
        MenuAction::SetThemeDark => {
            apply_theme(
                "dark",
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
    let _ = card.render(state, renderer);
    let _ = island.render(state, renderer);
    if hover.is_visible() {
        let _ = hover.render(state, renderer);
    }
    if main_win.is_visible() {
        let _ = main_win.render(state, renderer);
    }
}

pub(crate) fn drain_settings_async(
    mailbox: &crate::main_window::settings::async_ops::SettingsAsyncMailbox,
    main_win: &mut MainWindowSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    let mut dirty = false;
    if let Some((gen, map)) = mailbox.take_probe() {
        main_win.settings.apply_probe_results(gen, map);
        dirty = true;
    }
    if let Some(res) = mailbox.take_models() {
        match res {
            Ok(ids) if !ids.is_empty() => {
                if main_win.settings.hookup_model.trim().is_empty() {
                    main_win.settings.hookup_model = ids[0].clone();
                }
                let n = ids.len();
                main_win.settings.hookup_fetched_models = ids;
                main_win.settings.hookup_feedback =
                    Some((format!("已获取 {n} 个可用模型。"), false));
            }
            Ok(_) => {
                main_win.settings.hookup_feedback =
                    Some(("接口未返回模型列表。".to_string(), false));
            }
            Err(e) => {
                main_win.settings.hookup_feedback = Some((e, true));
            }
        }
        dirty = true;
    }
    if dirty && main_win.is_visible() {
        let _ = main_win.render(state, renderer);
    }
}

/// Returns `true` when persistence became dirty and should be flushed.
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
        spawn_agent_probe_async, spawn_fetch_models_async,
    };
    use crate::main_window::MainWindowAction;

    match act {
        MainWindowAction::Hide => {
            main_win.hide();
            false
        }
        MainWindowAction::ToggleTheme => {
            apply_theme(
                next_theme(&state.theme_pref),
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
        MainWindowAction::SetTheme(pref) => {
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
            collector.trigger_refresh();
            false
        }
        MainWindowAction::PrefsSaved {
            default_show_card,
            retention_days,
        } => {
            persistence.sync_prefs_from_settings(default_show_card, retention_days);
            collector.trigger_refresh();
            false
        }
        MainWindowAction::FetchModelsAsync { base_url, api_key } => {
            spawn_fetch_models_async(
                base_url,
                api_key,
                wake_hwnd_key,
                Arc::clone(settings_mailbox),
            );
            false
        }
        MainWindowAction::ProbeAgentsAsync { gen } => {
            spawn_agent_probe_async(gen, wake_hwnd_key, Arc::clone(settings_mailbox));
            false
        }
        MainWindowAction::ToggleCardStyle => {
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
            let _ = main_win.render(state, renderer);
            true
        }
        MainWindowAction::ToggleTopmost => {
            let mut next = (**state).clone();
            next.top_most = !next.top_most;
            *state = Arc::new(next);
            card.set_topmost(state.top_most);
            persistence.widget.widget.topmost = state.top_most;
            persistence.mark_dirty(now);
            let _ = main_win.render(state, renderer);
            true
        }
        MainWindowAction::HookupMenu => {
            let _ = main_win.open_tab(MainTab::Settings, None, state, renderer);
            let _ = main_win.select_settings_subtab(4, state, renderer);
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
        MainWindowAction::None => false,
    }
}

pub(crate) fn handle_island_click(
    hit: crate::surfaces::island::IslandHitAction,
    island: &mut IslandSurface,
    main_win: &mut MainWindowSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    use crate::surfaces::island::IslandHitAction;
    match hit {
        IslandHitAction::ToggleExpand => {
            let _ = island.set_expanded(!island.is_expanded(), state, renderer);
        }
        IslandHitAction::TogglePin => {
            island.toggle_pin();
            let _ = island.render(state, renderer);
        }
        IslandHitAction::ToggleGroup(key) => {
            island.toggle_group(&key);
            let _ = island.render(state, renderer);
        }
        IslandHitAction::FooterViewAll => {
            main_win.overview.overview_mode = 0;
            let _ = main_win.open_tab(MainTab::Overview, None, state, renderer);
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_card_click(
    hit: crate::surfaces::card::CardHitAction,
    state: &mut Arc<ViewState>,
    main_win: &mut MainWindowSurface,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    hover: &mut HoverPreviewSurface,
    persistence: &mut AppPersistence,
    renderer: &SharedRenderer,
    collector: &BackgroundCollector,
    now: Instant,
) -> bool {
    use crate::state::CardTabMode;
    use crate::surfaces::card::CardHitAction;
    match hit {
        CardHitAction::ThemeToggle => {
            apply_theme(
                next_theme(&state.theme_pref),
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
        CardHitAction::Refresh => {
            if !state.is_refreshing {
                collector.trigger_refresh();
            }
            false
        }
        CardHitAction::ModePlans => {
            let mut n = (**state).clone();
            n.card_tab_mode = CardTabMode::Plans;
            *state = Arc::new(n);
            let _ = card.render(state, renderer);
            false
        }
        CardHitAction::ModeMetered => {
            let mut n = (**state).clone();
            n.card_tab_mode = CardTabMode::Metered;
            *state = Arc::new(n);
            let _ = card.render(state, renderer);
            false
        }
        CardHitAction::ToggleStyle => {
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
            true
        }
        CardHitAction::PrevPlan | CardHitAction::NextPlan => {
            if state.accounts.len() > 1 {
                let mut next = (**state).clone();
                let len = next.accounts.len() as isize;
                let step = if hit == CardHitAction::NextPlan {
                    1
                } else {
                    -1
                };
                next.active_plan_index =
                    (next.active_plan_index as isize + step).rem_euclid(len) as usize;
                *state = Arc::new(next);
                let _ = card.render(state, renderer);
            }
            false
        }
        CardHitAction::PlanRow(i) => {
            main_win.overview.overview_mode = 1;
            main_win.overview.selected_plan = Some(i);
            let _ = main_win.open_tab(MainTab::Overview, None, state, renderer);
            false
        }
        CardHitAction::MeteredRow(_) => {
            main_win.overview.overview_mode = 2;
            let _ = main_win.open_tab(MainTab::Overview, None, state, renderer);
            false
        }
        CardHitAction::AgentFooter => {
            island.toggle_manual(state, renderer);
            false
        }
        CardHitAction::None => false,
    }
}

pub(crate) fn handle_hover_show_timer(
    hover: &mut HoverPreviewSurface,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
    menu_visible: bool,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    hover.cancel_show_delay();
    if menu_visible {
        return;
    }
    if let Some(anc) = *hover_anchor {
        let pt = crate::win32_sys::tray_sys::cursor_pos();
        let inside =
            pt.0 >= anc.0 - 4 && pt.0 <= anc.2 + 4 && pt.1 >= anc.1 - 4 && pt.1 <= anc.3 + 4;
        if inside {
            let work = crate::win32_sys::tray_sys::monitor_work_area_for_point(pt.0, pt.1);
            let _ = hover.show_for_anchor(anc, work, state, renderer);
        } else {
            *hover_anchor = None;
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_tray_click_timer(
    card: &mut DesktopCardSurface,
    hover: &mut HoverPreviewSurface,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
    persistence: &mut AppPersistence,
    state: &ViewState,
    renderer: &SharedRenderer,
    now: Instant,
) {
    hover.cancel_show_delay();
    hover.hide();
    *hover_anchor = None;
    if card.is_visible() {
        card.hide();
        persistence.widget.widget.visible = false;
    } else {
        let _ = card.show(state, renderer);
        card.window().focus();
        persistence.widget.widget.visible = true;
    }
    persistence.mark_dirty(now);
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn show_context_menu_at(
    menu: &mut crate::surfaces::menu::FluentMenuSurface,
    pt: (i32, i32),
    align: crate::surfaces::menu::MenuAlign,
    state: &ViewState,
    card_vis: bool,
    island_vis: bool,
    renderer: &SharedRenderer,
) {
    let work = crate::win32_sys::tray_sys::monitor_work_area_for_point(pt.0, pt.1);
    let _ = menu.show_at(pt, work, state, card_vis, island_vis, renderer, true, align);
}
