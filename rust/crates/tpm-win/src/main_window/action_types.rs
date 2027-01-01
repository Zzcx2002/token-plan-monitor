#![forbid(unsafe_code)]

//! Redacted `MainWindowAction` enum + tooltip/crosshair hover update split from `actions.rs`.

use crate::main_window::MainWindowSurface;
use crate::state_m3::MainTab;

#[derive(Clone)]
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
        req: Box<tpm_core::hookup::catalog::CatalogFetchRequest>,
    },
    ProbeHookupAuthAsync {
        gen: u64,
        req: Box<tpm_core::hookup::probe_auth::HookupProbeAuthRequest>,
    },
    ProbeAgentsAsync {
        gen: u64,
    },
    CheckAgentUpdatesAsync {
        gen: u64,
        installed_versions: std::collections::HashMap<String, String>,
        force_refresh: bool,
    },
    ExportReady {
        kind: String,
        contents: String,
    },
    SetDashboardDensity(crate::state_dashboard::DashboardDensity),
    SetColorPalette(crate::state_dashboard::PaletteId),
}

impl std::fmt::Debug for MainWindowAction {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::FetchModelsAsync { gen, req } => f
                .debug_struct("FetchModelsAsync")
                .field("gen", gen)
                .field("req", req)
                .finish(),
            Self::ProbeHookupAuthAsync { gen, req } => f
                .debug_struct("ProbeHookupAuthAsync")
                .field("gen", gen)
                .field("req", req)
                .finish(),
            Self::None => f.write_str("None"),
            Self::Hide => f.write_str("Hide"),
            Self::ToggleTheme => f.write_str("ToggleTheme"),
            Self::SetTheme(s) => f.debug_tuple("SetTheme").field(s).finish(),
            Self::ToggleCardStyle => f.write_str("ToggleCardStyle"),
            Self::ToggleTopmost => f.write_str("ToggleTopmost"),
            Self::RefreshNow => f.write_str("RefreshNow"),
            Self::HistoryAccountChanged(a) => {
                f.debug_tuple("HistoryAccountChanged").field(a).finish()
            }
            Self::PrefsSaved {
                default_show_card,
                retention_days,
            } => f
                .debug_struct("PrefsSaved")
                .field("default_show_card", default_show_card)
                .field("retention_days", retention_days)
                .finish(),
            Self::HookupMenu => f.write_str("HookupMenu"),
            Self::ProbeAgentsAsync { gen } => f
                .debug_struct("ProbeAgentsAsync")
                .field("gen", gen)
                .finish(),
            Self::CheckAgentUpdatesAsync {
                gen, force_refresh, ..
            } => f
                .debug_struct("CheckAgentUpdatesAsync")
                .field("gen", gen)
                .field("force_refresh", force_refresh)
                .finish(),
            Self::ExportReady { kind, .. } => {
                f.debug_struct("ExportReady").field("kind", kind).finish()
            }
            Self::SetDashboardDensity(d) => f.debug_tuple("SetDashboardDensity").field(d).finish(),
            Self::SetColorPalette(p) => f.debug_tuple("SetColorPalette").field(p).finish(),
        }
    }
}

impl PartialEq for MainWindowAction {
    fn eq(&self, other: &Self) -> bool {
        use MainWindowAction as A;
        match (self, other) {
            (A::None, A::None)
            | (A::Hide, A::Hide)
            | (A::ToggleTheme, A::ToggleTheme)
            | (A::ToggleCardStyle, A::ToggleCardStyle)
            | (A::ToggleTopmost, A::ToggleTopmost)
            | (A::RefreshNow, A::RefreshNow)
            | (A::HookupMenu, A::HookupMenu) => true,
            (A::SetTheme(a), A::SetTheme(b)) => a == b,
            (A::HistoryAccountChanged(a), A::HistoryAccountChanged(b)) => a == b,
            (
                A::PrefsSaved {
                    default_show_card: d1,
                    retention_days: r1,
                },
                A::PrefsSaved {
                    default_show_card: d2,
                    retention_days: r2,
                },
            ) => d1 == d2 && r1 == r2,
            (
                A::FetchModelsAsync { gen: g1, req: r1 },
                A::FetchModelsAsync { gen: g2, req: r2 },
            ) => {
                g1 == g2
                    && r1.provider == r2.provider
                    && r1.cli_id == r2.cli_id
                    && r1.base_url == r2.base_url
            }
            (A::ProbeAgentsAsync { gen: g1 }, A::ProbeAgentsAsync { gen: g2 }) => g1 == g2,
            (
                A::CheckAgentUpdatesAsync {
                    gen: g1,
                    force_refresh: f1,
                    ..
                },
                A::CheckAgentUpdatesAsync {
                    gen: g2,
                    force_refresh: f2,
                    ..
                },
            ) => g1 == g2 && f1 == f2,
            (
                A::ExportReady {
                    kind: k1,
                    contents: c1,
                },
                A::ExportReady {
                    kind: k2,
                    contents: c2,
                },
            ) => k1 == k2 && c1 == c2,
            (A::SetDashboardDensity(a), A::SetDashboardDensity(b)) => a == b,
            (A::SetColorPalette(a), A::SetColorPalette(b)) => a == b,
            _ => false,
        }
    }
}

impl Eq for MainWindowAction {}

/// Update tooltip & chart crosshair hover state; returns `true` when repaint is needed.
pub(super) fn update_hover_state(
    mw: &mut MainWindowSurface,
    x: f32,
    y: f32,
    prev_pos: Option<(f32, f32)>,
) -> bool {
    let prev_hit = prev_pos.and_then(|(px, py)| mw.hits.iter().rev().find(|r| r.contains(px, py)));
    let next_hit = mw.hits.iter().rev().find(|r| r.contains(x, y));
    let prev_tip = prev_hit.and_then(|r| r.tooltip.clone());
    let next_tip = next_hit.and_then(|r| r.tooltip.clone());
    let popup_hover_dirty = mw.last_overlay_popup_rect.is_some()
        && prev_hit.map(|r| &r.action) != next_hit.map(|r| &r.action);
    let chart_dirty = match mw.active_tab {
        MainTab::Tokens => {
            let prev = mw.tokens.hover_x_dp;
            let prev_kpi = mw.tokens.kpi_hover;
            let prev_share = mw.tokens.hover_share_key.clone();
            let prev_hm = mw.tokens.hover_heatmap_idx;
            mw.tokens.hover_pos_dp = Some((x, y));
            mw.tokens.hover_x_dp = next_tip.as_ref().map(|_| x);
            mw.tokens.kpi_hover = None;
            let rects = mw.tokens.kpi_card_rects.get();
            for (ci, r) in rects.iter().enumerate() {
                if r[2] > 0.0 && x >= r[0] && x <= r[0] + r[2] && y >= r[1] && y <= r[1] + r[3] {
                    let frac = ((x - r[0]) / r[2]).clamp(0.0, 1.0);
                    mw.tokens.kpi_hover = Some((ci as u8, frac));
                    break;
                }
            }
            mw.tokens.hover_share_key = next_hit.and_then(|r| match &r.action {
                crate::main_window::controls::HitAction::ToggleTokenCrossFilter(Some(k)) => {
                    Some(k.clone())
                }
                crate::main_window::controls::HitAction::SelectTokenSource(s) if s != "all" => {
                    Some(s.clone())
                }
                _ => None,
            });
            mw.tokens.hover_heatmap_idx =
                mw.tokens.heatmap_grid_origin.get().and_then(|(gx, gy)| {
                    let step = crate::main_window::bento_heatmap::HEATMAP_CELL_DP
                        + crate::main_window::bento_heatmap::HEATMAP_GAP_DP;
                    let col_f = (x - gx) / step;
                    let row_f = (y - gy) / step;
                    if col_f >= 0.0 && row_f >= 0.0 {
                        let (col, row) = (col_f.floor() as usize, row_f.floor() as usize);
                        if col < 12 && row < 7 {
                            return Some(col * 7 + row);
                        }
                    }
                    None
                });
            prev != mw.tokens.hover_x_dp
                || prev_kpi != mw.tokens.kpi_hover
                || prev_share != mw.tokens.hover_share_key
                || prev_hm != mw.tokens.hover_heatmap_idx
        }
        MainTab::History => {
            let prev = mw.history.hover_x_dp;
            mw.history.hover_x_dp = next_tip.as_ref().map(|_| x);
            prev != mw.history.hover_x_dp
        }
        _ => false,
    };
    chart_dirty || prev_tip != next_tip || popup_hover_dirty
}

pub(crate) fn track_sub_transition(
    mw: &mut MainWindowSurface,
    hit: &crate::main_window::controls::HitAction,
) {
    use crate::main_window::controls::HitAction;
    use crate::state_m3::{HistoryMode, HistoryRange, SparklineMode, TokenRange, TokenSort};
    let (grp, cur, next) = match hit {
        HitAction::SelectOverviewMode(m) => (
            1,
            mw.overview.overview_mode.min(2) as usize,
            (*m).min(2) as usize,
        ),
        HitAction::SelectPlan(p) => (
            2,
            mw.overview.selected_plan.map_or(0, |i| i + 1),
            p.map_or(0, |i| i + 1),
        ),
        HitAction::SelectTokenRange(r) => {
            let p = |v: TokenRange| TokenRange::ALL.iter().position(|x| *x == v).unwrap_or(0);
            (3, p(mw.tokens.range), p(*r))
        }
        HitAction::SelectTokenSort(s) => {
            let p = |v: TokenSort| TokenSort::ALL.iter().position(|x| *x == v).unwrap_or(0);
            (4, p(mw.tokens.sort), p(*s))
        }
        HitAction::ToggleSparklineMode(m) => (
            5,
            usize::from(mw.tokens.sparkline_mode != SparklineMode::Dimension),
            usize::from(*m != SparklineMode::Dimension),
        ),
        HitAction::SelectHistoryMode(m) => (
            6,
            usize::from(mw.history.mode != HistoryMode::Plans),
            usize::from(*m != HistoryMode::Plans),
        ),
        HitAction::SelectHistoryRange(r) => {
            let p = |v: HistoryRange| HistoryRange::ALL.iter().position(|x| *x == v).unwrap_or(0);
            (7, p(mw.history.range), p(*r))
        }
        HitAction::SelectHistoryWindowKind(wk) => (
            8,
            mw.history.window_kind.min(2) as usize,
            (*wk).min(2) as usize,
        ),
        HitAction::SelectSettingsSubtab(i) => (9, mw.settings.active_subtab.min(3), (*i).min(3)),
        _ => return,
    };
    let instant = mw.should_snap_instant();
    mw.anim.set_sub_target(grp, cur, next, instant);
}

impl MainWindowSurface {
    /// Handle titlebar `WM_LBUTTONDBLCLK` maximize/restore toggle (wired by R7-2).
    #[allow(dead_code)] // Wired by R7-2
    pub fn on_titlebar_dblclk(
        &mut self,
        x_px: i32,
        y_px: i32,
        state: &crate::state::ViewState,
        renderer: &crate::surfaces::SharedRenderer,
    ) -> bool {
        if !crate::main_window::render_sync::is_titlebar_dblclk_zone(self, x_px, y_px) {
            return false;
        }
        if self.win.is_maximized() {
            self.win.restore();
        } else {
            self.win.maximize();
        }
        if self.visible {
            let _ = self.render(state, renderer);
        }
        true
    }
}

pub(super) fn try_scroll_history_table(
    mw: &mut MainWindowSurface,
    delta: i16,
    max_scroll: f32,
    state: &crate::state::ViewState,
) -> bool {
    let Some(m3) = state.m3.as_ref() else {
        return false;
    };
    let scoped = crate::main_window::history_filters::scope_history(&m3.history, &mw.history);
    let total = if mw.history.mode == crate::state_m3::HistoryMode::Plans {
        crate::main_window::history_table::filter_plan_samples_for_window(
            scoped.as_ref(),
            mw.history.range,
            mw.history.window_kind,
        )
        .len()
    } else {
        crate::main_window::history_table::filter_metered_points(scoped.as_ref(), mw.history.range)
            .len()
    };
    let in_tbl = mw
        .hover_pos
        .zip(mw.history.table_bounds_y)
        .is_some_and(|((_, hy), (ty, tb))| hy >= ty && hy <= tb);
    if (in_tbl || max_scroll <= 1.0) && total > 8 {
        let next = mw.history.table_scroll_row as isize + if delta < 0 { 1 } else { -1 };
        mw.history.table_scroll_row = next.clamp(0, total.saturating_sub(8) as isize) as usize;
        return true;
    }
    false
}

pub fn compute_tab_width_dp(cur_w: f64, user_locked_w: Option<f64>, target: MainTab) -> f64 {
    let (min_w, _) = target.min_size_dp();
    user_locked_w.map_or_else(|| cur_w.max(min_w), |l| l.max(min_w))
}

pub(crate) fn dismiss_outside_dropdowns(
    mw: &mut MainWindowSurface,
    hit: &crate::main_window::controls::HitAction,
) {
    use crate::main_window::controls::HitAction;
    crate::main_window::body_clip::clear_pressed_chrome(mw);
    if !matches!(
        hit,
        HitAction::TogglePlanDropdown | HitAction::SelectPlan(_)
    ) {
        mw.overview.plan_dropdown_open = false;
    }
    if !matches!(
        hit,
        HitAction::HookupMenu(_) | HitAction::HookupMenuTarget(_, _)
    ) {
        mw.overview.hookup_menu_for = None;
    }
    if !matches!(
        hit,
        HitAction::ToggleTokenSourceDropdown | HitAction::SelectTokenSource(_)
    ) {
        mw.tokens.source_dropdown_open = false;
    }
    if !matches!(
        hit,
        HitAction::ToggleTokenModelDropdown | HitAction::SelectTokenModel(_)
    ) {
        mw.tokens.model_dropdown_open = false;
    }
    if !matches!(
        hit,
        HitAction::ToggleHistoryMetricDropdown | HitAction::SelectHistoryMetric(_)
    ) {
        mw.history.metric_dropdown_open = false;
    }
    if !matches!(
        hit,
        HitAction::ToggleHistoryAccountDropdown | HitAction::SelectHistoryAccount(_)
    ) {
        mw.history.account_dropdown_open = false;
    }
    if !matches!(
        hit,
        HitAction::SettingsToggleHookupModelDropdown
            | HitAction::SettingsSelectHookupModel(_)
            | HitAction::SettingsToggleHookupMixedModels
    ) {
        mw.settings.set_hookup_model_dropdown(false);
        mw.settings.reset_hookup_dd_scroll();
    }
    if !matches!(
        hit,
        HitAction::SettingsToggleHookupAccountDropdown
            | HitAction::SettingsSelectHookupPlanAccount(_)
    ) {
        mw.settings.hookup_batch.account_dropdown_open = false;
    }
    if !(mw.overview.plan_dropdown_open
        || mw.overview.hookup_menu_for.is_some()
        || mw.tokens.source_dropdown_open
        || mw.tokens.model_dropdown_open
        || mw.history.metric_dropdown_open
        || mw.history.account_dropdown_open
        || mw.settings.hookup_batch.account_dropdown_open)
    {
        mw.overlay_popup_scroll = 0.0;
    }
}

pub(crate) fn close_all_dropdowns(mw: &mut MainWindowSurface) -> bool {
    let had = mw.overview.plan_dropdown_open
        || mw.overview.hookup_menu_for.is_some()
        || mw.tokens.source_dropdown_open
        || mw.tokens.model_dropdown_open
        || mw.history.metric_dropdown_open
        || mw.history.account_dropdown_open
        || mw.settings.hookup_model_dropdown_open
        || mw.settings.hookup_batch.account_dropdown_open;
    mw.overview.plan_dropdown_open = false;
    mw.overview.hookup_menu_for = None;
    mw.tokens.source_dropdown_open = false;
    mw.tokens.model_dropdown_open = false;
    mw.history.metric_dropdown_open = false;
    mw.history.account_dropdown_open = false;
    mw.settings.set_hookup_model_dropdown(false);
    mw.settings.reset_hookup_dd_scroll();
    mw.settings.hookup_batch.account_dropdown_open = false;
    mw.overlay_popup_scroll = 0.0;
    had
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hover_move_sets_crosshair_and_leave_clears_it() -> Result<(), String> {
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let (r, st) = (
            crate::surfaces::SharedRenderer::new(),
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

    #[test]
    fn r9_1a_blind_review_regressions_h1_h2_m1_l1_l2() -> Result<(), String> {
        use crate::main_window::body_clip::{
            handle_on_size, is_edit_field_visible, is_edit_visual_visible,
            should_focus_parent_on_mouse_down,
        };
        use crate::main_window::controls::HitAction;
        use crate::main_window::sidebar_anim::SidebarState;
        use crate::main_window::sidebar_layout::draw_static_edit_previews;
        use crate::win32_sys::edit_host::EditFieldSpec;

        // H-1: ToggleSidebar must not steal parent focus on mouse-down; edit_focus snaps 0ms.
        assert!(!should_focus_parent_on_mouse_down(Some(
            &HitAction::ToggleSidebar
        )));
        assert!(should_focus_parent_on_mouse_down(Some(
            &HitAction::RefreshNow
        )));
        assert!(should_focus_parent_on_mouse_down(None));
        let mut sb = SidebarState::new(false, 920.0);
        let out = sb.toggle_user_collapsed(920.0, 1920.0, true, false);
        assert!(out.effective_collapsed && !sb.edits_deferred() && !sb.is_width_animating());

        // H-2: Mid-collapse visual/preview stays visible and clamped; settled HWND stays strict.
        assert!(is_edit_visual_visible(
            180.0, 804.0, 120.0, 29.0, 150.0, 920.0, 78.0, 620.0, true
        ));
        assert!(!is_edit_visual_visible(
            180.0, 804.0, 120.0, 29.0, 150.0, 920.0, 78.0, 620.0, false
        ));
        assert!(!is_edit_field_visible(
            180.0, 804.0, 120.0, 29.0, 150.0, 920.0, 78.0, 620.0
        ));
        let pal = tpm_core::presentation::resolve_palette(true);
        let mk_spec = |id: u16, x_px: i32, w_px: i32| EditFieldSpec {
            id,
            x_px,
            y_px: 120,
            w_px,
            h_px: 20,
            frame_w_px: w_px,
            value: "demo-value".to_string(),
            placeholder: String::new(),
            password: false,
            revealed: false,
            visible: true,
        };
        let mut texts = Vec::new();
        draw_static_edit_previews(
            &mut texts,
            &[
                mk_spec(1, 180, 804),
                mk_spec(2, 20, 100),
                mk_spec(3, 930, 80),
            ],
            150.0,
            920.0,
            78.0,
            620.0,
            1.0,
            pal,
        );
        assert_eq!(texts.len(), 1);
        assert!(texts[0].x >= 150.0 && texts[0].x + texts[0].max_w <= 920.0);

        // M-1, L-1, L-2 on real MainWindowSurface (no-activate test mode).
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let (r, st) = (
            crate::surfaces::SharedRenderer::new(),
            crate::state::fixture_m3_view_state(true),
        );
        let mut mw = MainWindowSurface::new(40, 40, Some([760.0, 620.0]), true)?;
        mw.user_locked_width_dp = Some(760.0);
        mw.sidebar.sync_window_width(760.0, false, true);
        mw.toggle_sidebar_user();
        assert!(mw.width_dp >= 840.0);
        assert!(mw.user_locked_width_dp.is_some_and(|w| w >= 840.0));
        mw.switch_tab(MainTab::History, &st, &r)?;
        assert!(mw.size_dp().0 >= 840.0 && !mw.sidebar.effective_collapsed());

        // L-1: Auto-collapse via handle_on_size clamps focus_slot 8 -> 7.
        let s = mw.win.dpi_scale();
        mw.sidebar.focus_slot = 8;
        handle_on_size(&mut mw, (760.0 * s) as i32, (620.0 * s) as i32, &st, &r);
        assert!(mw.sidebar.effective_collapsed() && mw.sidebar.focus_slot == 7);

        // L-2: switch_tab_inner clears stale pre_transition_focus.
        mw.switch_tab(MainTab::Settings, &st, &r)?;
        mw.sidebar.defer_edits(Some(1001));
        assert_eq!(mw.sidebar.pre_transition_focus(), Some(1001));
        mw.switch_tab(MainTab::Overview, &st, &r)?;
        assert!(mw.sidebar.pre_transition_focus().is_none());
        mw.hide();
        Ok(())
    }
}
