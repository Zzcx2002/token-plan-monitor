#![forbid(unsafe_code)]

//! Menu & theme dispatch helpers extracted from `app.rs` to keep every module `<= 600 LOC`.

use std::sync::Arc;
use std::time::Instant;

use crate::collector::BackgroundCollector;
use crate::main_window::MainWindowSurface;
use crate::state::{AppPersistence, ViewState};
use crate::state_m3::MainTab;
use crate::surfaces::card::DesktopCardSurface;
use crate::surfaces::island::IslandSurface;
use crate::surfaces::menu::MenuAction;
use crate::surfaces::SharedRenderer;

#[allow(clippy::too_many_arguments)]
pub(crate) fn dispatch_menu_action(
    action: MenuAction,
    state: &mut Arc<ViewState>,
    main_win: &mut MainWindowSurface,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    persistence: &mut AppPersistence,
    renderer: &SharedRenderer,
    collector: &BackgroundCollector,
    now: Instant,
) -> bool {
    match action {
        MenuAction::Exit => false,
        MenuAction::Refresh => {
            collector.trigger_refresh();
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
            if island.is_visible() {
                island.hide();
            } else {
                let _ = island.show(state, renderer);
            }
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
        MenuAction::SetThemeSystem => {
            apply_theme(
                "system",
                state,
                persistence,
                main_win,
                card,
                island,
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
                renderer,
                now,
            );
            true
        }
        MenuAction::OpenDetails => {
            let _ = main_win.open_tab(MainTab::Overview, None, state, renderer);
            true
        }
        MenuAction::OpenMetered => {
            let _ = main_win.open_tab(MainTab::Tokens, None, state, renderer);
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

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_main_window_action(
    act: crate::main_window::MainWindowAction,
    state: &mut Arc<ViewState>,
    main_win: &mut MainWindowSurface,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    persistence: &mut AppPersistence,
    renderer: &SharedRenderer,
    collector: &BackgroundCollector,
    settings_mailbox: &Arc<crate::main_window::settings::async_ops::SettingsAsyncMailbox>,
    wake_hwnd_key: usize,
    data_dir: &std::path::Path,
    now: Instant,
) {
    use crate::main_window::settings::async_ops::{
        spawn_agent_probe_async, spawn_fetch_models_async,
    };
    use crate::main_window::MainWindowAction;
    use crate::state::CardStyle;

    match act {
        MainWindowAction::Hide => main_win.hide(),
        MainWindowAction::ToggleTheme => apply_theme(
            next_theme(&state.theme_pref),
            state,
            persistence,
            main_win,
            card,
            island,
            renderer,
            now,
        ),
        MainWindowAction::SetTheme(pref) => apply_theme(
            &pref,
            state,
            persistence,
            main_win,
            card,
            island,
            renderer,
            now,
        ),
        MainWindowAction::RefreshNow => collector.trigger_refresh(),
        MainWindowAction::FetchModelsAsync { base_url, api_key } => {
            spawn_fetch_models_async(
                base_url,
                api_key,
                wake_hwnd_key,
                Arc::clone(settings_mailbox),
            );
        }
        MainWindowAction::ProbeAgentsAsync { gen } => {
            spawn_agent_probe_async(gen, wake_hwnd_key, Arc::clone(settings_mailbox));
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
        }
        MainWindowAction::ToggleTopmost => {
            let mut next = (**state).clone();
            next.top_most = !next.top_most;
            *state = Arc::new(next);
            card.set_topmost(state.top_most);
            persistence.widget.widget.topmost = state.top_most;
            persistence.mark_dirty(now);
            let _ = main_win.render(state, renderer);
        }
        MainWindowAction::HookupMenu(_) => {
            let _ = main_win.open_tab(MainTab::Settings, None, state, renderer);
        }
        MainWindowAction::ExportReady { kind, contents } => {
            let exp_dir = data_dir.join("exports");
            let _ = std::fs::create_dir_all(&exp_dir);
            let _ = std::fs::write(exp_dir.join(kind), contents.as_bytes());
        }
        MainWindowAction::None => {}
    }
}
