#![forbid(unsafe_code)]

//! Automated Regression Gate #1: exhaustive enum dispatch (compile-time proof of zero dead variants).

use crate::main_window::controls::HitAction;
use crate::main_window::MainWindowAction;
use crate::surfaces::card::CardHitAction;
use crate::surfaces::menu::MenuAction;
use crate::win32_sys::events::WindowEvent;

fn classify_window_event(ev: &WindowEvent) -> &'static str {
    match ev {
        WindowEvent::Wake => "wake",
        WindowEvent::TrayCallback { .. } => "tray_cb",
        WindowEvent::TaskbarCreated => "taskbar",
        WindowEvent::Timer { .. } => "timer",
        WindowEvent::ThemeChanged => "theme",
        WindowEvent::MotionSettingChanged => "motion",
        WindowEvent::PowerResume => "power",
        WindowEvent::SessionUnlock => "session_unlock",
        WindowEvent::DisplayChanged => "display",
        WindowEvent::DpiChanged { .. } => "dpi",
        WindowEvent::EnterSizeMove => "enter_sm",
        WindowEvent::ExitSizeMove => "exit_sm",
        WindowEvent::Size { .. } => "size",
        WindowEvent::MouseMove { .. } => "mouse_move",
        WindowEvent::MouseLeave => "mouse_leave",
        WindowEvent::LButtonDown { .. } => "lbtn_down",
        WindowEvent::LButtonUp { .. } => "lbtn_up",
        WindowEvent::LButtonDblClk { .. } => "lbtn_dblclk",
        WindowEvent::RButtonUp { .. } => "rbtn_up",
        WindowEvent::ContextMenu { .. } => "context_menu",
        WindowEvent::MouseWheel { .. } => "wheel",
        WindowEvent::KeyDown { .. } => "key_down",
        WindowEvent::EditChanged { .. } => "edit",
        WindowEvent::Activate { .. } => "activate",
        WindowEvent::KillFocus => "kill_focus",
        WindowEvent::CaptureChanged => "capture",
        WindowEvent::Close => "close",
    }
}

fn classify_card_hit(act: CardHitAction) -> &'static str {
    match act {
        CardHitAction::None => "none",
        CardHitAction::ThemeToggle => "theme",
        CardHitAction::Refresh => "refresh",
        CardHitAction::ModePlans => "plans",
        CardHitAction::ModeMetered => "metered",
        CardHitAction::ToggleStyle => "style",
        CardHitAction::PrevPlan => "prev",
        CardHitAction::NextPlan => "next",
        CardHitAction::PlanRow(_) => "plan_row",
        CardHitAction::MeteredRow(_) => "metered_row",
        CardHitAction::AgentFooter => "agent_footer",
    }
}

fn classify_menu_action(act: MenuAction) -> &'static str {
    match act {
        MenuAction::Refresh => "refresh",
        MenuAction::SelectPlan(_) => "select_plan",
        MenuAction::OpenDetails => "details",
        MenuAction::OpenMetered => "metered",
        MenuAction::OpenHistory => "history",
        MenuAction::ToggleCard => "toggle_card",
        MenuAction::ToggleIsland => "toggle_island",
        MenuAction::ToggleTopmost => "toggle_topmost",
        MenuAction::ToggleCardPlanMode => "card_plan_mode",
        MenuAction::ToggleCardMeteredMode => "card_metered_mode",
        MenuAction::SetThemeSystem => "theme_system",
        MenuAction::SetThemeLight => "theme_light",
        MenuAction::SetThemeDark => "theme_dark",
        MenuAction::OpenSettings => "settings",
        MenuAction::Exit => "exit",
    }
}

fn classify_main_window_action(act: &MainWindowAction) -> &'static str {
    match act {
        MainWindowAction::None => "none",
        MainWindowAction::Hide => "hide",
        MainWindowAction::ToggleTheme => "toggle_theme",
        MainWindowAction::SetTheme(_) => "set_theme",
        MainWindowAction::ToggleCardStyle => "toggle_card_style",
        MainWindowAction::ToggleTopmost => "toggle_topmost",
        MainWindowAction::RefreshNow => "refresh",
        MainWindowAction::HistoryAccountChanged(_) => "hist_acc_changed",
        MainWindowAction::PrefsSaved { .. } => "prefs_saved",
        MainWindowAction::HookupMenu => "hookup_menu",
        MainWindowAction::FetchModelsAsync { .. } => "fetch_models",
        MainWindowAction::ProbeAgentsAsync { .. } => "probe_agents",
        MainWindowAction::ExportReady { .. } => "export_ready",
    }
}

fn classify_hit_action(act: &HitAction) -> &'static str {
    match act {
        HitAction::None => "none",
        HitAction::ChromeMinimize => "min",
        HitAction::ChromeMaximize => "max",
        HitAction::ChromeClose => "close",
        HitAction::ChromeTheme => "theme",
        HitAction::ToggleSidebar => "tog_sidebar",
        HitAction::OpenAboutPrefs => "open_about",
        HitAction::SwitchTab(_) => "tab",
        HitAction::SelectPlan(_) => "sel_plan",
        HitAction::SelectOverviewMode(_) => "ov_mode",
        HitAction::ToggleOverviewSort => "ov_sort",
        HitAction::CopyDiagnostics => "copy_diag",
        HitAction::RefreshNow => "refresh",
        HitAction::TogglePlanDropdown => "plan_dd",
        HitAction::HookupMenu(_) => "hookup_menu",
        HitAction::HookupMenuTarget(_, _) => "hookup_target",
        HitAction::ToggleMeteredBreakdown => "met_break",
        HitAction::JumpModelTokens(_) => "jump_tok",
        HitAction::ToggleAgentExpandAll => "ag_exp_all",
        HitAction::ToggleSubagentExpand(_) => "sub_exp",
        HitAction::SelectTokenRange(_) => "tok_range",
        HitAction::ToggleTokenCurrency => "tok_cur",
        HitAction::ToggleTokenSourceDropdown => "tok_src_dd",
        HitAction::SelectTokenSource(_) => "tok_src",
        HitAction::ToggleTokenModelDropdown => "tok_mod_dd",
        HitAction::SelectTokenModel(_) => "tok_mod",
        HitAction::SelectTokenSort(_) => "tok_sort",
        HitAction::ResetTokenSession => "tok_reset",
        HitAction::ClearTokenModelFilter => "tok_clr",
        HitAction::CopyTokenSummary => "tok_copy",
        HitAction::ExportTokenCsv => "tok_csv",
        HitAction::ToggleSparklineMode(_) => "spark_mode",
        HitAction::SelectHistoryMode(_) => "hist_mode",
        HitAction::SelectHistoryRange(_) => "hist_range",
        HitAction::SelectHistoryWindowKind(_) => "hist_win",
        HitAction::ToggleHistoryCurrency => "hist_cur",
        HitAction::ToggleHistoryMetricDropdown => "hist_met_dd",
        HitAction::SelectHistoryMetric(_) => "hist_met",
        HitAction::ToggleHistoryAccountDropdown => "hist_acc_dd",
        HitAction::SelectHistoryAccount(_) => "hist_acc",
        HitAction::ToggleHistoryTable => "hist_tbl",
        HitAction::SortHistoryTable(_) => "hist_sort",
        HitAction::ExportHistoryCsv => "hist_csv",
        HitAction::ExportHistoryJson => "hist_json",
        HitAction::SelectSettingsSubtab(_) => "set_tab",
        HitAction::ToggleCardStyle => "set_style",
        HitAction::ToggleTopmost => "set_top",
        HitAction::SettingsToggleSection(_) => "set_sec",
        HitAction::SettingsToggleReveal(_) => "set_rev",
        HitAction::SettingsAddPlanAccount => "acc_add",
        HitAction::SettingsSelectPlanAccount(_) => "acc_sel",
        HitAction::SettingsSelectAccountProvider(_) => "acc_prov",
        HitAction::SettingsSelectAccountRegion(_) => "acc_reg",
        HitAction::SettingsSelectAccountScope(_) => "acc_scope",
        HitAction::SettingsTestAccountConnectivity => "acc_test",
        HitAction::SettingsSaveAccount => "acc_save",
        HitAction::SettingsDeletePlanAccount => "acc_del",
        HitAction::SettingsToggleAccountNotify => "acc_notify",
        HitAction::SettingsPushPlanToHookup(_) => "acc_push",
        HitAction::SettingsRefreshBalances => "met_ref",
        HitAction::SettingsAddMeteredAccount => "met_add",
        HitAction::SettingsSelectMeteredAccount(_) => "met_sel",
        HitAction::SettingsDeleteMeteredAccount => "met_del",
        HitAction::SettingsToggleMeteredCurrency => "met_cur",
        HitAction::SettingsToggleMeteredAccount(_) => "met_tog",
        HitAction::SettingsToggleProxy => "met_proxy",
        HitAction::SettingsCopyProxyToken => "met_tok",
        HitAction::SettingsToggleLogSource(_) => "met_log",
        HitAction::SettingsToggleMeteredOrca => "met_orca",
        HitAction::SettingsToggleMeteredFxEnabled => "met_fx",
        HitAction::SettingsToggleMeteredIncludeUsage => "met_inc_u",
        HitAction::SettingsToggleMeteredRespectEnvProxy => "met_env_px",
        HitAction::SettingsToggleMeteredUnauthPassthrough => "met_unauth",
        HitAction::SettingsToggleMeteredAlert => "met_alert",
        HitAction::SettingsSaveMetered => "met_save",
        HitAction::SettingsSetTheme(_) => "pref_theme",
        HitAction::SettingsToggleStartup => "pref_start",
        HitAction::SettingsToggleDefaultCard => "pref_card",
        HitAction::SettingsSavePrefs => "pref_save",
        HitAction::SettingsExportConfig => "pref_exp",
        HitAction::SettingsToggleAgentMaster => "ag_master",
        HitAction::SettingsToggleAgentIsland => "ag_island",
        HitAction::SettingsToggleAgentOnCard => "ag_card",
        HitAction::SettingsToggleAgentItem(_) => "ag_item",
        HitAction::SettingsToggleAgentNotifyComplete => "ag_nc",
        HitAction::SettingsToggleAgentNotifySubagent => "ag_ns",
        HitAction::SettingsToggleAgentNotifyApproval => "ag_na",
        HitAction::SettingsToggleAgentIdleIsland => "ag_idle",
        HitAction::SettingsToggleAgentOrca => "ag_orca",
        HitAction::SettingsInstallClaudeHook => "ag_inst_cc",
        HitAction::SettingsRemoveClaudeHook => "ag_rm_cc",
        HitAction::SettingsCopyAntigravityHook => "ag_cp_ag",
        HitAction::SettingsCopyGenericHook => "ag_cp_gen",
        HitAction::SettingsProbeAgentsNow => "ag_probe",
        HitAction::SettingsSaveAgents => "ag_save",
        HitAction::SettingsSelectHookupCli(_) => "hk_cli",
        HitAction::SettingsSelectHookupProvider(_) => "hk_prov",
        HitAction::SettingsSelectHookupSource(_) => "hk_src",
        HitAction::SettingsToggleMimoReuse => "hk_mimo",
        HitAction::SettingsFetchHookupModels => "hk_fetch",
        HitAction::SettingsApplyHookup => "hk_apply",
        HitAction::SettingsRestoreHookup => "hk_rest",
        HitAction::SettingsSelectHookupApiMode(_) => "hk_api",
        HitAction::SettingsSelectHookupAuthStyle(_) => "hk_auth",
        HitAction::SettingsSelectHookupEffort(_) => "hk_eff",
        HitAction::SettingsSelectHookupRegion(_) => "hk_reg",
        HitAction::SettingsSelectHookupModel(_) => "hk_mod",
        HitAction::SettingsSelectHookupPlanAccount(_) => "hk_plan",
        HitAction::SettingsSelectHookupOpenclawAgent(_) => "hk_oc",
        HitAction::SettingsOpenHookupConfigDir => "hk_dir",
        HitAction::SettingsToggleHookupModelDropdown => "hk_mdd",
        HitAction::SettingsToggleHookupMixedModels => "hk_mix",
        HitAction::SettingsSelectHookupPlanScope(_) => "hk_ps",
        HitAction::SettingsToggleHookupTeamPlan => "hk_team",
        HitAction::SettingsToggleHookupSaveInferenceKey => "hk_sinf",
        HitAction::SettingsToggleConfirmInteractive => "hk_ci",
        HitAction::SettingsToggleConfirmOutOfAllowlist => "hk_cooa",
        HitAction::SettingsToggleConfirmUnofficialDomain => "hk_cud",
        HitAction::SettingsConfirmHookup => "hk_ok",
        HitAction::SettingsCancelHookupConfirm => "hk_can",
        HitAction::SettingsCopyIdeBaseUrl => "hk_ide_url",
        HitAction::SettingsCopyIdeModel => "hk_ide_mod",
        HitAction::SettingsToggleBatchCli(_) => "hk_b_tog",
        HitAction::SettingsToggleBatchUninstalledExpand(_) => "hk_b_exp",
        HitAction::SettingsPreviewBatchHookup => "hk_b_prev",
        HitAction::SettingsUndoBatchHookup => "hk_b_undo",
        HitAction::SettingsDismissBatchBanner => "hk_b_dim",
        HitAction::SettingsBatchConfirmScrollWell => "hk_b_well",
        HitAction::ToggleGroupCollapse(_) => "grp_col",
        HitAction::OpenAgentsSettings => "open_ag_cfg",
        HitAction::ScrollbarTrack => "scroll",
    }
}

#[test]
fn gate1_exhaustive_enum_dispatch_has_no_dead_variants() {
    assert_eq!(classify_window_event(&WindowEvent::Wake), "wake");
    assert_eq!(classify_card_hit(CardHitAction::Refresh), "refresh");
    assert_eq!(
        classify_menu_action(MenuAction::ToggleIsland),
        "toggle_island"
    );
    assert_eq!(
        classify_main_window_action(&MainWindowAction::HookupMenu),
        "hookup_menu"
    );
    assert_eq!(
        classify_hit_action(&HitAction::SettingsSavePrefs),
        "pref_save"
    );
}
