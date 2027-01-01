#![forbid(unsafe_code)]

//! Animation keys, frame-scoped RAII guards, and hover/press eligibility
//! (extracted from `tokens_share.rs` in Wave R11 pre-split).

use std::cell::Cell;

use crate::main_window::controls::HitAction;
use crate::main_window::sidebar_anim::SidebarState;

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
        | A::SettingsAgentUpdateAction(s)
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
        | A::SettingsSelectBailianCodingEndpoint(s)
        | A::SettingsToggleBatchCli(s)
        | A::SettingsToggleBatchUninstalledExpand(s)
        | A::SettingsToggleTargetDrawer(s)
        | A::SettingsToggleCliModelOverride(s)
        | A::SettingsClearCliOverride(s) => s.hash(&mut h),
        A::SettingsArmClearSecret(k) => k.hash(&mut h),
        A::SelectTokenModel(o) | A::SelectHistoryAccount(o) | A::ToggleTokenCrossFilter(o) => {
            o.hash(&mut h)
        }
        A::DrillDownPlanHistory(id) => id.hash(&mut h),
        A::SelectDashboardDensity(d) => (*d as u8).hash(&mut h),
        A::SelectColorPalette(p) => (*p as u8).hash(&mut h),
        A::ToggleTokenShareMode(b) => b.hash(&mut h),
        A::SortTokenTableCol(col) => col.hash(&mut h),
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
            | HitAction::SettingsAddPlanAccount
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
            | HitAction::SettingsCheckAgentUpdates
            | HitAction::SettingsAgentUpdateAction(_)
            | HitAction::SettingsOnboardInstallHooks
            | HitAction::SettingsBringDetectedToHookup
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
            | HitAction::SettingsSelectBailianCodingEndpoint(_)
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
            | HitAction::SelectDashboardDensity(_)
            | HitAction::SelectColorPalette(_)
            | HitAction::ToggleHeatmapExpanded
            | HitAction::ToggleTokenCrossFilter(_)
            | HitAction::DrillDownPlanHistory(_)
            | HitAction::ToggleTokenShareMode(_)
            | HitAction::SortTokenTableCol(_)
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
