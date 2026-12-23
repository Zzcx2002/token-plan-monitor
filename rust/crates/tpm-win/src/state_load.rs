#![forbid(unsafe_code)]

//! Live `tpm-core` `data_dir` loader producing an honest `ViewState` snapshot.
//! NEVER uses fixture/mock data: a fresh/empty `data_dir` yields an empty unconfigured state.
//! NEVER reads WinCred, API keys, `.env`, `auth.json`, or SQLite text/body columns.

use std::path::Path;
use std::sync::Arc;

use rust_decimal::Decimal;
use tpm_core::schema::config::{AppearancePreferences, ConfigFile, WidgetFile};
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::read_json_value;

use crate::state::{
    CardMeteredMode, CardPlanMode, CardStyle, CardTabMode, MeteredAccountView, MeteredSummaryView,
    PlanAccountView, ViewState,
};

/// Build an honest initial `ViewState` from persisted `tpm-core` config files in `data_dir`.
/// Returns an empty/unconfigured state when `data_dir` is fresh or lacks configured accounts.
pub fn load_live_view_state(data_dir: &Path, system_is_dark: bool) -> Arc<ViewState> {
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
                a.provider.clone()
            };
            PlanAccountView {
                id: a.account_id.clone(),
                name,
                brand_id: provider_to_brand(&a.provider).to_string(),
                tone: "unconfigured".to_string(),
                windows: Vec::new(),
                last_error: None,
                is_stale: false,
            }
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
                a.provider.clone()
            };
            MeteredAccountView {
                name,
                brand_id: provider_to_brand(&a.provider).to_string(),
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

    let (agent_enabled, agent_show_island, agent_show_on_card, agent_island_show_idle) =
        read_json_value(&data_dir.join("agents.json"))
            .ok()
            .flatten()
            .map(|v| {
                let (af, _) = tpm_core::schema::agents::AgentsFile::from_json_with_migration(&v);
                (
                    af.agents.enabled,
                    af.agents.show_floating_island,
                    af.agents.show_on_card,
                    af.agents.island_show_idle,
                )
            })
            .unwrap_or((true, true, true, false));

    Arc::new(ViewState {
        accounts,
        active_plan_index: 0,
        metered: MeteredSummaryView {
            enabled: !metered_accounts.is_empty(),
            today_cost: Decimal::ZERO,
            month_cost: Decimal::ZERO,
            currency_symbol,
            currency_code,
            is_estimated: false,
            today_tokens: 0,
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
        m3: None,
    })
}

fn provider_to_brand(provider: &str) -> &'static str {
    let p = provider.to_ascii_lowercase();
    if p.contains("claude") || p.contains("anthropic") {
        "claude"
    } else if p.contains("kimi") || p.contains("moonshot") {
        "kimi"
    } else if p.contains("mimo") || p.contains("xiaomi") {
        "xiaomi_mimo"
    } else if p.contains("bailian") || p.contains("qwen") || p.contains("dashscope") {
        "bailian"
    } else if p.contains("deepseek") {
        "deepseek"
    } else if p.contains("volc") || p.contains("ark") || p.contains("doubao") {
        "volcengine"
    } else if p.contains("glm") || p.contains("zhipu") {
        "glm"
    } else if p.contains("minimax") {
        "minimax"
    } else if p.contains("gemini") {
        "gemini"
    } else {
        "openai"
    }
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
}
