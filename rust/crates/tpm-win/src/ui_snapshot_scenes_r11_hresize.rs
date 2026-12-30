#![forbid(unsafe_code)]

//! Wave R11 Lane 2 horizontal-resize / wide-column / sidebar-seam snapshot scenes (11 of 30):
//! wide Settings, ultrawide prefs switcher page, 920 rail Settings, 1280 3-col Hookup, 1440 drawer,
//! wide History metered/plans, ultrawide Overview+Agent tree, and `840 -> 799` collapse seam.

use chrono::NaiveDate;

use crate::collector_plan_view::RESET_PENDING_LABEL;
use crate::main_window::settings::hookup_batch_state::CliDrawerOverride;
use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::SidebarSnapshotOpts;
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{PlanAccountView, WindowQuotaView};
use crate::state_dashboard::{DashboardDensity, HeatmapTier, PaletteId};
use crate::state_m3::{HistoryMode, MainTab};
use crate::ui_snapshot_scenes::SnapshotScene;
use crate::ui_snapshot_scenes_r10b::{base_r10b_account_settings, base_r10b_hookup_settings};
use crate::ui_snapshot_scenes_r11::{push_r11_main, r11_rich_state};

pub(crate) const R11_FIXED_DATE: (i32, u32, u32) = (2026, 12, 29);

fn mk_win(label: &str, used: f64, reset: &str, tone: &str, risk: &str) -> WindowQuotaView {
    WindowQuotaView {
        label: label.to_string(),
        used_percent: used,
        reset_label: reset.to_string(),
        tone: tone.to_string(),
        risk: risk.to_string(),
        threshold_percent: 20.0,
        ..Default::default()
    }
}

pub(crate) fn r11_accounts() -> Vec<PlanAccountView> {
    vec![
        PlanAccountView {
            id: "r11-volc".to_string(),
            name: "火山方舟 Coding".to_string(),
            brand_id: "volcengine".to_string(),
            tone: "ok".to_string(),
            windows: vec![
                mk_win("5h 窗口", 28.0, "2h 15m", "ok", ""),
                mk_win("周窗口", 46.0, "3d 4h", "ok", ""),
            ],
            is_stale: false,
            last_error: None,
            stale_hint: None,
            updated_hint: Some("上次更新 12-30 14:32".to_string()),
            ..Default::default()
        },
        PlanAccountView {
            id: "r11-qwen".to_string(),
            name: "通义千问 · 示例".to_string(),
            brand_id: "qwen".to_string(),
            tone: "ok".to_string(),
            windows: vec![mk_win("5h 窗口", 61.0, "48m", "ok", "")],
            is_stale: true,
            last_error: None,
            stale_hint: Some("客户端未运行或刷新超时，展示缓存配额".to_string()),
            updated_hint: Some("上次更新 12-28 14:30".to_string()),
            ..Default::default()
        },
        PlanAccountView {
            id: "r11-ds".to_string(),
            name: "深度求索 · 示例".to_string(),
            brand_id: "deepseek".to_string(),
            tone: "warning".to_string(),
            windows: vec![
                mk_win(
                    "5h 窗口",
                    76.0,
                    RESET_PENDING_LABEL,
                    "warning",
                    RESET_PENDING_LABEL,
                ),
                mk_win("周窗口", 52.0, "2d 6h", "ok", ""),
            ],
            is_stale: false,
            last_error: None,
            stale_hint: None,
            updated_hint: Some("上次更新 12-30 14:31".to_string()),
            ..Default::default()
        },
        PlanAccountView {
            id: "r11-glm".to_string(),
            name: "智谱清言 · 示例".to_string(),
            brand_id: "glm".to_string(),
            tone: "ok".to_string(),
            windows: vec![mk_win("5h 窗口", 18.0, "4h 05m", "ok", "")],
            is_stale: false,
            last_error: None,
            stale_hint: None,
            updated_hint: Some("上次更新 12-30 14:32".to_string()),
            ..Default::default()
        },
    ]
}

pub(crate) fn r11_heatmap_anchor() -> NaiveDate {
    NaiveDate::from_ymd_opt(R11_FIXED_DATE.0, R11_FIXED_DATE.1, R11_FIXED_DATE.2)
        .unwrap_or(NaiveDate::MIN)
}

pub(crate) fn heatmap_entry_at(idx: usize) -> (NaiveDate, HeatmapTier, u64, f64) {
    let anchor = r11_heatmap_anchor();
    let date = anchor - chrono::Duration::days((83 - idx) as i64);
    if idx < 64 {
        return (date, HeatmapTier::BeforeCollection, 0, 0.0);
    }
    let tiers = [
        HeatmapTier::Zero,
        HeatmapTier::Level1,
        HeatmapTier::Level2,
        HeatmapTier::Level3,
        HeatmapTier::Level4,
    ];
    let k = idx - 64;
    let tier = tiers[k % tiers.len()];
    let total = match tier {
        HeatmapTier::Zero => 0,
        HeatmapTier::Level1 => 120_000 + k as u64 * 35_000,
        HeatmapTier::Level2 => 1_800_000 + k as u64 * 90_000,
        HeatmapTier::Level3 => 6_200_000 + k as u64 * 160_000,
        _ => 18_500_000 + k as u64 * 310_000,
    };
    (date, tier, total, total as f64 * 0.0000018)
}

fn pref_settings_wide(subtab: usize) -> SettingsState {
    SettingsState {
        active_subtab: subtab,
        prefers_reduced_motion: true,
        ..SettingsState::default()
    }
}

pub(crate) fn push_hresize(
    out: &mut Vec<SnapshotScene>,
    dark_base: crate::state::ViewState,
    light_base: crate::state::ViewState,
) {
    // 1-2: Settings Account wide 1280 (`1280x720` L/D, `cw=1064 -> 880` centered column).
    for (is_dark, base) in [(false, light_base.clone()), (true, dark_base.clone())] {
        let st = r11_rich_state(&base, is_dark, PaletteId::Blue, DashboardDensity::Bento);
        push_r11_main(
            out,
            "settings_r11_account_wide_1280",
            is_dark,
            st,
            MainTab::Settings,
            1280.0,
            720.0,
            0.0,
            SidebarSnapshotOpts::default(),
            OverviewTabState::default(),
            TokensTabState::default(),
            HistoryTabState::default(),
            base_r10b_account_settings(),
        );
    }

    // 3: Settings Preferences ultrawide 1440 (`1440x800` L, subtab 2 with density/palette cards).
    let st_prefs = r11_rich_state(&light_base, false, PaletteId::Teal, DashboardDensity::Bento);
    let mut prefs_se = pref_settings_wide(2);
    prefs_se
        .expanded_sections
        .insert("prefs:advanced".to_string());
    push_r11_main(
        out,
        "settings_r11_prefs_ultrawide_1440",
        false,
        st_prefs,
        MainTab::Settings,
        1440.0,
        800.0,
        0.0,
        SidebarSnapshotOpts::default(),
        OverviewTabState::default(),
        TokensTabState::default(),
        HistoryTabState::default(),
        prefs_se,
    );

    // 4: Settings Account 920 rail (`920x640` D, `user_collapsed=true`, `cw=832dp`).
    let st_rail = r11_rich_state(&dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    push_r11_main(
        out,
        "settings_r11_account_rail_920",
        true,
        st_rail,
        MainTab::Settings,
        920.0,
        640.0,
        0.0,
        SidebarSnapshotOpts {
            user_collapsed: true,
            ..SidebarSnapshotOpts::default()
        },
        OverviewTabState::default(),
        TokensTabState::default(),
        HistoryTabState::default(),
        base_r10b_account_settings(),
    );

    // 5-6: Hookup 9-CLI 3-column 1280 (`1280x720` L/D, `cw=1064 -> 1040` column, `>=900` 3-col).
    for (is_dark, base) in [(false, light_base.clone()), (true, dark_base.clone())] {
        let st = r11_rich_state(&base, is_dark, PaletteId::Indigo, DashboardDensity::Bento);
        push_r11_main(
            out,
            "hookup_r11_9cli_3col_1280",
            is_dark,
            st,
            MainTab::Hookup,
            1280.0,
            720.0,
            0.0,
            SidebarSnapshotOpts::default(),
            OverviewTabState::default(),
            TokensTabState::default(),
            HistoryTabState::default(),
            base_r10b_hookup_settings(),
        );
    }

    // 7: Hookup ultrawide 1440 inline drawer (`1440x800` D, zcode drawer override expanded).
    let st_drawer = r11_rich_state(&dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    let mut drawer_se = base_r10b_hookup_settings();
    drawer_se.hookup_cli = "zcode".to_string();
    drawer_se.hookup_batch.expanded_drawer_cli = Some("zcode".to_string());
    drawer_se.hookup_batch.cli_overrides.insert(
        "zcode".to_string(),
        CliDrawerOverride {
            model_override: Some("doubao-seed-code".to_string()),
            api_mode: Some("openai-chat-completions".to_string()),
            ..CliDrawerOverride::default()
        },
    );
    push_r11_main(
        out,
        "hookup_r11_wide_1440_drawer",
        true,
        st_drawer,
        MainTab::Hookup,
        1440.0,
        800.0,
        200.0,
        SidebarSnapshotOpts::default(),
        OverviewTabState::default(),
        TokensTabState::default(),
        HistoryTabState::default(),
        drawer_se,
    );

    // 8: History metered wide (`1280x720` D).
    let st_hm = r11_rich_state(&dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    push_r11_main(
        out,
        "history_r11_metered_wide_1280",
        true,
        st_hm,
        MainTab::History,
        1280.0,
        720.0,
        0.0,
        SidebarSnapshotOpts::default(),
        OverviewTabState::default(),
        TokensTabState::default(),
        HistoryTabState {
            mode: HistoryMode::Metered,
            ..HistoryTabState::default()
        },
        pref_settings_wide(0),
    );

    // 9: History plans wide (`1440x800` L).
    let st_hp = r11_rich_state(&light_base, false, PaletteId::Blue, DashboardDensity::Bento);
    push_r11_main(
        out,
        "history_r11_plans_wide_1440",
        false,
        st_hp,
        MainTab::History,
        1440.0,
        800.0,
        0.0,
        SidebarSnapshotOpts::default(),
        OverviewTabState::default(),
        TokensTabState::default(),
        HistoryTabState {
            mode: HistoryMode::Plans,
            ..HistoryTabState::default()
        },
        pref_settings_wide(0),
    );

    // 10: Ultrawide Overview (`1440x800` D, rail `cw=1352dp`: Hero + 2x2 plan grid + Agent tree).
    let st_uw = r11_rich_state(&dark_base, true, PaletteId::Indigo, DashboardDensity::Bento);
    push_r11_main(
        out,
        "overview_tokens_r11_ultrawide_1440",
        true,
        st_uw,
        MainTab::Overview,
        1440.0,
        800.0,
        0.0,
        SidebarSnapshotOpts {
            user_collapsed: true,
            ..SidebarSnapshotOpts::default()
        },
        OverviewTabState {
            overview_mode: 1,
            ..OverviewTabState::default()
        },
        TokensTabState::default(),
        HistoryTabState::default(),
        pref_settings_wide(0),
    );

    // 11: Collapse seam `840 -> 799 -> 840dp` at `799x640` D (auto rail `sb=56`, `cw=711` Bento 1-col).
    let st_seam = r11_rich_state(&dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    push_r11_main(
        out,
        "collapse_seam_840_to_799",
        true,
        st_seam,
        MainTab::Overview,
        799.0,
        640.0,
        0.0,
        SidebarSnapshotOpts::default(),
        OverviewTabState {
            overview_mode: 1,
            ..OverviewTabState::default()
        },
        TokensTabState::default(),
        HistoryTabState::default(),
        pref_settings_wide(0),
    );
}
