#![forbid(unsafe_code)]

//! System tray registration controller (`uid=0`, `--no-tray`/`TPM_NO_TRAY=1`,
//! bounded `1/2/5/15s` retry on cold start and `TaskbarCreated`) and display/card diagnostics.

use std::time::Duration;

use crate::logging::{log_info, log_warn_rate_limited};
use crate::main_window::MainWindowSurface;
use crate::state::ViewState;
use crate::surfaces::card::DesktopCardSurface;
use crate::surfaces::island::IslandSurface;
use crate::surfaces::tray::{format_tray_tooltip, TraySurface};
use crate::surfaces::SharedRenderer;
use crate::win32_sys::tray_sys::monitor_work_area_for_window;
use crate::win32_sys::window::Win32Window;

pub const TRAY_UID: u32 = 0;
pub const TRAY_RETRY_TIMER_ID: usize = 0x604;
const TRAY_RETRY_DELAYS_MS: [u32; 4] = [1_000, 2_000, 5_000, 15_000];
const WS_EX_TOPMOST: isize = 0x08;

/// Return `true` when tray icon registration must be skipped (`--no-tray` or `TPM_NO_TRAY=1`).
pub fn is_tray_disabled(cli_no_tray: bool) -> bool {
    cli_no_tray || std::env::var("TPM_NO_TRAY").ok().as_deref() == Some("1")
}

/// Manages optional `TraySurface` lifecycle with bounded retry timers and zero silent swallows.
pub struct TrayController {
    surface: Option<TraySurface>,
    retry_step: usize,
    retry_armed: bool,
}

impl TrayController {
    pub fn new(owner: &Win32Window, disabled: bool) -> Self {
        if disabled {
            log_info("tray", "tray disabled (--no-tray / TPM_NO_TRAY=1)");
            Self {
                surface: None,
                retry_step: 0,
                retry_armed: false,
            }
        } else {
            Self {
                surface: Some(TraySurface::new(owner, TRAY_UID)),
                retry_step: 0,
                retry_armed: false,
            }
        }
    }

    pub fn sync_or_retry(&mut self, owner: &Win32Window, state: &ViewState, force: bool) {
        let Some(tray) = self.surface.as_mut() else {
            return;
        };
        let tip = format_tray_tooltip(state);
        match tray.sync(state, &tip, force) {
            Ok(()) => self.clear_retry(owner),
            Err(err) => {
                log_warn_rate_limited(
                    "tray",
                    "tray_sync",
                    Duration::from_secs(10),
                    &format!("tray sync failed uid={TRAY_UID}: {err}"),
                );
                self.schedule_retry(owner);
            }
        }
    }

    pub fn on_taskbar_created(&mut self, owner: &Win32Window, state: &ViewState) {
        let Some(tray) = self.surface.as_mut() else {
            return;
        };
        self.retry_step = 0;
        let tip = format_tray_tooltip(state);
        match tray.on_taskbar_created(state, &tip) {
            Ok(()) => self.clear_retry(owner),
            Err(err) => {
                log_warn_rate_limited(
                    "tray",
                    "taskbar_created",
                    Duration::from_secs(5),
                    &format!("tray TaskbarCreated re-add failed uid={TRAY_UID}: {err}"),
                );
                self.schedule_retry(owner);
            }
        }
    }

    pub fn on_retry_timer(&mut self, owner: &Win32Window, state: &ViewState) {
        owner.kill_timer(TRAY_RETRY_TIMER_ID);
        self.retry_armed = false;
        self.sync_or_retry(owner, state, true);
    }

    pub fn push_alert(&mut self, dedup_key: &str, title: &str, body: &str, warning: bool) {
        let Some(tray) = self.surface.as_mut() else {
            return;
        };
        if let Err(err) = tray.push_alert(dedup_key, title, body, warning) {
            log_warn_rate_limited(
                "tray",
                "push_alert",
                Duration::from_secs(30),
                &format!("push_alert failed: {err}"),
            );
        }
    }

    pub fn remove(&mut self, owner: &Win32Window) {
        self.clear_retry(owner);
        if let Some(tray) = self.surface.as_mut() {
            tray.remove();
        }
    }

    fn schedule_retry(&mut self, owner: &Win32Window) {
        if self.retry_armed {
            return;
        }
        if let Some(&delay_ms) = TRAY_RETRY_DELAYS_MS.get(self.retry_step) {
            self.retry_step += 1;
            self.retry_armed = true;
            owner.set_timer(TRAY_RETRY_TIMER_ID, delay_ms);
            log_info(
                "tray",
                &format!(
                    "tray retry #{}/{} scheduled in {delay_ms}ms",
                    self.retry_step,
                    TRAY_RETRY_DELAYS_MS.len()
                ),
            );
        } else {
            log_warn_rate_limited(
                "tray",
                "tray_retry_exhausted",
                Duration::from_secs(60),
                &format!(
                    "tray retry exhausted after {} attempts",
                    TRAY_RETRY_DELAYS_MS.len()
                ),
            );
        }
    }

    fn clear_retry(&mut self, owner: &Win32Window) {
        if self.retry_armed {
            owner.kill_timer(TRAY_RETRY_TIMER_ID);
            self.retry_armed = false;
        }
        self.retry_step = 0;
    }
}

/// Emit one structured startup diagnostic line for the Desktop Floating Card.
pub fn log_card_startup(card: &DesktopCardSurface, state: &ViewState) {
    let rect = card.rect();
    let work = monitor_work_area_for_window(card.window().hwnd());
    let ex_style = card.window().ex_style();
    let is_topmost_actual = (ex_style & WS_EX_TOPMOST) != 0;
    log_info(
        "card",
        &format!(
            "card startup vis={} rect=({},{},{},{}) work=({},{},{},{}) topmost={} actual_topmost={} ex_style=0x{:X}",
            card.is_visible(),
            rect.0,
            rect.1,
            rect.2,
            rect.3,
            work.0,
            work.1,
            work.2,
            work.3,
            state.top_most,
            is_topmost_actual,
            ex_style
        ),
    );
}

/// Set DesktopCard visibility safely with warning logs on failure and sync Settings toggle.
pub(crate) fn set_card_visible_logged(
    card: &mut DesktopCardSurface,
    main_win: &mut MainWindowSurface,
    persistence: &mut crate::state::AppPersistence,
    want_visible: bool,
    focus: bool,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    if want_visible {
        if let Err(err) = card.show(state, renderer) {
            log_warn_rate_limited(
                "card",
                "card_show",
                Duration::from_secs(10),
                &format!("card.show failed: {err}"),
            );
        } else if focus {
            card.window().focus();
        }
    } else {
        card.hide();
    }
    let vis = card.is_visible();
    persistence.widget.widget.visible = vis;
    main_win.settings.default_show_card = vis;
    if main_win.is_visible() {
        let _ = main_win.render(state, renderer);
    }
}

/// Handle delayed single-click tray timer toggling DesktopCard visibility cleanly.
#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_tray_click_timer(
    card: &mut DesktopCardSurface,
    main_win: &mut MainWindowSurface,
    hover: &mut crate::surfaces::hover_preview::HoverPreviewSurface,
    island: &crate::surfaces::island::IslandSurface,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
    persistence: &mut crate::state::AppPersistence,
    state: &ViewState,
    renderer: &SharedRenderer,
    now: std::time::Instant,
) {
    hover.cancel_show_delay();
    hover.hide_and_restore_island(island);
    *hover_anchor = None;
    let next_vis = !card.is_visible();
    set_card_visible_logged(card, main_win, persistence, next_vis, true, state, renderer);
    persistence.mark_dirty(now);
}

/// Dispatch a `WM_APP_TRAY` callback message under `NOTIFYICON_VERSION_4`.
#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_tray_callback(
    msg: u32,
    tray_owner: &Win32Window,
    tray_click_armed: &mut bool,
    suppress_until: &mut Option<std::time::Instant>,
    last_rclick: &mut Option<std::time::Instant>,
    tray_click_timer_id: usize,
    tray_click_delay_ms: u32,
    menu: &mut crate::surfaces::menu::FluentMenuSurface,
    island_menu: &mut crate::surfaces::island_menu::IslandMenuSurface,
    hover: &mut crate::surfaces::hover_preview::HoverPreviewSurface,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
    main_win: &mut MainWindowSurface,
    card: &DesktopCardSurface,
    island: &IslandSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    match msg {
        0x0205 | 0x007B => {
            let now = std::time::Instant::now();
            if last_rclick
                .is_some_and(|t| now.saturating_duration_since(t) < Duration::from_millis(120))
            {
                return;
            }
            *last_rclick = Some(now);
            hover.cancel_show_delay();
            hover.hide_and_restore_island(island);
            *hover_anchor = None;
            if island_menu.is_visible() {
                island_menu.hide();
                island.set_menu_open(false);
                island.ensure_topmost_if_visible();
            }
            let rc = crate::win32_sys::tray_sys::tray_anchor_rect(tray_owner.hwnd(), TRAY_UID);
            crate::app_drag::show_context_menu_at_rect(
                menu,
                rc,
                crate::surfaces::menu::MenuAlign::RightAbove,
                state,
                card.is_visible(),
                island.is_visible(),
                renderer,
            );
        }
        0x0203 => {
            crate::app_drag::handle_tray_dblclk(
                tray_click_armed,
                suppress_until,
                tray_click_timer_id,
                tray_owner,
                hover,
                island,
                hover_anchor,
                main_win,
                state,
                renderer,
            );
        }
        0x0202 | 0x0400 | 0x0401 => {
            crate::app_drag::handle_tray_lbuttonup(
                tray_click_armed,
                suppress_until,
                tray_click_timer_id,
                tray_click_delay_ms,
                tray_owner,
                hover,
                island,
                hover_anchor,
            );
        }
        0x0405 => {
            hover.cancel_show_delay();
            hover.hide_and_restore_island(island);
            *hover_anchor = None;
            menu.hide();
            if island_menu.is_visible() {
                island_menu.hide();
                island.set_menu_open(false);
            }
            island.ensure_topmost_if_visible();
            main_win.overview.overview_mode = 0;
            let _ = main_win.open_tab(crate::state_m3::MainTab::Overview, None, state, renderer);
        }
        0x0200 if !menu.is_visible() => {
            let rc = crate::win32_sys::tray_sys::tray_anchor_rect(tray_owner.hwnd(), TRAY_UID);
            *hover_anchor = Some(rc);
            if !hover.is_visible() {
                hover.arm_show_delay();
            }
        }
        _ => {}
    }
}

/// Re-clamp Card, MainWindow, and Island after `WM_DISPLAYCHANGE`, `PowerResume`, or `SessionUnlock`.
pub fn handle_display_change(
    card: &mut DesktopCardSurface,
    main_win: &mut MainWindowSurface,
    island: &mut IslandSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    island.cancel_snap_anim();
    let c_work = monitor_work_area_for_window(card.window().hwnd());
    card.invalidate_min_track_cache();
    card.clamp_to_work_area(c_work);
    let m_work = monitor_work_area_for_window(main_win.window().hwnd());
    main_win.clamp_to_work_area(m_work);
    let i_work = monitor_work_area_for_window(island.window().hwnd());
    let (ix, iy) = island.pos();
    let i_dpi = (island.window().dpi_scale() * 96.0).round().max(48.0) as u32;
    if island.is_visible() {
        island.on_dpi_changed(i_dpi, state, renderer);
    }
    island.move_with_snap_rendered(ix, iy, i_work, false, state, renderer);
    if card.is_visible() {
        if state.top_most {
            card.set_topmost(true);
        }
        let _ = card.render(state, renderer);
    }
    if main_win.is_visible() {
        let _ = main_win.render(state, renderer);
    }
    if island.is_visible() {
        island.ensure_topmost_if_visible();
        if let Err(err) = island.render(state, renderer) {
            log_warn_rate_limited(
                "island",
                "display_change_render_err",
                Duration::from_secs(30),
                &err,
            );
        }
    }
}
