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
