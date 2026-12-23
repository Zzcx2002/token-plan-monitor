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
use crate::win32_sys::edit_host::is_shift_down;
#[cfg(feature = "bench-harness")]
use crate::win32_sys::edit_host::EditHostStats;

impl MainWindowSurface {
    pub fn set_data_dir(&mut self, dir: std::path::PathBuf) {
        self.settings.hydrate_from_data_dir(&dir);
        self.data_dir = Some(dir);
    }

    #[cfg(feature = "bench-harness")]
    pub fn edit_host_stats(&self) -> EditHostStats {
        self.edit_host.stats()
    }

    pub fn select_settings_subtab(
        &mut self,
        idx: usize,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.settings.active_subtab = idx.min(4);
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

    pub fn on_shake_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if self.settings.is_shake_active() && self.visible {
            let _ = self.render(state, renderer);
        } else {
            self.win.kill_timer(crate::main_window::MAIN_SHAKE_TIMER_ID);
        }
    }

    pub fn scroll_edit_into_view(&mut self, field_id: u16, body_y: f32, scale: f32) -> bool {
        let Some(spec) = self.edits_buf.iter().find(|s| s.id == field_id) else {
            return false;
        };
        let prev = self.scroll_y;
        let fy_dp = spec.y_px as f32 / scale.max(0.5);
        let vh = self.viewport_h();
        let vp_bot = body_y + vh;
        let max_scroll = (self.content_h - vh).max(0.0);
        if fy_dp < body_y + 12.0 {
            self.scroll_y = (self.scroll_y - (body_y + 12.0 - fy_dp)).clamp(0.0, max_scroll);
        } else if fy_dp + 44.0 > vp_bot {
            self.scroll_y = (self.scroll_y + (fy_dp + 44.0 - vp_bot)).clamp(0.0, max_scroll);
        }
        (self.scroll_y - prev).abs() > 0.5
    }

    pub fn sync_settings_edits_and_shake(&mut self, body_y: f32, scale: f32) -> Option<u16> {
        self.edit_host
            .sync_fields(self.win.hwnd(), &self.edits_buf, scale);
        let mut focus_after_rerender = None;
        if let Some(fid) = self.settings.pending_focus_field.take() {
            if self.scroll_edit_into_view(fid, body_y, scale) {
                focus_after_rerender = Some(fid);
            } else {
                let _ = self.edit_host.focus_field(fid);
            }
        }
        if self.settings.is_shake_active() {
            self.win
                .set_timer(crate::main_window::MAIN_SHAKE_TIMER_ID, 24);
        } else {
            self.win.kill_timer(crate::main_window::MAIN_SHAKE_TIMER_ID);
        }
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
        // VK_ESCAPE closes any open dropdown before hiding the window (0ms feedback).
        if vk == 0x1B {
            if self.close_any_dropdown() {
                return true;
            }
            self.hide();
            return false;
        }
        // Global shortcuts: F5 (0x74) / Ctrl+R (0x52) refresh, Ctrl+1..4 switch tab.
        let ctrl_down = crate::win32_sys::edit_host::is_ctrl_down();
        if vk == 0x74 || (ctrl_down && vk == 0x52) {
            self.pending_hotkey_refresh = true;
            return true;
        }
        if ctrl_down && (0x31..=0x34).contains(&vk) {
            let idx = (vk - 0x31) as usize;
            if let Some(&tab) = MainTab::ALL.get(idx) {
                self.pending_hotkey_tab = Some(tab);
                return true;
            }
        }
        if vk == 0x09 && self.active_tab == MainTab::Settings {
            let backwards = is_shift_down();
            if let Some(cur_id) = self.edit_host.focused_field_id() {
                if !self.edits_buf.is_empty() {
                    let order: Vec<u16> = self.edits_buf.iter().map(|s| s.id).collect();
                    if let Some(pos) = order.iter().position(|id| *id == cur_id) {
                        let next_pos = if backwards {
                            (pos + order.len() - 1) % order.len()
                        } else {
                            (pos + 1) % order.len()
                        };
                        let next_id = order[next_pos];
                        if self.edit_host.focus_field(next_id) {
                            return true;
                        }
                        let scale = self.win.dpi_scale().max(0.5) as f32;
                        if self.scroll_edit_into_view(next_id, 78.0, scale) {
                            self.settings.pending_focus_field = Some(next_id);
                            return true;
                        }
                    }
                }
            }
            return self.edit_host.cycle_focus(backwards);
        }
        false
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MainWindowAction {
    None,
    Hide,
    ToggleTheme,
    SetTheme(String),
    ToggleCardStyle,
    ToggleTopmost,
    RefreshNow,
    HistoryAccountChanged(Option<String>),
    PrefsSaved {
        default_show_card: bool,
        retention_days: u32,
    },
    HookupMenu,
    FetchModelsAsync {
        gen: u64,
        base_url: String,
        api_key: String,
    },
    ProbeAgentsAsync {
        gen: u64,
    },
    ExportReady {
        kind: String,
        contents: String,
    },
}

pub(super) fn apply_hit_action(
    mw: &mut MainWindowSurface,
    hit: HitAction,
    y_dp: f32,
    state: &ViewState,
    renderer: &SharedRenderer,
) -> MainWindowAction {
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
        HitAction::SwitchTab(t) => {
            let _ = mw.switch_tab(t, state, renderer);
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
                mw.settings.apply_plan_to_hookup(&acc.brand_id, Some(&cli));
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
                mw.tokens.session_baseline = m3
                    .token_stats
                    .models
                    .iter()
                    .map(|m| (m.model_key.clone(), m.dims))
                    .collect();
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
        HitAction::ExportTokenCsv => MainWindowAction::ExportReady {
            kind: "token_stats.csv".to_string(),
            contents: mw.tokens.export_csv(state),
        },
        HitAction::ToggleSparklineMode(m) => {
            mw.tokens.sparkline_mode = m;
            MainWindowAction::None
        }
        HitAction::SelectHistoryMode(m) => {
            mw.history.mode = m;
            mw.history.table_scroll_row = 0;
            mw.history.metric_dropdown_open = false;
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
        HitAction::ToggleTopmost => MainWindowAction::ToggleTopmost,
        HitAction::ScrollbarTrack => {
            let vh = mw.viewport_h().max(1.0);
            let max_s = (mw.content_h - vh).max(0.0);
            let body_y =
                tpm_core::presentation::chrome_button_size(mw.width_dp).height_dp as f32 + 48.0;
            if max_s > 0.0 {
                let frac = ((y_dp - body_y) / vh).clamp(0.0, 1.0);
                mw.scroll_y = (frac * max_s).clamp(0.0, max_s);
            }
            mw.scroll_dragging = true;
            mw.scroll_drag_anchor_y = y_dp;
            mw.scroll_drag_start_y = mw.scroll_y;
            MainWindowAction::None
        }
        other => {
            if let Some(eff) = dispatch_settings_hit(
                &mut mw.settings,
                &other,
                mw.data_dir.as_deref(),
                mw.win.hwnd(),
            ) {
                match eff {
                    SettingsEffect::ResetScroll => {
                        mw.scroll_y = 0.0;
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
                    SettingsEffect::FetchModelsAsync {
                        gen,
                        base_url,
                        api_key,
                    } => MainWindowAction::FetchModelsAsync {
                        gen,
                        base_url,
                        api_key,
                    },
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

/// Update tooltip & chart crosshair hover state; returns `true` when repaint is needed.
pub(super) fn update_hover_state(
    mw: &mut MainWindowSurface,
    x: f32,
    y: f32,
    prev_pos: Option<(f32, f32)>,
) -> bool {
    let prev_tip = prev_pos.and_then(|(px, py)| {
        mw.hits
            .iter()
            .rev()
            .find(|r| r.contains(px, py) && r.tooltip.is_some())
            .and_then(|r| r.tooltip.clone())
    });
    let next_tip = mw
        .hits
        .iter()
        .rev()
        .find(|r| r.contains(x, y) && r.tooltip.is_some())
        .and_then(|r| r.tooltip.clone());
    let chart_dirty = match mw.active_tab {
        MainTab::Tokens => {
            let prev = mw.tokens.hover_x_dp;
            mw.tokens.hover_x_dp = next_tip.as_ref().map(|_| x);
            prev != mw.tokens.hover_x_dp
        }
        MainTab::History => {
            let prev = mw.history.hover_x_dp;
            mw.history.hover_x_dp = next_tip.as_ref().map(|_| x);
            prev != mw.history.hover_x_dp
        }
        _ => false,
    };
    chart_dirty || prev_tip != next_tip
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::main_window::compute_tab_width_dp;
    use crate::surfaces::SharedRenderer;

    #[test]
    fn width_lock_preserves_manual_width_across_tab_switches() {
        assert_eq!(
            compute_tab_width_dp(600.0, Some(720.0), MainTab::Overview),
            720.0
        );
        assert_eq!(
            compute_tab_width_dp(600.0, Some(400.0), MainTab::Tokens),
            520.0
        );
        assert_eq!(
            compute_tab_width_dp(400.0, Some(400.0), MainTab::Settings),
            600.0
        );
        assert_eq!(compute_tab_width_dp(380.0, None, MainTab::History), 480.0);
    }

    #[test]
    fn hover_move_sets_crosshair_and_leave_clears_it() -> Result<(), String> {
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let (r, st) = (
            SharedRenderer::new(),
            crate::state::fixture_m3_view_state(true),
        );
        let mut mw = MainWindowSurface::new(40, 40, None, true)?;
        mw.open_tab(MainTab::History, None, &st, &r)?;
        let (tx, ty) = mw
            .hits
            .iter()
            .find(|h| h.tooltip.is_some())
            .map(|h| (h.x + h.w * 0.5, h.y + h.h * 0.5))
            .ok_or("missing tooltip")?;
        let s = mw.win.dpi_scale() as f32;
        mw.on_mouse_move((tx * s) as i32, (ty * s) as i32, &st, &r);
        assert!(mw.history.hover_x_dp.is_some());
        mw.on_mouse_leave(&st, &r);
        assert!(mw.history.hover_x_dp.is_none() && mw.hover_pos.is_none());
        mw.hide();
        Ok(())
    }
}
