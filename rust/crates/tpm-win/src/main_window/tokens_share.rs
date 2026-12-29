#![forbid(unsafe_code)]

//! Token Stats model-share card renderer
//! (extracted from `tokens_charts.rs` to keep both files well under 520 LOC).

use std::cell::Cell;

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::sidebar_anim::SidebarState;

use crate::main_window::controls::{
    draw_inset_group_card, estimate_text_width_dp, fit_dp, format_tokens_compact, push_text,
    HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_tokens::TokensTabState;
use crate::main_window::tokens_charts::{build_model_color_map, dim_palette, model_palette};
use crate::main_window::tokens_legends::{
    compute_share_bar_widths, draw_dim_legend, draw_three_segment_bar,
};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::state_m3::{model_palette_slot, TokenDims, TokenModelRow};
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_model_share_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    models: &[&TokenModelRow],
    sum: TokenDims,
    ts: &TokensTabState,
    icons: &BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    y: f32,
    content_w: f32,
    body_y: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let dim_cols = dim_palette(palette);
    let mod_cols = model_palette(palette);
    let bar_x = origin_x + 12.0;
    let bar_w = content_w - 24.0;
    // Measure adaptive flex-wrap rows for model share legend (eliminates 4th-model orphan row).
    let shown: Vec<&TokenModelRow> = models.iter().copied().take(6).collect();
    let mut wrap_pos: Vec<(f32, f32, f32, String)> = Vec::with_capacity(shown.len());
    let mut lx = bar_x;
    let mut ly = y + 44.0;
    let row_h = 16.0_f32;
    for m in &shown {
        let lbl = fit_dp(&m.display_name, (bar_w * 0.48).clamp(72.0, 140.0), 10.0);
        let tw = estimate_text_width_dp(&lbl, 10.0);
        let iw = (27.0 + tw + 6.0).min(bar_w);
        if lx > bar_x && lx + iw > bar_x + bar_w {
            lx = bar_x;
            ly += row_h;
        }
        wrap_pos.push((lx, ly, iw, lbl));
        lx += iw + 6.0;
    }
    let bar_y = if shown.is_empty() {
        y + 44.0
    } else {
        ly + row_h + 6.0
    };
    let legend_y = bar_y + 12.0;
    let share_card_h = (legend_y - y) + 26.0;
    let mut flow = crate::render::layout_kit::VFlow::new(y, body_y - 1.0, viewport_bottom);
    if flow.alloc(share_card_h, 10.0).is_none() {
        return share_card_h + 10.0;
    }
    draw_inset_group_card(pm, origin_x, y, content_w, share_card_h, scale, palette);
    push_text(
        texts,
        "模型占比与构成",
        origin_x + 12.0,
        y + 8.0,
        200.0,
        16.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    fill_rounded_rect(
        pm,
        bar_x * scale,
        (y + 29.0) * scale,
        bar_w * scale,
        10.0 * scale,
        5.0 * scale,
        hex_color(palette.trough, 255),
    );
    let color_map = build_model_color_map(&shown);
    let is_session = ts.range == crate::state_m3::TokenRange::Session;
    let eff_totals: Vec<u64> = shown
        .iter()
        .map(|m| {
            if is_session {
                crate::main_window::tokens_charts::subtract_token_baseline(
                    m.dims,
                    ts.session_baseline.get(&m.model_key),
                )
                .total()
            } else {
                m.dims.total()
            }
        })
        .collect();
    let total_shown: u64 = eff_totals.iter().copied().sum();
    let widths = compute_share_bar_widths(&eff_totals, bar_w);
    let _ = sum;
    let mut sx = bar_x;
    for ((m, sw), mtot) in shown.iter().copied().zip(widths).zip(eff_totals) {
        if sw <= 0.1 {
            continue;
        }
        let frac = if total_shown == 0 {
            0.0
        } else {
            (mtot as f32 / total_shown as f32).clamp(0.0, 1.0)
        };
        let is_dimmed = ts
            .model_filter
            .as_deref()
            .is_some_and(|f| f != m.model_key.as_str());
        let alpha = if is_dimmed { 96 } else { 255 };
        let slot = color_map
            .get(m.model_key.as_str())
            .copied()
            .unwrap_or_else(|| model_palette_slot(&m.model_key));
        let col = mod_cols[slot];
        fill_rounded_rect(
            pm,
            sx * scale,
            (y + 29.0) * scale,
            sw * scale,
            10.0 * scale,
            3.0 * scale,
            hex_color(col, alpha),
        );
        let next_filter = if ts.model_filter.as_deref() == Some(m.model_key.as_str()) {
            None
        } else {
            Some(m.model_key.clone())
        };
        hits.push(HitRegion {
            x: sx,
            y: y + 27.0,
            w: sw,
            h: 14.0,
            action: HitAction::SelectTokenModel(next_filter),
            tooltip: Some(vec![
                m.display_name.clone(),
                format!(
                    "{} Token ({:.1}%)",
                    format_tokens_compact(mtot),
                    frac * 100.0
                ),
            ]),
        });
        sx += sw;
    }

    for (m, (ix, iy, iw, lbl)) in shown.into_iter().zip(wrap_pos) {
        let slot = color_map
            .get(m.model_key.as_str())
            .copied()
            .unwrap_or_else(|| model_palette_slot(&m.model_key));
        let col = mod_cols[slot];
        fill_rounded_rect(
            pm,
            ix * scale,
            (iy + 3.5) * scale,
            4.0 * scale,
            8.0 * scale,
            2.0 * scale,
            hex_color(col, 255),
        );
        draw_resolved_icon_dp(
            pm,
            icons,
            IconRef::resolve(&m.brand_id),
            ix + 9.0,
            iy + 1.5,
            12.0,
            scale,
            is_dark,
        );
        push_text(
            texts,
            lbl,
            ix + 24.0,
            iy + 1.0,
            (iw - 24.0).max(20.0),
            14.0,
            TextRole::Body,
            10.0,
            palette.text_secondary,
        );
        let next_filter = if ts.model_filter.as_deref() == Some(m.model_key.as_str()) {
            None
        } else {
            Some(m.model_key.clone())
        };
        hits.push(HitRegion {
            x: ix,
            y: iy,
            w: iw,
            h: row_h,
            action: HitAction::SelectTokenModel(next_filter),
            tooltip: None,
        });
    }
    draw_three_segment_bar(pm, bar_x, bar_y, bar_w, 8.0, sum, scale, &dim_cols, palette);
    draw_dim_legend(pm, texts, bar_x, legend_y, bar_w, scale, &dim_cols, palette);
    share_card_h + 10.0
}

/// Deterministic non-zero key for a collapsible section (`0` is reserved for empty/none).
pub(crate) fn section_anim_key(section_key: &str) -> u32 {
    use std::collections::hash_map::DefaultHasher;
    use std::hash::{Hash, Hasher};
    if section_key.is_empty() {
        return 0;
    }
    let mut h = DefaultHasher::new();
    section_key.hash(&mut h);
    (h.finish() as u32).max(1)
}

thread_local! {
    static FRAME_REFRESH_PULSE: Cell<f32> = const { Cell::new(0.0) };
    static FRAME_SIDEBAR_ANIM: Cell<Option<SidebarState>> = const { Cell::new(None) };
    static FRAME_SECTION_EDIT_DEFER: Cell<bool> = const { Cell::new(false) };
}

/// Set the per-frame post-refresh numeric pulse intensity (`0.0..=1.0`, Motion `#10`).
pub(crate) fn set_frame_refresh_pulse(t: f32) {
    FRAME_REFRESH_PULSE.with(|c| c.set(t.clamp(0.0, 1.0)));
}

/// Read the per-frame post-refresh numeric pulse intensity (`0.0..=1.0`, Motion `#10`).
#[allow(dead_code)] // Wired post-merge to Overview/Tokens numeric pulse (Lane 1B-2 / R9-2)
pub(crate) fn frame_refresh_pulse() -> f32 {
    FRAME_REFRESH_PULSE.with(Cell::get)
}

pub(crate) struct FrameRefreshPulseGuard(f32);
impl FrameRefreshPulseGuard {
    pub(crate) fn enter(t: f32) -> Self {
        let prev = FRAME_REFRESH_PULSE.with(|c| c.replace(t.clamp(0.0, 1.0)));
        Self(prev)
    }
}
impl Drop for FrameRefreshPulseGuard {
    fn drop(&mut self) {
        set_frame_refresh_pulse(self.0);
    }
}

pub(crate) struct SidebarAnimFrameGuard(Option<SidebarState>);
impl SidebarAnimFrameGuard {
    pub(crate) fn enter(snapshot: SidebarState) -> Self {
        Self(FRAME_SIDEBAR_ANIM.with(|c| c.replace(Some(snapshot))))
    }
}
impl Drop for SidebarAnimFrameGuard {
    fn drop(&mut self) {
        FRAME_SIDEBAR_ANIM.with(|c| c.set(self.0));
    }
}

pub(crate) fn frame_section_open_t(section_key: &str, expanded: bool) -> f32 {
    let key = section_anim_key(section_key);
    FRAME_SIDEBAR_ANIM.with(|c| {
        c.get().map_or(f32::from(u8::from(expanded)), |sb| {
            sb.section_open_t(key, expanded)
        })
    })
}

pub(crate) fn frame_is_section_settled(section_key: &str) -> bool {
    let key = section_anim_key(section_key);
    FRAME_SIDEBAR_ANIM.with(|c| c.get().is_none_or(|sb| sb.is_section_settled(key)))
}

pub(crate) struct SectionEditDeferGuard(bool);
impl SectionEditDeferGuard {
    pub(crate) fn enter(section_key: &str) -> Self {
        Self::enter_if(!frame_is_section_settled(section_key))
    }

    pub(crate) fn enter_if(defer: bool) -> Self {
        Self(FRAME_SECTION_EDIT_DEFER.with(|c| {
            let prev = c.get();
            c.set(prev || defer);
            prev
        }))
    }
}
impl Drop for SectionEditDeferGuard {
    fn drop(&mut self) {
        FRAME_SECTION_EDIT_DEFER.with(|c| c.set(self.0));
    }
}

pub(crate) fn frame_section_edits_deferred() -> bool {
    FRAME_SECTION_EDIT_DEFER.with(Cell::get)
}

/// Deterministic non-zero key for a `HitAction` (`0` is reserved for empty slot / `None`).
pub(crate) fn hit_action_key(action: &HitAction) -> u32 {
    use std::collections::hash_map::DefaultHasher;
    use std::hash::{Hash, Hasher};
    use HitAction as A;
    if matches!(action, A::None) {
        return 0;
    }
    let mut h = DefaultHasher::new();
    std::mem::discriminant(action).hash(&mut h);
    match action {
        A::SwitchTab(t) => (*t as u8).hash(&mut h),
        A::SelectPlan(p) => p.hash(&mut h),
        A::SelectOverviewMode(m) | A::SelectHistoryWindowKind(m) => m.hash(&mut h),
        A::HookupMenu(i)
        | A::SortHistoryTable(i)
        | A::SelectSettingsSubtab(i)
        | A::SettingsSelectPlanAccount(i)
        | A::SettingsPushPlanToHookup(i)
        | A::SettingsSelectMeteredAccount(i)
        | A::SettingsToggleMeteredAccount(i)
        | A::SettingsSelectHookupPlanAccount(i) => i.hash(&mut h),
        A::HookupMenuTarget(i, s) => (i, s).hash(&mut h),
        A::JumpModelTokens(s)
        | A::ToggleSubagentExpand(s)
        | A::ToggleGroupCollapse(s)
        | A::SelectTokenSource(s)
        | A::SettingsToggleSection(s)
        | A::SettingsSelectAccountProvider(s)
        | A::SettingsSelectAccountRegion(s)
        | A::SettingsSelectAccountScope(s)
        | A::SettingsToggleLogSource(s)
        | A::SettingsSetTheme(s)
        | A::SettingsToggleAgentItem(s)
        | A::SettingsSelectHookupCli(s)
        | A::SettingsSelectHookupProvider(s)
        | A::SettingsSelectHookupSource(s)
        | A::SettingsSelectHookupApiMode(s)
        | A::SettingsSelectHookupAuthStyle(s)
        | A::SettingsSelectHookupEffort(s)
        | A::SettingsSelectHookupRegion(s)
        | A::SettingsSelectHookupModel(s)
        | A::SettingsSelectHookupOpenclawAgent(s)
        | A::SettingsSelectHookupPlanScope(s)
        | A::SettingsToggleBatchCli(s)
        | A::SettingsToggleBatchUninstalledExpand(s)
        | A::SettingsToggleTargetDrawer(s)
        | A::SettingsToggleCliModelOverride(s)
        | A::SettingsClearCliOverride(s) => s.hash(&mut h),
        A::SettingsArmClearSecret(k) => k.hash(&mut h),
        A::SelectTokenModel(o) | A::SelectHistoryAccount(o) => o.hash(&mut h),
        A::SelectTokenRange(r) => (*r as u8).hash(&mut h),
        A::SelectTokenSort(st) => (*st as u8).hash(&mut h),
        A::ToggleSparklineMode(m) => (*m as u8).hash(&mut h),
        A::SelectHistoryMode(m) => (*m as u8).hash(&mut h),
        A::SelectHistoryRange(r) => (*r as u8).hash(&mut h),
        A::SelectHistoryMetric(m) => (*m as u8).hash(&mut h),
        A::SettingsToggleReveal(id) => id.hash(&mut h),
        _ => {}
    }
    (h.finish() as u32).max(1)
}

/// Returns `true` for `HitAction` variants rendered by interactive widgets consuming
/// `anim::frame_hover_press` (buttons, segments, selects, options, switches, checkboxes,
/// collapsible headers, and interactive list rows).
pub(crate) fn supports_hover_press(action: &HitAction) -> bool {
    matches!(
        action,
        HitAction::SwitchTab(_)
            | HitAction::ToggleSidebar
            | HitAction::ChromeTheme
            | HitAction::OpenAboutPrefs
            | HitAction::SelectPlan(_)
            | HitAction::SelectOverviewMode(_)
            | HitAction::ToggleOverviewSort
            | HitAction::CopyDiagnostics
            | HitAction::RefreshNow
            | HitAction::TogglePlanDropdown
            | HitAction::HookupMenu(_)
            | HitAction::HookupMenuTarget(_, _)
            | HitAction::ToggleMeteredBreakdown
            | HitAction::JumpModelTokens(_)
            | HitAction::ToggleAgentExpandAll
            | HitAction::ToggleSubagentExpand(_)
            | HitAction::ToggleGroupCollapse(_)
            | HitAction::OpenAgentsSettings
            | HitAction::SelectTokenRange(_)
            | HitAction::ToggleTokenCurrency
            | HitAction::ToggleTokenSourceDropdown
            | HitAction::SelectTokenSource(_)
            | HitAction::ToggleTokenModelDropdown
            | HitAction::SelectTokenModel(_)
            | HitAction::SelectTokenSort(_)
            | HitAction::ResetTokenSession
            | HitAction::ClearTokenModelFilter
            | HitAction::CopyTokenSummary
            | HitAction::ExportTokenCsv
            | HitAction::ToggleSparklineMode(_)
            | HitAction::SelectHistoryMode(_)
            | HitAction::SelectHistoryRange(_)
            | HitAction::SelectHistoryWindowKind(_)
            | HitAction::ToggleHistoryCurrency
            | HitAction::ToggleHistoryMetricDropdown
            | HitAction::SelectHistoryMetric(_)
            | HitAction::ToggleHistoryAccountDropdown
            | HitAction::SelectHistoryAccount(_)
            | HitAction::ToggleHistoryTable
            | HitAction::SortHistoryTable(_)
            | HitAction::ExportHistoryCsv
            | HitAction::ExportHistoryJson
            | HitAction::SelectSettingsSubtab(_)
            | HitAction::ToggleCardStyle
            | HitAction::ToggleTopmost
            | HitAction::SettingsToggleSection(_)
            | HitAction::SettingsToggleReveal(_)
            | HitAction::SettingsAddPlanAccount
            | HitAction::SettingsSelectPlanAccount(_)
            | HitAction::SettingsSelectAccountProvider(_)
            | HitAction::SettingsSelectAccountRegion(_)
            | HitAction::SettingsSelectAccountScope(_)
            | HitAction::SettingsTestAccountConnectivity
            | HitAction::SettingsSaveAccount
            | HitAction::SettingsDeletePlanAccount
            | HitAction::SettingsToggleAccountNotify
            | HitAction::SettingsPushPlanToHookup(_)
            | HitAction::SettingsRefreshBalances
            | HitAction::SettingsAddMeteredAccount
            | HitAction::SettingsSelectMeteredAccount(_)
            | HitAction::SettingsDeleteMeteredAccount
            | HitAction::SettingsToggleMeteredCurrency
            | HitAction::SettingsToggleMeteredAccount(_)
            | HitAction::SettingsToggleProxy
            | HitAction::SettingsCopyProxyToken
            | HitAction::SettingsToggleLogSource(_)
            | HitAction::SettingsToggleMeteredOrca
            | HitAction::SettingsToggleMeteredFxEnabled
            | HitAction::SettingsToggleMeteredIncludeUsage
            | HitAction::SettingsToggleMeteredRespectEnvProxy
            | HitAction::SettingsToggleMeteredUnauthPassthrough
            | HitAction::SettingsToggleMeteredAlert
            | HitAction::SettingsSaveMetered
            | HitAction::SettingsSetTheme(_)
            | HitAction::SettingsToggleStartup
            | HitAction::SettingsToggleDefaultCard
            | HitAction::SettingsSavePrefs
            | HitAction::SettingsExportConfig
            | HitAction::SettingsToggleAgentMaster
            | HitAction::SettingsToggleAgentIsland
            | HitAction::SettingsToggleAgentOnCard
            | HitAction::SettingsToggleAgentItem(_)
            | HitAction::SettingsToggleAgentNotifyComplete
            | HitAction::SettingsToggleAgentNotifySubagent
            | HitAction::SettingsToggleAgentNotifyApproval
            | HitAction::SettingsToggleAgentIdleIsland
            | HitAction::SettingsToggleAgentOrca
            | HitAction::SettingsInstallClaudeHook
            | HitAction::SettingsRemoveClaudeHook
            | HitAction::SettingsCopyAntigravityHook
            | HitAction::SettingsCopyGenericHook
            | HitAction::SettingsProbeAgentsNow
            | HitAction::SettingsSaveAgents
            | HitAction::SettingsSelectHookupCli(_)
            | HitAction::SettingsSelectHookupProvider(_)
            | HitAction::SettingsSelectHookupSource(_)
            | HitAction::SettingsToggleMimoReuse
            | HitAction::SettingsFetchHookupModels
            | HitAction::SettingsRestoreHookup
            | HitAction::SettingsSelectHookupApiMode(_)
            | HitAction::SettingsSelectHookupAuthStyle(_)
            | HitAction::SettingsSelectHookupEffort(_)
            | HitAction::SettingsSelectHookupRegion(_)
            | HitAction::SettingsSelectHookupModel(_)
            | HitAction::SettingsSelectHookupPlanAccount(_)
            | HitAction::SettingsSelectHookupOpenclawAgent(_)
            | HitAction::SettingsOpenHookupConfigDir
            | HitAction::SettingsToggleHookupModelDropdown
            | HitAction::SettingsToggleHookupMixedModels
            | HitAction::SettingsSelectHookupPlanScope(_)
            | HitAction::SettingsToggleHookupTeamPlan
            | HitAction::SettingsToggleHookupSaveInferenceKey
            | HitAction::SettingsToggleConfirmInteractive
            | HitAction::SettingsToggleConfirmOutOfAllowlist
            | HitAction::SettingsToggleConfirmUnofficialDomain
            | HitAction::SettingsConfirmHookup
            | HitAction::SettingsCancelHookupConfirm
            | HitAction::SettingsCopyIdeBaseUrl
            | HitAction::SettingsCopyIdeModel
            | HitAction::SettingsToggleBatchCli(_)
            | HitAction::SettingsToggleBatchUninstalledExpand(_)
            | HitAction::SettingsPreviewBatchHookup
            | HitAction::SettingsUndoBatchHookup
            | HitAction::SettingsDismissBatchBanner
            | HitAction::SettingsBatchSelectInstalled
            | HitAction::SettingsBatchSelectAll
            | HitAction::SettingsBatchClearAll
            | HitAction::SettingsToggleTargetDrawer(_)
            | HitAction::SettingsToggleCliModelOverride(_)
            | HitAction::SettingsClearCliOverride(_)
            | HitAction::SettingsReprobeZcode
            | HitAction::SettingsToggleHookupKeyRow
            | HitAction::SettingsToggleHookupAccountDropdown
            | HitAction::SettingsArmClearSecret(_)
            | HitAction::SettingsCancelClearSecret
            | HitAction::SettingsConfirmClearSecret
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::main_window::anim::{
        anim_timer_period_ms, hit_action_key, press_inset_px, MainAnimState,
    };

    fn assert_copy<T: Copy>() {}

    #[test]
    fn main_anim_state_is_copy_within_120b_and_settles() {
        assert_copy::<MainAnimState>();
        let sz = std::mem::size_of::<MainAnimState>();
        assert!(sz <= 120, "MainAnimState={sz}B > 120B");
        let mut st = MainAnimState::new(false);
        let (k_a, k_b) = (
            hit_action_key(&HitAction::RefreshNow),
            hit_action_key(&HitAction::CopyDiagnostics),
        );
        assert!(k_a != 0 && k_a != k_b);
        assert!(st.set_hover(k_a, false) && st.step(0.030));
        let mid_a = st.hover_val(k_a);
        assert!(mid_a > 0.0 && mid_a < 1.0 && st.set_hover(k_b, false) && st.step(0.030));
        assert!(st.hover_val(k_b) > 0.0 && st.hover_val(k_a) < mid_a);
        for _ in 0..20 {
            st.step(0.016);
        }
        assert!(!st.is_active() && st.hover_val(k_a) == 0.0 && st.hover_val(k_b) == 1.0);
        st.on_press(k_a);
        assert_eq!(
            (
                st.press_val(k_a),
                press_inset_px(1.0, 1.0),
                press_inset_px(1.0, 1.5),
                press_inset_px(0.5, 1.0)
            ),
            (1.0, 1.0, 1.5, 0.5)
        );
        assert!(st.press_held() && !st.is_active());
        assert!(st.on_release(false));
        let mut steps = 0usize;
        while st.step(0.016) && steps < 30 {
            steps += 1;
        }
        assert!((5..=14).contains(&steps), "rebound steps={steps}");
        assert!(st.press_val(k_a) == 0.0 && !st.is_active());
        assert!(st.set_toggle(7, true, false) && st.step(0.085));
        assert!(st.toggle_t(7, true) > 0.2 && st.toggle_t(7, true) < 0.9);
        assert_eq!(st.toggle_t(7, false), 0.0);
        for _ in 0..10 {
            st.step(0.016);
        }
        assert!(!st.is_active() && st.toggle_t(7, true) == 1.0 && st.toggle_t(7, false) == 0.0);
        st.set_nav_target(0, true);
        assert!(st.set_nav_target(3, false));
        let mut max_nav = 0.0_f32;
        for _ in 0..40 {
            st.step(0.016);
            max_nav = max_nav.max(st.nav_thumb_pos(3));
        }
        assert!(!st.is_active() && (st.nav_thumb_pos(3) - 3.0).abs() < 1e-4 && max_nav <= 3.02);
        st.set_hover(k_a, false);
        st.set_nav_target(1, false);
        st.set_reduce_motion(true);
        assert!(!st.is_active() && st.nav_thumb_pos(1) == 1.0);
        assert_eq!(
            (anim_timer_period_ms(1.0), anim_timer_period_ms(1.75)),
            (15, 15)
        );
    }
}
