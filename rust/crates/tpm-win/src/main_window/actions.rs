#![forbid(unsafe_code)]

//! Click hit-action dispatch for `MainWindowSurface` (isolated to keep `mod.rs <= 550 LOC`).

use std::time::{Duration, Instant};

use crate::main_window::controls::HitAction;
use crate::main_window::settings::dispatch::{dispatch_settings_hit, SettingsEffect};
use crate::main_window::{MainWindowAction, MainWindowSurface};
use crate::state::ViewState;
use crate::state_m3::{HistoryMode, MainTab};
use crate::surfaces::SharedRenderer;
use crate::win32_sys::clipboard::set_clipboard_text;
use crate::win32_sys::edit_host::{is_shift_down, EditHostStats};

impl MainWindowSurface {
    pub fn set_data_dir(&mut self, dir: std::path::PathBuf) {
        self.settings.hydrate_from_data_dir(&dir);
        self.data_dir = Some(dir);
    }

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

    pub fn on_key_down(&mut self, vk: u16) -> bool {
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
            MainWindowAction::None
        }
        HitAction::TogglePlanDropdown => {
            mw.overview.plan_dropdown_open = !mw.overview.plan_dropdown_open;
            MainWindowAction::None
        }
        HitAction::HookupMenu(idx) => {
            if let Some(acc) = state.accounts.get(idx) {
                mw.settings.apply_plan_to_hookup(&acc.brand_id, None);
            }
            MainWindowAction::HookupMenu(idx)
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
            mw.tokens.model_filter = None;
            mw.tokens.source_id = "all".to_string();
            MainWindowAction::None
        }
        HitAction::ClearTokenModelFilter => {
            mw.tokens.model_filter = None;
            mw.tokens.source_id = "all".to_string();
            MainWindowAction::None
        }
        HitAction::CopyTokenSummary => {
            let text = mw.tokens.summary_text(state);
            let _ = set_clipboard_text(mw.win.hwnd(), &text);
            mw.tokens.copied_until = Some(Instant::now() + Duration::from_millis(1500));
            mw.win
                .set_timer(crate::main_window::MAIN_COPY_TIMER_ID, 1550);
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
                    SettingsEffect::FetchModelsAsync { base_url, api_key } => {
                        MainWindowAction::FetchModelsAsync { base_url, api_key }
                    }
                    SettingsEffect::ProbeAgentsAsync { gen } => {
                        MainWindowAction::ProbeAgentsAsync { gen }
                    }
                    SettingsEffect::ExportConfig => MainWindowAction::ExportReady {
                        kind: "config_snapshot.json".to_string(),
                        contents: serde_json::json!({
                            "plan_accounts": mw.settings.plan_accounts.len(),
                            "metered_accounts": mw.settings.metered_accounts.len(),
                            "agent_enabled": mw.settings.agent_enabled,
                        })
                        .to_string(),
                    },
                    SettingsEffect::None => MainWindowAction::None,
                }
            } else {
                let _ = HistoryMode::Plans;
                MainWindowAction::None
            }
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_titlebar_and_nav(
    pmut: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<crate::main_window::controls::TextBufItem>,
    hits: &mut Vec<crate::main_window::controls::HitRegion>,
    width_dp: f64,
    w_dp: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
    is_dark: bool,
    active_tab: MainTab,
    close_state: crate::render::canvas::ControlState,
    theme_state: crate::render::canvas::ControlState,
    focused_chrome: Option<&HitAction>,
    is_maximized: bool,
) -> (f32, f32) {
    use crate::main_window::controls::{draw_segmented_bar, push_text, HitRegion};
    use crate::render::canvas::{draw_titlebar_controls, fill_rounded_rect, hex_color};
    use crate::render::icons::{draw_chrome_glyph, ChromeGlyphKind};
    use crate::win32_sys::dwrite::TextRole;
    use tpm_core::presentation::chrome_button_size;

    let cm = chrome_button_size(width_dp);
    let bw = cm.width_dp as f32;
    let bh = cm.height_dp as f32;
    draw_titlebar_controls(
        pmut,
        w_dp * scale,
        scale,
        palette,
        is_dark,
        close_state,
        theme_state,
    );
    if is_maximized {
        let bx = w_dp - 2.0 * bw;
        fill_rounded_rect(
            pmut,
            bx * scale,
            0.0,
            bw * scale,
            bh * scale,
            0.0,
            hex_color(palette.surface, 255),
        );
        draw_chrome_glyph(
            pmut,
            (bx + bw * 0.5) * scale,
            bh * 0.5 * scale,
            10.0 * scale,
            ChromeGlyphKind::Restore,
            hex_color(palette.text, 255),
        );
    }
    let chrome_regions = [
        (w_dp - bw, 0.0, bw, bh, HitAction::ChromeClose),
        (w_dp - 2.0 * bw, 0.0, bw, bh, HitAction::ChromeMaximize),
        (w_dp - 3.0 * bw, 0.0, bw, bh, HitAction::ChromeMinimize),
        (
            w_dp - 3.0 * bw - cm.theme_width_dp as f32 - 4.0,
            (bh - cm.theme_height_dp as f32) * 0.5,
            cm.theme_width_dp as f32,
            cm.theme_height_dp as f32,
            HitAction::ChromeTheme,
        ),
    ];
    for (cx, cy, cw, ch, act) in chrome_regions {
        if focused_chrome == Some(&act) {
            fill_rounded_rect(
                pmut,
                (cx + cw * 0.30) * scale,
                (cy + ch - 3.0) * scale,
                (cw * 0.40) * scale,
                2.0 * scale,
                1.0,
                hex_color(palette.focus, 255),
            );
        }
        hits.push(HitRegion {
            x: cx,
            y: cy,
            w: cw,
            h: ch,
            action: act,
            tooltip: None,
        });
    }
    push_text(
        texts,
        "Token Plan Monitor",
        16.0,
        (bh - 18.0) * 0.5,
        (w_dp - 3.0 * bw - 64.0).max(80.0),
        18.0,
        TextRole::SubheadLatin,
        13.0,
        palette.text,
    );
    let nav_y = bh + 6.0;
    let nav_items: Vec<(&str, HitAction)> = MainTab::ALL
        .iter()
        .map(|t| (t.label(), HitAction::SwitchTab(*t)))
        .collect();
    let active_idx = MainTab::ALL
        .iter()
        .position(|t| *t == active_tab)
        .unwrap_or(0);
    draw_segmented_bar(
        pmut,
        texts,
        hits,
        16.0,
        nav_y,
        (w_dp - 32.0).max(160.0),
        32.0,
        10.0,
        scale,
        &nav_items,
        active_idx,
        None,
        palette,
    );
    (nav_y + 42.0, (w_dp - 36.0).max(180.0))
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
