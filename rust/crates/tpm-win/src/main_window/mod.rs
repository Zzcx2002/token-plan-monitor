#![forbid(unsafe_code)]

//! Unified 5-Tab opaque Win32 Main Window shell (`920×640dp`, grouped sidebar, Win11 caption).

pub mod action_types;
pub mod actions;
pub mod anim;
pub(crate) mod anim_keys;
pub(crate) mod bento_heatmap;
pub(crate) mod bento_heatmap_fast;
pub(crate) mod bento_overview;
pub(crate) mod bento_overview_hero;
pub(crate) mod bento_overview_hero_right;
pub(crate) mod bento_plan_card;
pub(crate) mod bento_tokens;
pub(crate) mod bento_tokens_kpi;
pub(crate) mod bento_tokens_share;
pub(crate) mod bento_tokens_table;
pub(crate) mod bento_tokens_trend;
pub(crate) mod body_clip;
pub(crate) mod chrome;
pub mod controls;
#[cfg(all(test, feature = "ui-snapshot"))]
mod h1_snapshot_tests;
mod history_filters;
mod history_metered;
mod history_plan;
mod history_table;
mod history_toolbar;
pub mod hit_action;
pub(crate) mod input;
pub(crate) mod overlay;
pub(crate) mod overlay_anim;
mod overview_agents;
mod overview_agents_rows;
mod overview_metered;
mod overview_phase_timer;
pub(crate) mod overview_plans_classic;
pub(crate) mod overview_quota_anim;
#[cfg(test)]
mod r11_bento_render_tests;
#[cfg(test)]
mod r11_bento_tests;
#[cfg(test)]
mod r11_commit5_tests;
#[cfg(test)]
mod r11_commit5_ui_tests;
#[cfg(all(test, feature = "ui-snapshot"))]
mod r11_snapshot_tests;
#[cfg(test)]
mod r12a_dashboard_v2_tests;
#[cfg(all(test, feature = "ui-snapshot"))]
mod r12a_snapshot_tests;
#[cfg(all(test, feature = "ui-snapshot"))]
mod r12b_snapshot_tests;
pub(crate) mod render_ctx;
pub(crate) mod render_sync;
pub(crate) mod scroll_anim;
pub mod settings;
pub(crate) mod sidebar;
pub(crate) mod sidebar_anim;
pub(crate) mod sidebar_layout;
#[cfg(feature = "ui-snapshot")]
pub(crate) mod snapshot_hooks;
pub mod tab_history;
pub mod tab_overview;
pub mod tab_tokens;
mod tokens_charts;
pub(crate) mod tokens_kpi;
pub(crate) mod tokens_legends;
mod tokens_share;
pub(crate) mod tokens_toolbar;
pub mod widgets;
mod window_nav;

use std::path::PathBuf;
use std::time::Instant;

use tpm_core::presentation::resolve_palette;

use crate::main_window::controls::{HitRegion, TextBufItem};
use crate::main_window::settings::SettingsState;
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::render::canvas::ControlState;
use crate::state::ViewState;
use crate::state_m3::{MainTab, MAIN_INITIAL_HEIGHT_DP, MAIN_INITIAL_WIDTH_DP};
use crate::surfaces::{hex_rgb, SharedRenderer, SurfaceBacking};
use crate::win32_sys::edit_host::{EditFieldSpec, EditHost};
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub use crate::main_window::actions::MainWindowAction;
pub const MAIN_COPY_TIMER_ID: usize = 0x3041;
pub const MAIN_SHAKE_TIMER_ID: usize = 0x3042;
pub const MAIN_TOAST_TIMER_ID: usize = 0x3043;
/// Unified `15ms` (`64Hz`) animation timer across DPIs with adaptive `30ms` backoff.
pub const MAIN_ANIM_TIMER_ID: usize = 0x3044;
pub const MAIN_AGENT_CLOCK_TIMER_ID: usize = 0x3045;
pub const MAIN_AGENT_PHASE_TIMER_ID: usize = 0x3046;

pub struct MainWindowSurface {
    win: Win32Window,
    backing: SurfaceBacking,
    visible: bool,
    pub active_tab: MainTab,
    pub user_locked_width_dp: Option<f64>,
    width_dp: f64,
    height_dp: f64,
    scroll_y: f32,
    scroll_anim: scroll_anim::ScrollAnimState,
    quota_anim: overview_quota_anim::OverviewQuotaAnimState,
    overlay_anim: overlay_anim::OverlayAnimState,
    #[cfg(test)]
    pub(crate) allow_motion_in_test: bool,
    content_h: f32,
    hover_pos: Option<(f32, f32)>,
    hover_is_clickable: bool,
    scroll_dragging: bool,
    scroll_drag_anchor_y: f32,
    scroll_drag_start_y: f32,
    min_state: ControlState,
    max_state: ControlState,
    close_state: ControlState,
    last_chrome_theme: Option<(bool, crate::state_dashboard::PaletteId)>,
    anim: anim::MainAnimState,
    pub(crate) sidebar: sidebar_anim::SidebarState,
    tooltip_warmup_until: Option<Instant>,
    pub(crate) focus_zone: input::FocusZone,
    sidebar_collapsed_dirty: Option<bool>,
    last_anim_tick: Option<Instant>,
    pub overview: OverviewTabState,
    pub tokens: TokensTabState,
    pub history: HistoryTabState,
    pub settings: SettingsState,
    pub export_feedback: Option<(String, bool, Instant)>,
    pending_hotkey_refresh: bool,
    pending_hotkey_tab: Option<MainTab>,
    pending_hotkey_toggle_theme: bool,
    pub(crate) pending_scroll_to_bottom: bool,
    pub(crate) pending_key_action: Option<controls::HitAction>,
    edit_host: EditHost,
    pub(crate) edits_buf: Vec<EditFieldSpec>,
    pub(crate) data_dir: Option<PathBuf>,
    pub(crate) hits: Vec<HitRegion>,
    texts: Vec<TextBufItem>,
    overlay_texts: Vec<TextBufItem>,
    overlay_popup_scroll: f32,
    last_overlay_popup_rect: Option<[f32; 4]>,
    last_overlay_popup_max_scroll: f32,
    pub(super) snapshot_received_at: Instant,
    pub(super) agent_clock_armed: bool,
    pub(super) agent_phase_armed: bool,
    pub(super) is_resizing: bool,
    #[cfg(feature = "bench-harness")]
    pub(crate) last_resize_paint_ms: f64,
    pub(super) slow_anim_frames: u8,
    pub(super) anim_backed_off: bool,
    pub(super) last_overlay_rects_px: [[i32; 4]; 8],
    pub(super) last_overlay_rects_len: u8,
    pub(super) phase_slots: crate::render::agent_phase_anim::PhaseSlotList<
        { crate::render::agent_phase_anim::MAX_MAIN_PHASE_SLOTS },
    >,
}

impl MainWindowSurface {
    #[inline(never)]
    pub fn new(
        x: i32,
        y: i32,
        saved_size_dp: Option<[f64; 2]>,
        is_dark: bool,
    ) -> Result<Self, String> {
        let palette = resolve_palette(is_dark);
        let (init_w, init_h) = match saved_size_dp {
            Some([w, h]) if w.is_finite() && h.is_finite() => (
                w.max(MAIN_INITIAL_WIDTH_DP.min(MainTab::Overview.min_size_dp().0)),
                h.max(MainTab::Overview.min_size_dp().1),
            ),
            _ => (MAIN_INITIAL_WIDTH_DP, MAIN_INITIAL_HEIGHT_DP),
        };
        let win = Win32Window::create(&WindowSpec {
            title: "Token Plan Monitor",
            x,
            y,
            width: init_w.round() as i32,
            height: init_h.round() as i32,
            layered: false,
            tool_window: false,
            resizable: true,
            is_dark,
            surface_rgb: hex_rgb(palette.surface),
            border_rgb: hex_rgb(palette.border),
            small_round: false,
        })?;
        let scale = win.dpi_scale();
        let (mw, mh) = MainTab::Overview.min_size_dp();
        win.set_min_track_size((mw * scale).round() as i32, (mh * scale).round() as i32);
        win.set_edit_colors(hex_rgb(palette.field), hex_rgb(palette.text));
        win.resize(
            (init_w * scale).round() as i32,
            (init_h * scale).round() as i32,
        );

        let reduce_motion = !crate::win32_sys::dwm::client_area_animations_enabled();
        Ok(Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            active_tab: MainTab::Overview,
            user_locked_width_dp: None,
            width_dp: init_w,
            height_dp: init_h,
            scroll_y: 0.0,
            scroll_anim: scroll_anim::ScrollAnimState::new(),
            quota_anim: overview_quota_anim::OverviewQuotaAnimState::new(),
            overlay_anim: overlay_anim::OverlayAnimState::new(),
            #[cfg(test)]
            allow_motion_in_test: false,
            content_h: 0.0,
            hover_pos: None,
            hover_is_clickable: false,
            scroll_dragging: false,
            scroll_drag_anchor_y: 0.0,
            scroll_drag_start_y: 0.0,
            min_state: ControlState::Normal,
            max_state: ControlState::Normal,
            close_state: ControlState::Normal,
            last_chrome_theme: Some((is_dark, crate::state_dashboard::PaletteId::Blue)),
            anim: anim::MainAnimState::new(reduce_motion),
            sidebar: sidebar_anim::SidebarState::new(false, init_w as f32),
            tooltip_warmup_until: None,
            focus_zone: input::FocusZone::None,
            sidebar_collapsed_dirty: None,
            last_anim_tick: None,
            overview: OverviewTabState::default(),
            tokens: TokensTabState::default(),
            history: HistoryTabState::default(),
            settings: SettingsState::with_reduced_motion(reduce_motion),
            export_feedback: None,
            pending_hotkey_refresh: false,
            pending_hotkey_tab: None,
            pending_hotkey_toggle_theme: false,
            pending_scroll_to_bottom: false,
            pending_key_action: None,
            edit_host: EditHost::new(),
            edits_buf: Vec::with_capacity(16),
            data_dir: None,
            hits: Vec::with_capacity(64),
            texts: Vec::with_capacity(128),
            overlay_texts: Vec::with_capacity(32),
            overlay_popup_scroll: 0.0,
            last_overlay_popup_rect: None,
            last_overlay_popup_max_scroll: 0.0,
            snapshot_received_at: Instant::now(),
            agent_clock_armed: false,
            agent_phase_armed: false,
            is_resizing: false,
            #[cfg(feature = "bench-harness")]
            last_resize_paint_ms: 0.0,
            slow_anim_frames: 0,
            anim_backed_off: false,
            last_overlay_rects_px: [[0; 4]; 8],
            last_overlay_rects_len: 0,
            phase_slots: crate::render::agent_phase_anim::PhaseSlotList::new(),
        })
    }

    #[allow(dead_code)]
    pub fn window(&self) -> &Win32Window {
        &self.win
    }

    pub fn hwnd_key(&self) -> usize {
        self.win.hwnd_key()
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    #[cfg(feature = "bench-harness")]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    #[cfg(test)]
    pub(crate) fn top_bottom_row_alpha_stats(&self) -> Option<crate::surfaces::RowAlphaStats> {
        self.backing.top_bottom_row_alpha_stats()
    }

    pub const fn size_dp(&self) -> (f64, f64) {
        (self.width_dp, self.height_dp)
    }

    #[cfg(test)]
    pub(crate) fn apply_hit_for_test(
        &mut self,
        hit: controls::HitAction,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> MainWindowAction {
        actions::apply_hit_action(self, hit, 0.0, state, renderer)
    }

    #[cfg(test)]
    pub(crate) const fn scroll_pair_for_test(&self) -> (f32, f32) {
        (self.scroll_y, self.scroll_anim.value())
    }

    #[cfg(test)]
    pub(crate) fn set_scroll_pair_for_test(&mut self, y: f32, anim: f32) {
        self.scroll_y = y;
        self.scroll_anim.snap(anim);
    }

    #[cfg(test)]
    pub(crate) fn seed_select_cache_for_test(&mut self, p: overlay::LaidOutSelectPopup) {
        self.overlay_anim.seed_select_cache_for_test(p);
    }

    #[cfg(test)]
    pub(crate) const fn has_select_cache_for_test(&self) -> bool {
        self.overlay_anim.has_select_cache()
    }

    #[cfg(test)]
    pub(crate) fn on_size_for_test(
        &mut self,
        w_px: i32,
        h_px: i32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        body_clip::handle_on_size(self, w_px, h_px, state, renderer);
    }

    pub fn rect(&self) -> (i32, i32, i32, i32) {
        self.win.get_rect()
    }

    pub fn move_to(&self, x: i32, y: i32) {
        let (l, t, r, b) = self.win.get_rect();
        self.win.set_position(x, y, (r - l).max(1), (b - t).max(1));
    }

    pub fn is_titlebar_drag_zone(&self, x_px: i32, y_px: i32) -> bool {
        render_sync::is_titlebar_drag_zone(self, x_px, y_px)
    }

    pub fn on_size(&mut self, w_px: i32, h_px: i32, state: &ViewState, renderer: &SharedRenderer) {
        body_clip::handle_on_size(self, w_px, h_px, state, renderer);
    }

    /// Switch tab respecting manual resize width lock (`max(locked_w, target_min_w)`).
    pub fn switch_tab(
        &mut self,
        tab: MainTab,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.switch_tab_inner(tab, state, renderer, true)
    }

    pub(crate) fn shell_layout(&self) -> sidebar::ShellLayout {
        sidebar::ShellLayout::compute_with_resize(
            self.width_dp as f32,
            self.height_dp as f32,
            self.sidebar.width_dp(),
            self.sidebar.target_width_dp(),
            self.active_tab,
            self.is_resizing,
        )
    }

    pub(crate) fn switch_tab_animated(
        &mut self,
        tab: MainTab,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.switch_tab_inner(tab, state, renderer, false)
    }

    pub(super) fn switch_tab_inner(
        &mut self,
        tab: MainTab,
        state: &ViewState,
        renderer: &SharedRenderer,
        snap_nav: bool,
    ) -> Result<(), String> {
        let prev_tab = self.active_tab;
        let prev_idx = MainTab::ALL
            .iter()
            .position(|t| *t == prev_tab)
            .unwrap_or(0);
        let nav_idx = MainTab::ALL.iter().position(|t| *t == tab).unwrap_or(0);
        let instant = snap_nav || self.should_snap_instant();
        if prev_tab != tab {
            self.settings.revealed_fields.clear();
            self.settings.vault_status.cancel_clear();
        }
        if (prev_tab == MainTab::Hookup) != (tab == MainTab::Hookup) {
            self.settings
                .invalidate_hookup_models_fetch(self.data_dir.as_deref());
            self.settings.reset_hookup_dd_scroll();
        }
        if tab != MainTab::Overview {
            self.kill_agent_clock_timer();
            self.kill_agent_phase_timer();
            self.phase_slots.clear();
            self.quota_anim.snap_all();
        }
        self.active_tab = tab;
        self.sidebar.focus_slot = nav_idx as u8;
        self.anim.set_nav_target(nav_idx, instant);
        let target_has_edits = matches!(tab, MainTab::Settings | MainTab::Hookup);
        if !target_has_edits || prev_tab != tab {
            self.edit_host.hide_all();
        }
        let focused_edit = if prev_tab == tab {
            self.edit_host.focused_field_id()
        } else {
            None
        };
        if prev_tab != tab {
            let _ = self.sidebar.take_pre_transition_focus();
            if self.sidebar.begin_tab_enter(
                prev_idx,
                nav_idx,
                target_has_edits,
                focused_edit,
                instant,
            ) {
                self.edit_host.hide_all();
            }
        }
        self.scroll_y = 0.0;
        self.scroll_anim.snap(0.0);
        self.overlay_anim.clear_select_cache();
        if self.scroll_dragging {
            self.scroll_dragging = false;
            crate::win32_sys::tray_sys::release_mouse_capture();
        }
        self.close_any_dropdown();

        let (min_w, min_h) = tab.min_size_dp();
        let scale = self.win.dpi_scale();
        self.win.set_min_track_size(
            (min_w * scale).round() as i32,
            (min_h * scale).round() as i32,
        );

        let next_w = compute_tab_width_dp(self.width_dp, self.user_locked_width_dp, tab);
        let next_h = self.height_dp.max(min_h);
        if (next_w - self.width_dp).abs() > 0.5 || (next_h - self.height_dp).abs() > 0.5 {
            self.width_dp = next_w;
            self.height_dp = next_h;
            self.sidebar
                .sync_window_width(next_w as f32, false, instant);
            self.win.resize(
                (next_w * scale).round() as i32,
                (next_h * scale).round() as i32,
            );
        }
        if self.visible {
            self.render(state, renderer)?;
        }
        Ok(())
    }

    // `hide()` lives in `render_sync.rs`, agent clock helpers in `overview_agents.rs`.

    pub(super) fn should_snap_instant(&self) -> bool {
        #[cfg(test)]
        if self.allow_motion_in_test && !self.anim.reduce_motion() {
            return false;
        }
        anim::should_snap_instant(self.anim.reduce_motion())
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        self.render_inner(state, renderer, true)
    }

    #[cfg(test)]
    pub(crate) fn visible_edit_rects(&self) -> Vec<(u16, (i32, i32, i32, i32))> {
        self.edit_host.visible_edit_rects()
    }

    #[cfg(test)]
    pub(crate) fn password_edit_frame_covers_eye_toggle(&self) -> bool {
        let scale = self.win.dpi_scale().max(0.5) as f32;
        self.edits_buf
            .iter()
            .filter(|s| s.password && s.visible)
            .all(|s| s.frame_w_px as f32 > s.w_px as f32 + 16.0 * scale + 10.0)
            && self.edits_buf.iter().any(|s| s.password && s.visible)
    }

    pub fn take_hotkey_refresh(&mut self) -> bool {
        std::mem::take(&mut self.pending_hotkey_refresh)
    }

    pub fn take_hotkey_tab(&mut self) -> Option<MainTab> {
        self.pending_hotkey_tab.take()
    }

    pub fn take_hotkey_toggle_theme(&mut self) -> bool {
        std::mem::take(&mut self.pending_hotkey_toggle_theme)
    }

    pub fn take_pending_key_action(&mut self) -> Option<controls::HitAction> {
        self.pending_key_action.take()
    }

    pub fn take_sidebar_collapsed_dirty(&mut self) -> Option<bool> {
        self.sidebar_collapsed_dirty.take()
    }

    pub(super) fn viewport_h(&self) -> f32 {
        self.shell_layout().viewport_h()
    }
}
pub(crate) use crate::main_window::action_types::track_sub_transition;
pub(crate) use crate::main_window::widgets::seg_group_of;

pub use crate::main_window::body_clip::compute_tab_width_dp;
