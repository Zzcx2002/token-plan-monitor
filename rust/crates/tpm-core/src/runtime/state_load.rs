#![forbid(unsafe_code)]

//! Live `tpm-core` `data_dir` loader producing an honest `ViewState` snapshot.
//! NEVER uses fixture/mock data: a fresh/empty `data_dir` yields an empty unconfigured state.
//! NEVER reads WinCred, API keys, `.env`, `auth.json`, or SQLite text/body columns.

use std::path::Path;
use std::sync::Arc;
use std::time::Duration;

use crate::atomic_io::acquire_external_config_lock;
use crate::presentation::brand::{brand_display_name, canonical_brand_icon_id};
use crate::schema::agents::{AgentsFile, AGENT_CATALOG_VERSION_V3, V3_AUTO_ENABLED_AGENTS};
use crate::schema::config::{AppearancePreferences, ConfigFile, WidgetFile};
use crate::schema::metered::MeteredPreferences;
use crate::schema::{read_json_value, write_schema_json};
use rust_decimal::Decimal;

use crate::runtime::state::{
    CardMeteredMode, CardPlanMode, CardStyle, CardTabMode, MeteredAccountView, MeteredSummaryView,
    PlanAccountView, ViewState,
};

/// Merge Wave R12B v3 auto-enabled agents into `af` without overwriting explicit user disables
/// or touching `custom_agents`. Isolated from `tpm-oracle` v2 catalog fixtures.
pub fn migrate_agents_v2_to_v3(af: &mut AgentsFile, raw: Option<&serde_json::Value>) -> bool {
    let stored_ver = raw
        .and_then(|v| v.get("agents"))
        .and_then(|a| a.get("catalog_version"))
        .and_then(serde_json::Value::as_u64)
        .and_then(|v| u32::try_from(v).ok())
        .unwrap_or(af.agents.catalog_version);
    if stored_ver >= AGENT_CATALOG_VERSION_V3 {
        return false;
    }
    let explicit_empty = raw
        .and_then(|v| v.get("agents"))
        .and_then(|a| a.get("enabled_agents"))
        .and_then(serde_json::Value::as_array)
        .is_some_and(Vec::is_empty);
    af.agents.catalog_version = AGENT_CATALOG_VERSION_V3;
    if !explicit_empty {
        for &agent_id in V3_AUTO_ENABLED_AGENTS {
            if !af.agents.enabled_agents.iter().any(|x| x == agent_id) {
                af.agents.enabled_agents.push(agent_id.to_string());
            }
        }
    }
    true
}

/// Platform default for `agents.island_show_idle` (`D-34`: `true` on Windows, `false` on macOS).
pub fn default_agents_file_with_idle(default_island_show_idle: bool) -> AgentsFile {
    let mut af = AgentsFile::default();
    af.agents.island_show_idle = default_island_show_idle;
    let _ = migrate_agents_v2_to_v3(&mut af, None);
    af
}

/// Windows `D-34` default: Dynamic Island stays visible in idle mode unless explicitly set `false`.
pub fn default_agents_file_windows() -> AgentsFile {
    default_agents_file_with_idle(true)
}

fn parse_agents_file_with_idle(
    val: &serde_json::Value,
    default_island_show_idle: bool,
) -> AgentsFile {
    let (mut af, _) = AgentsFile::from_json_with_migration(val);
    let _ = migrate_agents_v2_to_v3(&mut af, Some(val));
    let explicit_idle = val
        .get("agents")
        .and_then(|a| a.get("island_show_idle"))
        .and_then(serde_json::Value::as_bool);
    af.agents.island_show_idle = explicit_idle.unwrap_or(default_island_show_idle);
    af
}

/// Read `agents.json` with `3 x 15ms` retry for transient sharing violations.
#[inline(never)]
pub fn read_agents_file_with_retry_default(
    data_dir: &Path,
    default_island_show_idle: bool,
) -> Result<AgentsFile, String> {
    let path = data_dir.join("agents.json");
    let mut last_err = String::new();
    for attempt in 0..3 {
        if attempt > 0 {
            std::thread::sleep(Duration::from_millis(15));
        }
        match read_json_value(&path) {
            Ok(None) => return Ok(default_agents_file_with_idle(default_island_show_idle)),
            Ok(Some(v)) => return Ok(parse_agents_file_with_idle(&v, default_island_show_idle)),
            Err(err) => last_err = err.to_string(),
        }
    }
    Err(last_err)
}

/// Read `agents.json` with `3 x 15ms` retry using the platform `DEFAULT_ISLAND_SHOW_IDLE`.
#[inline(never)]
pub fn read_agents_file_with_retry(data_dir: &Path) -> Result<AgentsFile, String> {
    read_agents_file_with_retry_default(data_dir, crate::runtime::DEFAULT_ISLAND_SHOW_IDLE)
}

/// Locked atomic read-modify-write for `agents.json`. Fail-closed: refuses to write if read fails.
#[inline(never)]
pub fn update_agents_file_locked<F>(data_dir: &Path, mut mutate: F) -> Result<AgentsFile, String>
where
    F: FnMut(&mut AgentsFile),
{
    update_agents_file_locked_dyn(data_dir, &mut mutate)
}

#[inline(never)]
fn update_agents_file_locked_dyn(
    data_dir: &Path,
    mutate: &mut dyn FnMut(&mut AgentsFile),
) -> Result<AgentsFile, String> {
    let path = data_dir.join("agents.json");
    let _lock = acquire_external_config_lock(data_dir, &path, Duration::from_millis(500))
        .map_err(|e| e.to_string())?;
    let mut af = read_agents_file_with_retry(data_dir)?;
    mutate(&mut af);
    write_schema_json(&path, &af, true).map_err(|e| e.to_string())?;
    Ok(af)
}

/// Merge a collector `Wake` snapshot into current UI state without clobbering `active_plan_index`,
/// live `system_is_dark`, or unpersisted dirty preferences (`P0-2`).
#[inline(never)]
pub fn merge_wake_view_state(
    current: &ViewState,
    mut next: ViewState,
    live_system_is_dark: bool,
    has_dirty_prefs: bool,
) -> ViewState {
    next.active_plan_index = if next.accounts.is_empty() {
        0
    } else if let Some(cur_id) = current.active_plan().map(|a| a.id.as_str()) {
        next.accounts
            .iter()
            .position(|a| a.id == cur_id)
            .unwrap_or_else(|| current.active_plan_index.min(next.accounts.len() - 1))
    } else {
        current.active_plan_index.min(next.accounts.len() - 1)
    };
    next.system_is_dark = live_system_is_dark;
    if has_dirty_prefs {
        next.theme_pref = current.theme_pref.clone();
        next.card_style = current.card_style;
        next.card_plan_mode = current.card_plan_mode;
        next.card_metered_mode = current.card_metered_mode;
        next.card_tab_mode = current.card_tab_mode;
        next.top_most = current.top_most;
        if let Some(cur_prefs) = current.m3.as_ref().map(|m| m.dashboard.ui_prefs) {
            let next_m3 = next
                .m3
                .get_or_insert_with(|| Arc::new(crate::runtime::state_m3::M3ViewData::default()));
            Arc::make_mut(next_m3).dashboard.ui_prefs = cur_prefs;
        }
    }
    next
}

/// Build an honest initial `ViewState` from persisted `tpm-core` config files in `data_dir`.
/// Returns an empty/unconfigured state when `data_dir` is fresh or lacks configured accounts.
#[inline(never)]
pub fn load_live_view_state_with_default_idle(
    data_dir: &Path,
    system_is_dark: bool,
    default_island_show_idle: bool,
) -> Arc<ViewState> {
    let agents_file = read_agents_file_with_retry_default(data_dir, default_island_show_idle)
        .unwrap_or_else(|_| default_agents_file_with_idle(default_island_show_idle));
    load_live_view_state_with_agents(data_dir, system_is_dark, &agents_file)
}

#[inline(never)]
pub fn load_live_view_state(data_dir: &Path, system_is_dark: bool) -> Arc<ViewState> {
    load_live_view_state_with_default_idle(
        data_dir,
        system_is_dark,
        crate::runtime::DEFAULT_ISLAND_SHOW_IDLE,
    )
}

#[inline(never)]
pub fn load_live_view_state_with_agents(
    data_dir: &Path,
    system_is_dark: bool,
    agents_file: &AgentsFile,
) -> Arc<ViewState> {
    let config = read_json_value(&data_dir.join("config.json"))
        .ok()
        .flatten()
        .map(|v| ConfigFile::from_json_tolerant(&v))
        .unwrap_or_default();
    let appearance = read_json_value(&data_dir.join("appearance.json"))
        .ok()
        .flatten()
        .map(|v| AppearancePreferences::from_json_tolerant(&v))
        .unwrap_or_default();
    let widget = read_json_value(&data_dir.join("widget.json"))
        .ok()
        .flatten()
        .map(|v| WidgetFile::from_json_tolerant(&v))
        .unwrap_or_default();
    let metered_prefs = read_json_value(&data_dir.join("metered.json"))
        .ok()
        .flatten()
        .map(|v| MeteredPreferences::from_json_tolerant(&v))
        .unwrap_or_default();

    let accounts: Vec<PlanAccountView> = config
        .settings
        .accounts
        .iter()
        .filter(|a| a.enabled)
        .map(|a| {
            let name = if !a.label.trim().is_empty() {
                a.label.trim().to_string()
            } else {
                let bn = brand_display_name(&a.provider);
                if !bn.is_empty() {
                    bn.to_string()
                } else {
                    a.provider.clone()
                }
            };
            let mut view = PlanAccountView {
                id: a.account_id.clone(),
                name,
                brand_id: canonical_brand_icon_id(&a.provider)
                    .unwrap_or("")
                    .to_string(),
                tone: "unconfigured".to_string(),
                ..Default::default()
            };
            crate::runtime::plan_projection::apply_plan_tier_override(&mut view, a);
            view
        })
        .collect();

    let metered_accounts: Vec<MeteredAccountView> = metered_prefs
        .accounts
        .iter()
        .filter(|a| a.enabled)
        .map(|a| {
            let name = if !a.label.trim().is_empty() {
                a.label.trim().to_string()
            } else {
                let bn = brand_display_name(&a.provider);
                if !bn.is_empty() {
                    bn.to_string()
                } else {
                    a.provider.clone()
                }
            };
            MeteredAccountView {
                name,
                brand_id: canonical_brand_icon_id(&a.provider)
                    .unwrap_or("")
                    .to_string(),
                today_cost: Decimal::ZERO,
                today_tokens: 0,
                live_tok_s: 0.0,
                balance: None,
                balance_alert: false,
                points_balance: None,
                is_estimated: false,
            }
        })
        .collect();

    let updated_label = if accounts.is_empty() && metered_accounts.is_empty() {
        "未配置".to_string()
    } else {
        "待刷新".to_string()
    };

    let card_style = if appearance.quota_style == "ring" {
        CardStyle::Ring
    } else {
        CardStyle::Bar
    };
    let card_plan_mode = if appearance.card_plan_mode == "stacked" {
        CardPlanMode::Stacked
    } else {
        CardPlanMode::Single
    };
    let card_metered_mode = if appearance.card_metered_mode == "summary" {
        CardMeteredMode::Summary
    } else {
        CardMeteredMode::Stacked
    };
    let card_tab_mode = if appearance
        .extra
        .get("card_tab_mode")
        .and_then(serde_json::Value::as_str)
        == Some("metered")
    {
        CardTabMode::Metered
    } else {
        CardTabMode::Plans
    };

    let currency_code = if metered_prefs.fx.target_currency == "USD" {
        "USD"
    } else {
        "CNY"
    }
    .to_string();
    let currency_symbol = if currency_code == "USD" { "$" } else { "¥" }.to_string();

    let dashboard =
        crate::runtime::state_dashboard::DashboardViewData::from_appearance(&appearance);
    let (agent_enabled, agent_show_island, agent_show_on_card, agent_island_show_idle) = (
        agents_file.agents.enabled,
        agents_file.agents.show_floating_island,
        agents_file.agents.show_on_card,
        agents_file.agents.island_show_idle,
    );

    Arc::new(ViewState {
        accounts,
        active_plan_index: 0,
        metered: MeteredSummaryView {
            enabled: !metered_accounts.is_empty(),
            today_cost: Decimal::ZERO,
            month_cost: Decimal::ZERO,
            currency_symbol,
            currency_code,
            usd_to_cny_rate: crate::runtime::str_kit::parse_usd_to_cny_rate(
                &metered_prefs.fx.rates,
            ),
            is_estimated: false,
            today_tokens: 0,
            today_dims: crate::runtime::state_m3::TokenDims::default(),
            live_tok_s: 0.0,
            accounts: metered_accounts,
        },
        agents: Vec::new(),
        agent_overflow: 0,
        updated_label,
        is_refreshing: false,
        theme_pref: appearance.theme,
        system_is_dark,
        card_style,
        card_plan_mode,
        card_metered_mode,
        card_tab_mode,
        top_most: widget.widget.topmost,
        agent_enabled,
        agent_show_island,
        agent_show_on_card,
        agent_island_show_idle,
        m3: Some(Arc::new(crate::runtime::state_m3::M3ViewData {
            dashboard,
            ..crate::runtime::state_m3::M3ViewData::default()
        })),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn empty_data_dir_loads_unconfigured_state_without_fixtures() {
        let dir = std::env::temp_dir().join(format!(
            "tpm-m2b-empty-live-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let _ = std::fs::create_dir_all(&dir);
        let state = load_live_view_state(&dir, false);
        assert!(state.accounts.is_empty(), "must never inject fixture plans");
        assert!(state.agents.is_empty(), "must never inject fixture agents");
        assert!(!state.metered.enabled, "must not fabricate metered data");
        assert_eq!(state.worst_quota_tone(), "unconfigured");
        assert_eq!(state.updated_label, "未配置");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn cold_load_respects_agents_json_opt_out_flags() {
        let dir =
            std::env::temp_dir().join(format!("tpm-cold-agents-{}", uuid::Uuid::new_v4().simple()));
        let _ = std::fs::create_dir_all(&dir);
        let json = serde_json::json!({
            "schema_version": 1,
            "agents": {
                "enabled": false,
                "show_floating_island": false,
                "show_on_card": false
            }
        });
        let _ = std::fs::write(dir.join("agents.json"), json.to_string());
        let state = load_live_view_state(&dir, false);
        assert!(!state.agent_enabled);
        assert!(!state.agent_show_island);
        assert!(!state.agent_show_on_card);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn d34_defaults_idle_true_and_preserves_explicit_false_and_refuses_corrupt_write() {
        let dir = std::env::temp_dir().join(format!("tpm-d34-{}", uuid::Uuid::new_v4().simple()));
        let _ = std::fs::create_dir_all(&dir);
        assert!(load_live_view_state_with_default_idle(&dir, false, true).agent_island_show_idle);
        assert!(!load_live_view_state_with_default_idle(&dir, false, false).agent_island_show_idle);

        let omitted = serde_json::json!({ "schema_version": 2, "agents": { "enabled": true } });
        let _ = std::fs::write(dir.join("agents.json"), omitted.to_string());
        assert!(load_live_view_state_with_default_idle(&dir, false, true).agent_island_show_idle);
        assert!(!load_live_view_state_with_default_idle(&dir, false, false).agent_island_show_idle);

        let explicit_false_raw = r#"{"schema_version":2,"agents":{"island_show_idle":false}}"#;
        let _ = std::fs::write(dir.join("agents.json"), explicit_false_raw);
        assert!(!load_live_view_state(&dir, false).agent_island_show_idle);
        assert_eq!(
            std::fs::read_to_string(dir.join("agents.json"))
                .ok()
                .as_deref(),
            Some(explicit_false_raw)
        );

        let corrupt = "{not valid json";
        let _ = std::fs::write(dir.join("agents.json"), corrupt);
        assert!(read_agents_file_with_retry(&dir).is_err());
        assert!(update_agents_file_locked(&dir, |af| af.agents.enabled = false).is_err());
        assert_eq!(
            std::fs::read_to_string(dir.join("agents.json"))
                .ok()
                .as_deref(),
            Some(corrupt)
        );
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn p0_2_merge_wake_preserves_active_plan_live_dark_and_dirty_prefs() {
        let acc = |id: &str| PlanAccountView {
            id: id.to_string(),
            name: id.to_string(),
            brand_id: String::new(),
            tone: "ok".to_string(),
            ..Default::default()
        };
        let mut cur = (*load_live_view_state(Path::new("nonexistent-tpm-test"), false)).clone();
        cur.accounts = vec![acc("a1"), acc("a2")];
        cur.active_plan_index = 1;
        cur.theme_pref = "dark".to_string();
        cur.card_style = CardStyle::Ring;
        cur.top_most = false;

        let mut next = (*load_live_view_state(Path::new("nonexistent-tpm-test"), false)).clone();
        next.accounts = vec![acc("a0"), acc("a1"), acc("a2")];
        next.active_plan_index = 0;
        next.theme_pref = "light".to_string();
        next.card_style = CardStyle::Bar;
        next.top_most = true;

        let dirty = merge_wake_view_state(&cur, next.clone(), true, true);
        assert_eq!(dirty.active_plan_index, 2);
        assert!(dirty.system_is_dark);
        assert_eq!(dirty.theme_pref, "dark");
        assert_eq!(dirty.card_style, CardStyle::Ring);
        assert!(!dirty.top_most);

        let clean = merge_wake_view_state(&cur, next, true, false);
        assert_eq!(clean.active_plan_index, 2);
        assert!(clean.system_is_dark);
        assert_eq!(clean.theme_pref, "light");
        assert_eq!(clean.card_style, CardStyle::Bar);
        assert!(clean.top_most);
    }

    #[test]
    fn r11_cold_start_initializes_dashboard_prefs_and_debounce_guards_wake_race(
    ) -> Result<(), &'static str> {
        use crate::runtime::state_dashboard::{DashboardDensity, PaletteId};

        let dir =
            std::env::temp_dir().join(format!("tpm-r11-prefs-{}", uuid::Uuid::new_v4().simple()));
        let _ = std::fs::create_dir_all(&dir);
        let appearance_json = serde_json::json!({
            "theme": "dark",
            "dashboard_density": "classic",
            "color_palette": "teal"
        });
        let _ = std::fs::write(dir.join("appearance.json"), appearance_json.to_string());
        let st = load_live_view_state(&dir, false);
        let prefs = st.m3.as_ref().ok_or("m3 initialized")?.dashboard.ui_prefs;
        assert_eq!(prefs.density, DashboardDensity::Classic);
        assert_eq!(prefs.palette, PaletteId::Teal);

        let bad_json = serde_json::json!({
            "dashboard_density": "invalid_density",
            "color_palette": "invalid_palette"
        });
        let _ = std::fs::write(dir.join("appearance.json"), bad_json.to_string());
        let fb = load_live_view_state(&dir, false);
        let fb_prefs = fb.m3.as_ref().ok_or("m3 initialized")?.dashboard.ui_prefs;
        assert_eq!(fb_prefs.density, DashboardDensity::Bento);
        assert_eq!(fb_prefs.palette, PaletteId::Blue);
        let _ = std::fs::remove_dir_all(&dir);

        // Simulate 250ms debounce wake race: dirty prefs win, clean wake updates.
        let mut cur = (*st).clone();
        let mut next = (*fb).clone();
        let m3_cur = Arc::make_mut(cur.m3.as_mut().ok_or("cur m3")?);
        m3_cur.dashboard.ui_prefs.palette = PaletteId::Hc;
        m3_cur.dashboard.ui_prefs.density = DashboardDensity::Classic;
        let m3_next = Arc::make_mut(next.m3.as_mut().ok_or("next m3")?);
        m3_next.dashboard.ui_prefs.palette = PaletteId::Warm;
        m3_next.dashboard.ui_prefs.density = DashboardDensity::Bento;

        let dirty = merge_wake_view_state(&cur, next.clone(), false, true);
        let dirty_prefs = dirty.m3.as_ref().ok_or("dirty m3")?.dashboard.ui_prefs;
        assert_eq!(dirty_prefs.palette, PaletteId::Hc);
        assert_eq!(dirty_prefs.density, DashboardDensity::Classic);

        let clean = merge_wake_view_state(&cur, next, false, false);
        let clean_prefs = clean.m3.as_ref().ok_or("clean m3")?.dashboard.ui_prefs;
        assert_eq!(clean_prefs.palette, PaletteId::Warm);
        assert_eq!(clean_prefs.density, DashboardDensity::Bento);
        Ok(())
    }
}
