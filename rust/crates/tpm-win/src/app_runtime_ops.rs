#![forbid(unsafe_code)]

//! Runtime click/hover/context-menu dispatch helpers extracted from `app_dispatch.rs`,
//! `app_drag.rs`, and `app.rs` so every app module stays well below 600 LOC.

use std::sync::Arc;
use std::time::Instant;

use crate::app_dispatch::{apply_theme, next_theme, start_refresh, toggle_card_style};
use crate::collector::BackgroundCollector;
use crate::main_window::MainWindowSurface;
use crate::state::{AppPersistence, CardTabMode, ViewState};
use crate::state_m3::MainTab;
use crate::surfaces::card::{CardHitAction, DesktopCardSurface};
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::island::{IslandHitAction, IslandSurface};
use crate::surfaces::SharedRenderer;

pub(crate) fn handle_island_click(
    hit: IslandHitAction,
    island: &mut IslandSurface,
    main_win: &mut MainWindowSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    match hit {
        IslandHitAction::ToggleExpand => {
            if let Err(err) = island.set_expanded(!island.is_expanded(), state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "click_expand_err",
                    std::time::Duration::from_secs(30),
                    &err,
                );
            }
        }
        IslandHitAction::TogglePin => {
            if let Err(err) = island.toggle_pin_anchored(state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "click_pin_err",
                    std::time::Duration::from_secs(30),
                    &err,
                );
            }
        }
        IslandHitAction::ToggleGroup(key) => {
            island.toggle_group(&key);
            if let Err(err) = island.render(state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "click_group_err",
                    std::time::Duration::from_secs(30),
                    &err,
                );
            }
        }
        IslandHitAction::FooterViewAll => {
            main_win.overview.overview_mode = 0;
            let _ = main_win.open_tab(MainTab::Overview, None, state, renderer);
        }
    }
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_card_click(
    hit: CardHitAction,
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
            start_refresh(state, card, main_win, collector, renderer);
            false
        }
        CardHitAction::ModePlans => {
            let mut n = (**state).clone();
            n.card_tab_mode = CardTabMode::Plans;
            *state = Arc::new(n);
            persistence.appearance.extra.insert(
                "card_tab_mode".to_string(),
                serde_json::Value::String("plans".to_string()),
            );
            persistence.mark_dirty(now);
            let _ = card.render(state, renderer);
            true
        }
        CardHitAction::ModeMetered => {
            let mut n = (**state).clone();
            n.card_tab_mode = CardTabMode::Metered;
            *state = Arc::new(n);
            persistence.appearance.extra.insert(
                "card_tab_mode".to_string(),
                serde_json::Value::String("metered".to_string()),
            );
            persistence.mark_dirty(now);
            let _ = card.render(state, renderer);
            true
        }
        CardHitAction::ToggleStyle => {
            toggle_card_style(state, card, main_win, persistence, renderer, now);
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
                card.on_plan_switched();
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
            main_win.overview.overview_mode = 0;
            let _ = main_win.open_tab(MainTab::Overview, None, state, renderer);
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
pub(crate) fn show_context_menu_at(
    menu: &mut crate::surfaces::menu::FluentMenuSurface,
    pt: (i32, i32),
    align: crate::surfaces::menu::MenuAlign,
    state: &ViewState,
    card_vis: bool,
    island_vis: bool,
    renderer: &SharedRenderer,
) {
    crate::app_drag::show_context_menu_at_rect(
        menu,
        (pt.0, pt.1, pt.0, pt.1),
        align,
        state,
        card_vis,
        island_vis,
        renderer,
    );
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_motion_setting_changed(
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    hover: &mut HoverPreviewSurface,
    menu: &mut crate::surfaces::menu::FluentMenuSurface,
    island_menu: &mut crate::surfaces::island_menu::IslandMenuSurface,
    main_win: &mut MainWindowSurface,
    state: &ViewState,
) {
    let reduce = !crate::win32_sys::dwm::client_area_animations_enabled();
    card.set_reduce_motion(reduce);
    island.set_reduce_motion(reduce, state);
    hover.set_reduce_motion(reduce);
    menu.set_reduce_motion(reduce);
    island_menu.set_reduce_motion(reduce);
    main_win.set_reduce_motion(reduce);
    main_win.settings.prefers_reduced_motion = reduce;
}

pub(crate) fn cycle_card_plan(
    delta: i16,
    state: &mut Arc<ViewState>,
    card: &mut DesktopCardSurface,
    renderer: &SharedRenderer,
) {
    if state.accounts.len() > 1 {
        let mut next = (**state).clone();
        let len = next.accounts.len() as isize;
        let step = if delta < 0 { 1 } else { -1 };
        next.active_plan_index = (next.active_plan_index as isize + step).rem_euclid(len) as usize;
        *state = Arc::new(next);
        card.on_plan_switched();
        let _ = card.render(state, renderer);
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_surface_key_down(
    hwnd_key: usize,
    vk: u16,
    state: &mut Arc<ViewState>,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    hover: &mut HoverPreviewSurface,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
    main_win: &mut MainWindowSurface,
    persistence: &mut AppPersistence,
    collector: &BackgroundCollector,
    settings_mailbox: &Arc<crate::main_window::settings::async_ops::SettingsAsyncMailbox>,
    wake_hwnd_key: usize,
    data_dir_buf: &std::path::Path,
    renderer: &SharedRenderer,
    now: Instant,
) {
    let ctrl = crate::win32_sys::edit_host::is_ctrl_down();
    if hwnd_key == card.hwnd_key() {
        use crate::surfaces::card::card_input::{handle_card_key, CardKeyAction};
        match handle_card_key(vk, ctrl) {
            CardKeyAction::Hide => crate::app_drag::hide_card_and_hover(
                card,
                main_win,
                hover,
                hover_anchor,
                persistence,
                state,
                renderer,
                now,
            ),
            CardKeyAction::OpenMainWindow => {
                let _ = main_win.open_tab(MainTab::Overview, None, state, renderer);
            }
            CardKeyAction::None => {}
        }
        return;
    }
    if hwnd_key == island.hwnd_key() {
        use crate::surfaces::island::{handle_island_key, IslandKeyAction};
        match handle_island_key(vk, island.is_expanded(), ctrl) {
            IslandKeyAction::Collapse => {
                let _ = island.set_expanded(false, state, renderer);
            }
            IslandKeyAction::Hide => island.hide(),
            IslandKeyAction::OpenMainWindow => {
                let _ = main_win.open_tab(MainTab::Overview, None, state, renderer);
            }
            IslandKeyAction::None => {}
        }
        return;
    }
    if hwnd_key == main_win.hwnd_key() {
        if handle_main_key_down(
            vk,
            state,
            card,
            main_win,
            collector,
            settings_mailbox,
            wake_hwnd_key,
            renderer,
        ) {
            let _ = crate::app_dispatch::handle_main_window_action(
                crate::main_window::MainWindowAction::ToggleTheme,
                state,
                main_win,
                card,
                island,
                hover,
                persistence,
                renderer,
                collector,
                settings_mailbox,
                wake_hwnd_key,
                data_dir_buf,
                now,
            );
        }
        if let Some(hit_act) = main_win.take_pending_key_action() {
            let mw_act = crate::main_window::actions::apply_hit_action(
                main_win, hit_act, 0.0, state, renderer,
            );
            let _ = crate::app_dispatch::handle_main_window_action(
                mw_act,
                state,
                main_win,
                card,
                island,
                hover,
                persistence,
                renderer,
                collector,
                settings_mailbox,
                wake_hwnd_key,
                data_dir_buf,
                now,
            );
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_main_key_down(
    vk: u16,
    state: &mut Arc<ViewState>,
    card: &mut DesktopCardSurface,
    main_win: &mut MainWindowSurface,
    collector: &BackgroundCollector,
    settings_mailbox: &Arc<crate::main_window::settings::async_ops::SettingsAsyncMailbox>,
    wake_hwnd_key: usize,
    renderer: &SharedRenderer,
) -> bool {
    if !main_win.on_key_down(vk) {
        return false;
    }
    if main_win.take_hotkey_refresh() {
        start_refresh(state, card, main_win, collector, renderer);
    }
    let toggle_theme = main_win.take_hotkey_toggle_theme();
    if let Some(tab) = main_win.take_hotkey_tab() {
        if tab == MainTab::Settings {
            if let Some(gen) = main_win.ensure_agent_probe_fresh() {
                crate::main_window::settings::async_ops::spawn_agent_probe_async(
                    gen,
                    wake_hwnd_key,
                    Arc::clone(settings_mailbox),
                );
            }
        }
        let _ = main_win.switch_tab_animated(tab, state, renderer);
    } else if !toggle_theme {
        let _ = main_win.render(state, renderer);
    }
    toggle_theme
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_timer_event(
    id: usize,
    hwnd_key: usize,
    now_ms: u64,
    now: Instant,
    tray_owner: &crate::win32_sys::window::Win32Window,
    tray_click_armed: &mut bool,
    tray_click_timer_id: usize,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
    state: &ViewState,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    hover: &mut HoverPreviewSurface,
    menu: &mut crate::surfaces::menu::FluentMenuSurface,
    main_win: &mut MainWindowSurface,
    persistence: &mut AppPersistence,
    tray: &mut crate::tray_ctrl::TrayController,
    renderer: &SharedRenderer,
) -> bool {
    use crate::main_window::{
        MAIN_AGENT_CLOCK_TIMER_ID, MAIN_AGENT_PHASE_TIMER_ID, MAIN_ANIM_TIMER_ID,
        MAIN_COPY_TIMER_ID, MAIN_SHAKE_TIMER_ID, MAIN_TOAST_TIMER_ID,
    };
    use crate::surfaces::card::CARD_ANIM_TIMER_ID;
    use crate::surfaces::hover_preview::{
        HOVER_ANIM_TIMER_ID, HOVER_POLL_TIMER_ID, HOVER_SHOW_TIMER_ID,
    };
    use crate::surfaces::island::ISLAND_MOTION_TIMER_ID;
    use crate::surfaces::island::{
        ISLAND_COLLAPSE_TIMER_ID, ISLAND_EXPAND_TIMER_ID, ISLAND_PULSE_TIMER_ID,
        ISLAND_SNAP_ANIM_TIMER_ID, ISLAND_SNAP_FADE_TIMER_ID,
    };
    use crate::surfaces::menu::MENU_ANIM_TIMER_ID;
    use crate::tray_ctrl::TRAY_RETRY_TIMER_ID;
    match id {
        TRAY_RETRY_TIMER_ID => tray.on_retry_timer(tray_owner, state),
        CARD_ANIM_TIMER_ID => card.on_anim_tick(state, renderer),
        ISLAND_PULSE_TIMER_ID => {
            if let Err(err) = island.on_timer_tick(now_ms, state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "pulse_tick_err",
                    std::time::Duration::from_secs(30),
                    &err,
                );
            }
        }
        ISLAND_EXPAND_TIMER_ID => island.on_expand_timer(state, renderer),
        ISLAND_COLLAPSE_TIMER_ID => island.on_collapse_timer(state, renderer),
        ISLAND_MOTION_TIMER_ID | ISLAND_SNAP_ANIM_TIMER_ID | ISLAND_SNAP_FADE_TIMER_ID => {
            island.on_motion_timer(state, renderer);
        }
        HOVER_ANIM_TIMER_ID => {
            hover.on_anim_timer();
            if !hover.is_visible() {
                *hover_anchor = None;
                island.ensure_topmost_if_visible();
            }
        }
        MENU_ANIM_TIMER_ID if hwnd_key == menu.hwnd_key() => {
            let was_vis = menu.is_visible();
            menu.on_anim_timer();
            if was_vis && !menu.is_visible() {
                island.ensure_topmost_if_visible();
            }
        }
        HOVER_SHOW_TIMER_ID => {
            handle_hover_show_timer(hover, hover_anchor, menu.is_visible(), state, renderer);
        }
        x if x == tray_click_timer_id => {
            tray_owner.kill_timer(tray_click_timer_id);
            *tray_click_armed = false;
            crate::tray_ctrl::handle_tray_click_timer(
                card,
                main_win,
                hover,
                island,
                hover_anchor,
                persistence,
                state,
                renderer,
                now,
            );
        }
        HOVER_POLL_TIMER_ID => {
            if let Some(anc) = *hover_anchor {
                if hover.should_auto_dismiss(crate::win32_sys::tray_sys::cursor_pos(), anc) {
                    hover.fade_out();
                }
            } else {
                hover.hide_and_restore_island(island);
            }
        }
        MAIN_COPY_TIMER_ID => main_win.on_copy_timer(state, renderer),
        MAIN_TOAST_TIMER_ID => main_win.on_toast_timer(state, renderer),
        MAIN_SHAKE_TIMER_ID => main_win.on_shake_timer(state, renderer),
        MAIN_ANIM_TIMER_ID => main_win.on_anim_timer(state, renderer),
        MAIN_AGENT_CLOCK_TIMER_ID => main_win.on_agent_clock_timer(state, renderer),
        MAIN_AGENT_PHASE_TIMER_ID => main_win.on_agent_phase_timer(state, renderer),
        _ => return false,
    }
    true
}
