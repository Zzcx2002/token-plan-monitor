#![forbid(unsafe_code)]

//! Click hit-action dispatch for `MainWindowSurface` (isolated to keep `mod.rs <= 550 LOC`).

use std::time::{Duration, Instant};

use crate::main_window::controls::HitAction;
use crate::main_window::settings::dispatch::{dispatch_settings_hit, SettingsEffect};
use crate::main_window::MainWindowSurface;
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::surfaces::SharedRenderer;
use crate::win32_sys::clipboard::set_clipboard_text;
#[cfg(feature = "bench-harness")]
use crate::win32_sys::edit_host::EditHostStats;

impl MainWindowSurface {
    pub fn set_data_dir(&mut self, dir: std::path::PathBuf) {
        self.settings.hydrate_from_data_dir(&dir);
        self.data_dir = Some(dir);
    }

    pub fn restore_sidebar_collapsed(&mut self, collapsed: bool) {
        self.sidebar =
            crate::main_window::sidebar_anim::SidebarState::new(collapsed, self.width_dp as f32);
    }

    pub(crate) fn toggle_sidebar_user(&mut self) {
        let work = crate::win32_sys::tray_sys::monitor_work_area_for_window(self.win.hwnd());
        let scale = self.win.dpi_scale().max(0.5);
        let max_w_dp = ((work.2 - work.0).max(1) as f64 / scale) as f32;
        let edit_focus = self.edit_host.focused_field_id().is_some();
        let instant = self.should_snap_instant();
        let out =
            self.sidebar
                .toggle_user_collapsed(self.width_dp as f32, max_w_dp, edit_focus, instant);
        self.sidebar_collapsed_dirty = Some(out.user_collapsed);
        if self.sidebar.effective_collapsed() && self.sidebar.focus_slot >= 8 {
            self.sidebar.focus_slot = 7;
        }
        if let Some(target_w) = out.widen_window_to_dp {
            self.width_dp = f64::from(target_w);
            if let Some(locked) = &mut self.user_locked_width_dp {
                *locked = locked.max(f64::from(target_w));
            }
            self.win.resize(
                (self.width_dp * scale).round() as i32,
                (self.height_dp * scale).round() as i32,
            );
            self.clamp_to_work_area(work);
        }
        if self.sidebar.edits_deferred()
            && matches!(self.active_tab, MainTab::Settings | MainTab::Hookup)
        {
            self.sidebar.defer_edits(self.edit_host.focused_field_id());
            self.edit_host.hide_all();
        }
    }

    #[cfg(feature = "bench-harness")]
    pub fn edit_host_stats(&self) -> EditHostStats {
        self.edit_host.stats()
    }

    #[cfg_attr(not(any(test, feature = "bench-harness")), allow(dead_code))]
    pub fn select_settings_subtab(
        &mut self,
        idx: usize,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.settings.active_subtab = idx.min(3);
        self.edit_host.hide_all();
        self.scroll_y = 0.0;
        if self.visible {
            self.render(state, renderer)?;
        }
        Ok(())
    }

    pub fn on_edit_changed(&mut self, id: u16) {
        if let Some(val) = self.edit_host.read_text(id) {
            self.settings.update_edit_value(id, val);
        }
    }

    pub fn set_export_feedback(&mut self, msg: String, is_err: bool) {
        self.export_feedback = Some((msg, is_err, Instant::now() + Duration::from_millis(4000)));
        self.win
            .set_timer(crate::main_window::MAIN_TOAST_TIMER_ID, 4050);
    }

    pub fn on_toast_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        self.win.kill_timer(crate::main_window::MAIN_TOAST_TIMER_ID);
        self.export_feedback = None;
        if self.visible {
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_copy_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        let now = Instant::now();
        let mut redraw = false;
        if self.tokens.copied_until.is_some_and(|t| now >= t) {
            self.tokens.copied_until = None;
            redraw |= self.active_tab == MainTab::Tokens;
        }
        if self
            .overview
            .feedback
            .as_ref()
            .is_some_and(|(_, t)| now >= *t)
        {
            self.overview.feedback = None;
            redraw |= self.active_tab == MainTab::Overview;
        }
        let next_rem = [
            self.tokens.copied_until,
            self.overview.feedback.as_ref().map(|(_, t)| *t),
        ]
        .into_iter()
        .flatten()
        .map(|t| t.saturating_duration_since(now).as_millis() as u32)
        .min();
        if let Some(ms) = next_rem {
            self.win.set_timer(
                crate::main_window::MAIN_COPY_TIMER_ID,
                ms.saturating_add(50),
            );
        } else {
            self.win.kill_timer(crate::main_window::MAIN_COPY_TIMER_ID);
        }
        if self.visible && redraw {
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_shake_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        self.win.kill_timer(crate::main_window::MAIN_SHAKE_TIMER_ID);
        self.on_anim_timer(state, renderer);
    }

    pub fn scroll_edit_into_view(
        &mut self,
        field_id: u16,
        viewport_top_dp: f32,
        scale: f32,
    ) -> bool {
        let Some(spec) = self.edits_buf.iter().find(|s| s.id == field_id) else {
            return false;
        };
        let prev = self.scroll_y;
        let fy_dp = spec.y_px as f32 / scale.max(0.5);
        let vp_bot = self.body_y_dp() + self.viewport_h();
        let max_scroll = (self.content_h - self.viewport_h()).max(0.0);
        if fy_dp < viewport_top_dp + 4.0 {
            self.scroll_y =
                (self.scroll_y - (viewport_top_dp + 4.0 - fy_dp)).clamp(0.0, max_scroll);
        } else if fy_dp + 44.0 > vp_bot {
            self.scroll_y = (self.scroll_y + (fy_dp + 44.0 - vp_bot)).clamp(0.0, max_scroll);
        }
        (self.scroll_y - prev).abs() > 0.5
    }

    pub fn sync_settings_edits_and_shake(&mut self, vp_top: f32, scale: f32) -> Option<u16> {
        self.edit_host
            .sync_fields(self.win.hwnd(), &self.edits_buf, scale);
        let mut focus_after_rerender = None;
        if let Some(fid) = self.settings.pending_focus_field.take() {
            let _ = self.scroll_edit_into_view(fid, vp_top, scale);
            focus_after_rerender = Some(fid);
        }
        self.win.kill_timer(crate::main_window::MAIN_SHAKE_TIMER_ID);
        self.sync_anim_timer(scale);
        focus_after_rerender
    }

    pub fn ensure_agent_probe_fresh(&mut self) -> Option<u64> {
        let ttl = std::time::Duration::from_secs(
            crate::main_window::settings::page_agents::PROBE_CACHE_TTL_SECS,
        );
        if self.settings.needs_agent_probe(ttl) {
            self.settings.probe_gen = self.settings.probe_gen.saturating_add(1);
            self.settings.probe_in_flight = true;
            return Some(self.settings.probe_gen);
        }
        None
    }

    pub fn close_any_dropdown(&mut self) -> bool {
        let had = self.overview.plan_dropdown_open
            || self.overview.hookup_menu_for.is_some()
            || self.tokens.source_dropdown_open
            || self.tokens.model_dropdown_open
            || self.history.metric_dropdown_open
            || self.history.account_dropdown_open;
        self.overview.plan_dropdown_open = false;
        self.overview.hookup_menu_for = None;
        self.tokens.source_dropdown_open = false;
        self.tokens.model_dropdown_open = false;
        self.history.metric_dropdown_open = false;
        self.history.account_dropdown_open = false;
        had
    }

    pub fn on_key_down(&mut self, vk: u16) -> bool {
        crate::main_window::input::handle_key_down(self, vk)
    }
}

pub(super) use crate::main_window::action_types::update_hover_state;
pub use crate::main_window::action_types::MainWindowAction;

#[inline(never)]
pub(super) fn apply_hit_action(
    mw: &mut MainWindowSurface,
    hit: HitAction,
    _y_dp: f32,
    state: &ViewState,
    renderer: &SharedRenderer,
) -> MainWindowAction {
    crate::main_window::anim::track_sub_transition(mw, &hit);
    match hit {
        HitAction::ChromeMinimize => {
            mw.win.minimize();
            MainWindowAction::None
        }
        HitAction::ChromeMaximize => {
            if mw.win.is_maximized() {
                mw.win.restore();
            } else {
                mw.win.maximize();
            }
            MainWindowAction::None
        }
        HitAction::ChromeClose => MainWindowAction::Hide,
        HitAction::ChromeTheme => MainWindowAction::ToggleTheme,
        HitAction::ToggleSidebar => {
            mw.toggle_sidebar_user();
            MainWindowAction::None
        }
        HitAction::OpenAboutPrefs => {
            mw.settings.active_subtab = 2;
            mw.pending_scroll_to_bottom = true;
            let _ = mw.switch_tab_inner(MainTab::Settings, state, renderer, false);
            MainWindowAction::None
        }
        HitAction::SwitchTab(t) => {
            let _ = mw.switch_tab_inner(t, state, renderer, false);
            MainWindowAction::None
        }
        HitAction::SelectPlan(p) => {
            mw.overview.selected_plan = p;
            mw.overview.plan_dropdown_open = false;
            mw.overview.hookup_menu_for = None;
            MainWindowAction::None
        }
        HitAction::SelectOverviewMode(m) => {
            mw.overview.overview_mode = m;
            MainWindowAction::None
        }
        HitAction::ToggleOverviewSort => {
            mw.overview.sort_by_headroom = !mw.overview.sort_by_headroom;
            MainWindowAction::None
        }
        HitAction::RefreshNow => MainWindowAction::RefreshNow,
        HitAction::CopyDiagnostics => {
            let diag = format!(
                "Token Plan Monitor | plans={} | metered={} | agents={} | updated={} | tab={}",
                state.accounts.len(),
                state.metered.accounts.len(),
                state.agents.len() + state.agent_overflow,
                state.updated_label,
                mw.active_tab.id(),
            );
            let ok = set_clipboard_text(mw.win.hwnd(), &diag).is_ok();
            mw.overview.feedback = Some((
                if ok {
                    "已复制脱敏诊断摘要".to_string()
                } else {
                    "复制诊断摘要失败".to_string()
                },
                Instant::now() + Duration::from_millis(2000),
            ));
            mw.win
                .set_timer(crate::main_window::MAIN_COPY_TIMER_ID, 2050);
            MainWindowAction::None
        }
        HitAction::TogglePlanDropdown => {
            mw.overview.plan_dropdown_open = !mw.overview.plan_dropdown_open;
            MainWindowAction::None
        }
        HitAction::HookupMenu(idx) => {
            mw.overview.hookup_menu_for = if mw.overview.hookup_menu_for == Some(idx) {
                None
            } else {
                Some(idx)
            };
            MainWindowAction::None
        }
        HitAction::HookupMenuTarget(idx, cli) => {
            mw.overview.hookup_menu_for = None;
            if let Some(acc) = state.accounts.get(idx) {
                if let Some(p) = mw
                    .settings
                    .plan_accounts
                    .iter()
                    .find(|p| p.account_id == acc.id)
                    .cloned()
                {
                    mw.settings.apply_plan_account_to_hookup(
                        &p,
                        Some(&cli),
                        mw.data_dir.as_deref(),
                    );
                } else {
                    mw.settings.apply_plan_to_hookup(
                        &acc.brand_id,
                        Some(&cli),
                        mw.data_dir.as_deref(),
                    );
                }
            }
            mw.scroll_y = 0.0;
            MainWindowAction::HookupMenu
        }
        HitAction::ToggleMeteredBreakdown => {
            mw.overview.metered_expanded = !mw.overview.metered_expanded;
            MainWindowAction::None
        }
        HitAction::JumpModelTokens(mk) => {
            let _ = mw.open_tab(MainTab::Tokens, Some(mk), state, renderer);
            MainWindowAction::None
        }
        HitAction::ToggleAgentExpandAll => {
            mw.overview.agents_expand_all = !mw.overview.agents_expand_all;
            MainWindowAction::None
        }
        HitAction::ToggleSubagentExpand(gid) => {
            if !mw.overview.expanded_subagents.remove(&gid) {
                mw.overview.expanded_subagents.insert(gid);
            }
            MainWindowAction::None
        }
        HitAction::ToggleGroupCollapse(gid) => {
            if !mw.overview.collapsed_groups.remove(&gid) {
                mw.overview.collapsed_groups.insert(gid);
            }
            MainWindowAction::None
        }
        HitAction::OpenAgentsSettings => {
            mw.settings.active_subtab = 3;
            let _ = mw.switch_tab(MainTab::Settings, state, renderer);
            MainWindowAction::None
        }
        HitAction::SelectTokenRange(r) => {
            mw.tokens.range = r;
            MainWindowAction::None
        }
        HitAction::ToggleTokenCurrency => {
            mw.tokens.currency_usd = !mw.tokens.currency_usd;
            MainWindowAction::None
        }
        HitAction::ToggleTokenSourceDropdown => {
            mw.tokens.source_dropdown_open = !mw.tokens.source_dropdown_open;
            mw.tokens.model_dropdown_open = false;
            MainWindowAction::None
        }
        HitAction::SelectTokenSource(id) => {
            mw.tokens.source_id = id;
            mw.tokens.source_dropdown_open = false;
            MainWindowAction::None
        }
        HitAction::ToggleTokenModelDropdown => {
            mw.tokens.model_dropdown_open = !mw.tokens.model_dropdown_open;
            mw.tokens.source_dropdown_open = false;
            MainWindowAction::None
        }
        HitAction::SelectTokenModel(m) => {
            mw.tokens.model_filter = m;
            mw.tokens.model_dropdown_open = false;
            MainWindowAction::None
        }
        HitAction::SelectTokenSort(s) => {
            mw.tokens.sort = s;
            MainWindowAction::None
        }
        HitAction::ResetTokenSession => {
            if let Some(m3) = state.m3.as_ref() {
                mw.tokens.session_baseline.clear();
                for m in &m3.token_stats.models {
                    mw.tokens
                        .session_baseline
                        .insert(m.model_key.clone(), m.dims);
                }
            }
            MainWindowAction::None
        }
        HitAction::ClearTokenModelFilter => {
            mw.tokens.model_filter = None;
            mw.tokens.source_id = "all".to_string();
            MainWindowAction::None
        }
        HitAction::CopyTokenSummary => {
            let text = mw.tokens.summary_text(state);
            if let Err(err) = set_clipboard_text(mw.win.hwnd(), &text) {
                mw.set_export_feedback(format!("复制失败：{err}"), true);
            } else {
                mw.tokens.copied_until = Some(Instant::now() + Duration::from_millis(1500));
                mw.win
                    .set_timer(crate::main_window::MAIN_COPY_TIMER_ID, 1550);
            }
            MainWindowAction::None
        }
        HitAction::ExportTokenCsv => {
            let contents = mw.tokens.export_csv(state);
            if contents.is_empty() {
                mw.set_export_feedback("当前筛选范围内无 Token 数据可导出".to_string(), true);
                MainWindowAction::None
            } else {
                MainWindowAction::ExportReady {
                    kind: "token_stats.csv".to_string(),
                    contents,
                }
            }
        }
        HitAction::ToggleSparklineMode(m) => {
            mw.tokens.sparkline_mode = m;
            MainWindowAction::None
        }
        HitAction::SelectHistoryMode(m) => {
            mw.history.mode = m;
            mw.history.table_scroll_row = 0;
            mw.history.metric_dropdown_open = false;
            mw.history.account_dropdown_open = false;
            let max_col = if m == crate::state_m3::HistoryMode::Plans {
                3
            } else {
                4
            };
            mw.history.sort_col = mw.history.sort_col.min(max_col);
            MainWindowAction::None
        }
        HitAction::SelectHistoryRange(r) => {
            mw.history.range = r;
            mw.history.table_scroll_row = 0;
            MainWindowAction::None
        }
        HitAction::SelectHistoryWindowKind(wk) => {
            mw.history.window_kind = wk;
            mw.history.table_scroll_row = 0;
            MainWindowAction::None
        }
        HitAction::ToggleHistoryCurrency => {
            mw.history.currency_usd = !mw.history.currency_usd;
            MainWindowAction::None
        }
        HitAction::ToggleHistoryMetricDropdown => {
            mw.history.metric_dropdown_open = !mw.history.metric_dropdown_open;
            MainWindowAction::None
        }
        HitAction::SelectHistoryMetric(m) => {
            mw.history.metric = m;
            mw.history.metric_dropdown_open = false;
            MainWindowAction::None
        }
        HitAction::ToggleHistoryAccountDropdown => {
            mw.history.account_dropdown_open = !mw.history.account_dropdown_open;
            MainWindowAction::None
        }
        HitAction::SelectHistoryAccount(acc) => {
            mw.history.account_dropdown_open = false;
            mw.history.table_scroll_row = 0;
            if mw.history.mode == crate::state_m3::HistoryMode::Plans {
                mw.history.account_filter = acc.clone();
                MainWindowAction::HistoryAccountChanged(acc)
            } else {
                mw.history.metered_account_filter = acc;
                MainWindowAction::None
            }
        }
        HitAction::ToggleHistoryTable => {
            mw.history.table_open = !mw.history.table_open;
            MainWindowAction::None
        }
        HitAction::SortHistoryTable(col) => {
            if mw.history.sort_col == col {
                mw.history.sort_asc = !mw.history.sort_asc;
            } else {
                mw.history.sort_col = col;
                mw.history.sort_asc = true;
            }
            MainWindowAction::None
        }
        HitAction::ExportHistoryCsv => MainWindowAction::ExportReady {
            kind: "history.csv".to_string(),
            contents: mw.history.export_csv(state),
        },
        HitAction::ExportHistoryJson => MainWindowAction::ExportReady {
            kind: "history.json".to_string(),
            contents: mw.history.export_json(state),
        },
        HitAction::ToggleCardStyle => MainWindowAction::ToggleCardStyle,
        HitAction::ToggleTopmost => {
            let instant = mw.should_snap_instant();
            mw.anim.set_toggle(
                crate::main_window::anim::hit_action_key(&HitAction::ToggleTopmost),
                !state.top_most,
                instant,
            );
            MainWindowAction::ToggleTopmost
        }
        HitAction::ScrollbarTrack => MainWindowAction::None,
        other => {
            let instant = mw.should_snap_instant();
            let prev_toggle =
                crate::main_window::settings::dispatch::settings_toggle_state(&mw.settings, &other);
            let section_key = match &other {
                HitAction::SettingsToggleSection(k) => Some(k.as_str()),
                _ => None,
            };
            let proxy_err_forced = section_key == Some("metered:pipeline")
                && state.m3.as_ref().is_some_and(|m| m.proxy_error.is_some());
            if let Some(eff) = dispatch_settings_hit(
                &mut mw.settings,
                &other,
                mw.data_dir.as_deref(),
                mw.win.hwnd(),
            ) {
                if let (Some(prev_on), Some(new_on)) = (
                    prev_toggle,
                    crate::main_window::settings::dispatch::settings_toggle_state(
                        &mw.settings,
                        &other,
                    ),
                ) {
                    if new_on != prev_on {
                        mw.anim.set_toggle(
                            crate::main_window::anim::hit_action_key(&other),
                            new_on,
                            instant,
                        );
                    }
                }
                if let Some(sec_key) = section_key {
                    if !proxy_err_forced {
                        mw.sidebar.trigger_section_anim(
                            crate::main_window::tokens_share::section_anim_key(sec_key),
                            mw.settings.is_expanded(sec_key),
                            instant,
                        );
                    }
                } else if mw.settings.pending_focus_field.is_some() && !mw.sidebar.is_sec_settled()
                {
                    mw.sidebar.trigger_section_anim(0, false, true);
                }
                match eff {
                    SettingsEffect::ResetScroll => {
                        mw.scroll_y = 0.0;
                        MainWindowAction::None
                    }
                    SettingsEffect::OpenHookup => {
                        let _ = mw.switch_tab_inner(MainTab::Hookup, state, renderer, false);
                        MainWindowAction::None
                    }
                    SettingsEffect::SetTheme(pref) => MainWindowAction::SetTheme(pref),
                    SettingsEffect::RefreshNow => MainWindowAction::RefreshNow,
                    SettingsEffect::PrefsSaved {
                        default_show_card,
                        retention_days,
                    } => MainWindowAction::PrefsSaved {
                        default_show_card,
                        retention_days,
                    },
                    SettingsEffect::FetchModelsAsync { gen, req } => {
                        MainWindowAction::FetchModelsAsync { gen, req }
                    }
                    SettingsEffect::ProbeAgentsAsync { gen } => {
                        MainWindowAction::ProbeAgentsAsync { gen }
                    }
                    SettingsEffect::ExportConfig => {
                        let contents = crate::main_window::chrome::build_sanitized_export_json(
                            &mw.settings,
                            mw.data_dir.as_deref(),
                        );
                        MainWindowAction::ExportReady {
                            kind: "config_snapshot.json".to_string(),
                            contents,
                        }
                    }
                    SettingsEffect::None => MainWindowAction::None,
                }
            } else {
                MainWindowAction::None
            }
        }
    }
}
