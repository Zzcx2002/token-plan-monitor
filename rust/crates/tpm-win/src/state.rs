#![forbid(unsafe_code)]

//! Immutable `Arc<ViewState>` snapshots, `AppPersistence` (`widget.json`, `appearance.json`,
//! `window_geometry.json` preserving unknown keys), and isolated offline fixture data.

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use rust_decimal::Decimal;
use tpm_core::error::CoreResult;
use tpm_core::schema::config::{
    parse_window_geometry, AppearancePreferences, WidgetFile, WindowGeometry,
};
use tpm_core::schema::{read_json_value, write_schema_json};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardStyle {
    Bar,
    Ring,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardPlanMode {
    Single,
    Stacked,
}

#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardMeteredMode {
    Summary,
    Stacked,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardTabMode {
    Plans,
    Metered,
}

#[derive(Debug, Clone, PartialEq)]
pub struct WindowQuotaView {
    pub label: String,
    pub used_percent: f64,
    pub tone: String,
    pub risk: String,
    pub threshold_percent: f64,
    pub reset_label: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct PlanAccountView {
    pub id: String,
    pub name: String,
    pub brand_id: String,
    pub tone: String,
    pub windows: Vec<WindowQuotaView>,
    pub last_error: Option<String>,
    pub is_stale: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct MeteredAccountView {
    pub name: String,
    pub brand_id: String,
    pub today_cost: Decimal,
    pub today_tokens: u64,
    pub live_tok_s: f64,
    pub balance: Option<Decimal>,
    pub balance_alert: bool,
    pub points_balance: Option<Decimal>,
    pub is_estimated: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct MeteredSummaryView {
    pub enabled: bool,
    pub today_cost: Decimal,
    pub month_cost: Decimal,
    pub currency_symbol: String,
    pub currency_code: String,
    pub usd_to_cny_rate: Option<Decimal>,
    pub is_estimated: bool,
    pub today_tokens: u64,
    #[allow(dead_code)]
    pub today_dims: crate::state_m3::TokenDims,
    pub live_tok_s: f64,
    pub accounts: Vec<MeteredAccountView>,
}

#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AgentPhase {
    Running,
    WaitingApproval,
    Waiting,
    Completed,
    Idle,
}

impl AgentPhase {
    pub const fn is_pulsing(self) -> bool {
        matches!(self, Self::Running | Self::WaitingApproval)
    }

    #[allow(dead_code)]
    pub const fn status_label(&self) -> &'static str {
        match self {
            Self::Running => "执行中",
            Self::WaitingApproval => "等待审批",
            Self::Waiting => "等待中",
            Self::Completed => "已完成",
            Self::Idle => "等待中",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AgentRowView {
    pub title: String,
    pub brand_id: String,
    pub phase: AgentPhase,
    pub status_text: String,
    pub is_subagent: bool,
    pub is_last_child: bool,
    pub elapsed_label: String,
    pub subagent_count: usize,
    pub subagent_kind: String,
    pub elapsed_base_secs: Option<u64>,
    pub is_orca: bool,
    #[allow(dead_code)]
    pub is_bot: bool,
    pub source: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ViewState {
    pub accounts: Vec<PlanAccountView>,
    pub active_plan_index: usize,
    pub metered: MeteredSummaryView,
    pub agents: Vec<AgentRowView>,
    pub agent_overflow: usize,
    pub updated_label: String,
    pub is_refreshing: bool,
    pub theme_pref: String,
    pub system_is_dark: bool,
    pub card_style: CardStyle,
    pub card_plan_mode: CardPlanMode,
    pub card_metered_mode: CardMeteredMode,
    pub card_tab_mode: CardTabMode,
    pub top_most: bool,
    pub agent_enabled: bool,
    pub agent_show_island: bool,
    pub agent_show_on_card: bool,
    pub agent_island_show_idle: bool,
    pub m3: Option<Arc<crate::state_m3::M3ViewData>>,
}

impl ViewState {
    pub fn effective_is_dark(&self) -> bool {
        match self.theme_pref.as_str() {
            "dark" => true,
            "light" => false,
            _ => self.system_is_dark,
        }
    }

    pub fn has_pulsing_agent(&self) -> bool {
        self.agents.iter().any(|a| a.phase.is_pulsing())
    }

    pub fn has_waiting_approval(&self) -> bool {
        self.agents
            .iter()
            .any(|a| a.phase == AgentPhase::WaitingApproval)
    }

    pub fn worst_quota_tone(&self) -> &'static str {
        let mut warning = false;
        for acc in &self.accounts {
            if acc.tone == "error" {
                return "error";
            }
            for w in &acc.windows {
                if w.tone == "error" || (100.0 - w.used_percent) <= 0.0 {
                    return "error";
                }
                if w.tone == "warning" || (100.0 - w.used_percent) < w.threshold_percent {
                    warning = true;
                }
            }
        }
        if self.accounts.is_empty() {
            "unconfigured"
        } else if warning {
            "warning"
        } else {
            "ok"
        }
    }

    pub fn active_plan(&self) -> Option<&PlanAccountView> {
        self.accounts
            .get(self.active_plan_index)
            .or_else(|| self.accounts.first())
    }
}

/// Thread-safe snapshot mailbox delivering immutable `Arc<ViewState>` updates without polling.
#[derive(Default)]
pub struct SharedStateHandle {
    pending: Mutex<Option<Arc<ViewState>>>,
}

impl SharedStateHandle {
    pub fn new() -> Self {
        Self::default()
    }

    #[allow(dead_code)]
    pub fn publish(&self, next: Arc<ViewState>) {
        if let Ok(mut guard) = self.pending.lock() {
            *guard = Some(next);
        }
    }

    pub fn take_latest(&self) -> Option<Arc<ViewState>> {
        self.pending.lock().ok().and_then(|mut g| g.take())
    }
}

/// Config persistence for `widget.json`, `appearance.json`, and `window_geometry.json`
/// preserving all unknown JSON keys via `tpm_core::schema::config`.
pub struct AppPersistence {
    data_dir: PathBuf,
    pub widget: WidgetFile,
    pub appearance: AppearancePreferences,
    pub geometry: WindowGeometry,
    pub retention_days: u32,
    /// Raw JSON map preserving ALL arbitrary unknown keys (objects, bools, strings, numbers).
    geometry_raw: serde_json::Map<String, serde_json::Value>,
    dirty_since: Option<Instant>,
}

const SAVE_DEBOUNCE: Duration = Duration::from_millis(250);

impl AppPersistence {
    pub fn load(data_dir: &Path) -> Self {
        let widget = read_json_value(&data_dir.join("widget.json"))
            .ok()
            .flatten()
            .map(|v| WidgetFile::from_json_tolerant(&v))
            .unwrap_or_default();
        let appearance = read_json_value(&data_dir.join("appearance.json"))
            .ok()
            .flatten()
            .map(|v| AppearancePreferences::from_json_tolerant(&v))
            .unwrap_or_default();
        let retention_days = crate::collector_retention::load_retention_days(data_dir);
        let geometry_val = read_json_value(&data_dir.join("window_geometry.json"))
            .ok()
            .flatten();
        let geometry = geometry_val
            .as_ref()
            .map(parse_window_geometry)
            .unwrap_or_default();
        let geometry_raw = geometry_val
            .and_then(|v| v.as_object().cloned())
            .unwrap_or_default();
        Self {
            data_dir: data_dir.to_path_buf(),
            widget,
            appearance,
            geometry,
            retention_days,
            geometry_raw,
            dirty_since: None,
        }
    }

    pub fn sync_prefs_from_settings(&mut self, default_show_card: bool, retention_days: u32) {
        self.widget.widget.visible = default_show_card;
        self.retention_days = retention_days.clamp(7, 365);
    }

    pub fn mark_dirty(&mut self, now: Instant) {
        self.dirty_since = Some(now);
    }

    pub const fn is_dirty(&self) -> bool {
        self.dirty_since.is_some()
    }

    pub fn flush_if_due(&mut self, now: Instant) -> CoreResult<bool> {
        let Some(since) = self.dirty_since else {
            return Ok(false);
        };
        if now.saturating_duration_since(since) >= SAVE_DEBOUNCE {
            self.save_all()?;
            self.dirty_since = None;
            return Ok(true);
        }
        Ok(false)
    }

    pub fn save_all(&mut self) -> CoreResult<()> {
        write_schema_json(&self.data_dir.join("widget.json"), &self.widget, true)?;
        write_schema_json(
            &self.data_dir.join("appearance.json"),
            &self.appearance,
            true,
        )?;
        let mut merged_geom = self.geometry_raw.clone();
        for (k, [w, h]) in &self.geometry {
            merged_geom.insert(k.clone(), serde_json::json!([w, h]));
        }
        write_schema_json(
            &self.data_dir.join("window_geometry.json"),
            &serde_json::Value::Object(merged_geom),
            true,
        )?;
        self.dirty_since = None;
        Ok(())
    }
}

/// Offline fixture `ViewState` for `--m2-telemetry` (zero network/WinCred/`%LOCALAPPDATA%`).
#[cfg(any(test, feature = "bench-harness"))]
pub fn fixture_view_state(system_is_dark: bool, waiting_only: bool) -> Arc<ViewState> {
    let agents = if waiting_only {
        vec![AgentRowView {
            title: "Claude Code".to_string(),
            brand_id: "claude_code".to_string(),
            phase: AgentPhase::Waiting,
            status_text: "等待子任务".to_string(),
            is_subagent: false,
            is_last_child: false,
            elapsed_label: "42s".to_string(),
            subagent_count: 0,
            subagent_kind: String::new(),
            elapsed_base_secs: Some(42),
            is_orca: false,
            is_bot: false,
            source: "session_log".to_string(),
        }]
    } else {
        vec![
            AgentRowView {
                title: "Claude Code".to_string(),
                brand_id: "claude_code".to_string(),
                phase: AgentPhase::Running,
                status_text: "编辑 rust/crates/tpm-win".to_string(),
                is_subagent: false,
                is_last_child: false,
                elapsed_label: "1m18s".to_string(),
                subagent_count: 2,
                subagent_kind: String::new(),
                elapsed_base_secs: Some(78),
                is_orca: false,
                is_bot: false,
                source: "hook".to_string(),
            },
            AgentRowView {
                title: "Codex Reviewer".to_string(),
                brand_id: "codex".to_string(),
                phase: AgentPhase::Waiting,
                status_text: "等待输入".to_string(),
                is_subagent: true,
                is_last_child: false,
                elapsed_label: "24s".to_string(),
                subagent_count: 0,
                subagent_kind: "Explore".to_string(),
                elapsed_base_secs: Some(24),
                is_orca: false,
                is_bot: false,
                source: "orca_session".to_string(),
            },
            AgentRowView {
                title: "OpenClaw".to_string(),
                brand_id: "openclaw".to_string(),
                phase: AgentPhase::WaitingApproval,
                status_text: "等待审批".to_string(),
                is_subagent: true,
                is_last_child: true,
                elapsed_label: "9s".to_string(),
                subagent_count: 0,
                subagent_kind: "Plan".to_string(),
                elapsed_base_secs: Some(9),
                is_orca: false,
                is_bot: false,
                source: "hook".to_string(),
            },
            AgentRowView {
                title: "Antigravity".to_string(),
                brand_id: "antigravity".to_string(),
                phase: AgentPhase::Completed,
                status_text: "已完成".to_string(),
                is_subagent: false,
                is_last_child: false,
                elapsed_label: "3m".to_string(),
                subagent_count: 0,
                subagent_kind: String::new(),
                elapsed_base_secs: Some(180),
                is_orca: false,
                is_bot: false,
                source: "session_log".to_string(),
            },
        ]
    };

    Arc::new(ViewState {
        accounts: vec![
            PlanAccountView {
                id: "fixture-claude".to_string(),
                name: "Claude Pro".to_string(),
                brand_id: "claude".to_string(),
                tone: "ok".to_string(),
                windows: vec![
                    WindowQuotaView {
                        label: "5h".to_string(),
                        used_percent: 28.0,
                        tone: "ok".to_string(),
                        risk: String::new(),
                        threshold_percent: 10.0,
                        reset_label: "2h14m".to_string(),
                    },
                    WindowQuotaView {
                        label: "7d".to_string(),
                        used_percent: 61.0,
                        tone: "ok".to_string(),
                        risk: String::new(),
                        threshold_percent: 10.0,
                        reset_label: "3d05h".to_string(),
                    },
                ],
                last_error: None,
                is_stale: false,
            },
            PlanAccountView {
                id: "fixture-kimi".to_string(),
                name: "Kimi Coding".to_string(),
                brand_id: "kimi".to_string(),
                tone: "warning".to_string(),
                windows: vec![WindowQuotaView {
                    label: "5h".to_string(),
                    used_percent: 82.0,
                    tone: "warning".to_string(),
                    risk: String::new(),
                    threshold_percent: 10.0,
                    reset_label: "48m".to_string(),
                }],
                last_error: None,
                is_stale: false,
            },
        ],
        active_plan_index: 0,
        metered: MeteredSummaryView {
            enabled: true,
            today_cost: Decimal::from_i128_with_scale(485, 2),
            month_cost: Decimal::from_i128_with_scale(4210, 2),
            currency_symbol: "¥".to_string(),
            currency_code: "CNY".to_string(),
            usd_to_cny_rate: None,
            is_estimated: false,
            today_tokens: 1_284_600,
            today_dims: crate::state_m3::TokenDims::default(),
            live_tok_s: 46.8,
            accounts: vec![
                MeteredAccountView {
                    name: "DeepSeek".to_string(),
                    brand_id: "deepseek".to_string(),
                    today_cost: Decimal::from_i128_with_scale(295, 2),
                    today_tokens: 820_400,
                    live_tok_s: 31.2,
                    balance: Some(Decimal::from_i128_with_scale(1850, 2)),
                    balance_alert: false,
                    points_balance: None,
                    is_estimated: false,
                },
                MeteredAccountView {
                    name: "Bailian".to_string(),
                    brand_id: "bailian".to_string(),
                    today_cost: Decimal::from_i128_with_scale(190, 2),
                    today_tokens: 464_200,
                    live_tok_s: 15.6,
                    balance: Some(Decimal::from_i128_with_scale(650, 2)),
                    balance_alert: true,
                    points_balance: Some(Decimal::from(1200)),
                    is_estimated: true,
                },
            ],
        },
        agents,
        agent_overflow: if waiting_only { 0 } else { 2 },
        updated_label: "刚刚".to_string(),
        is_refreshing: false,
        theme_pref: if system_is_dark { "dark" } else { "light" }.to_string(),
        system_is_dark,
        card_style: CardStyle::Bar,
        card_plan_mode: CardPlanMode::Single,
        card_metered_mode: CardMeteredMode::Stacked,
        card_tab_mode: CardTabMode::Plans,
        top_most: true,
        agent_enabled: true,
        agent_show_island: true,
        agent_show_on_card: true,
        agent_island_show_idle: false,
        m3: None,
    })
}

/// Offline M3-A fixture `ViewState` for `--m3-telemetry` (zero network/WinCred/`%LOCALAPPDATA%`).
#[cfg(any(test, feature = "bench-harness"))]
pub fn fixture_m3_view_state(system_is_dark: bool) -> Arc<ViewState> {
    let mut base = (*fixture_view_state(system_is_dark, false)).clone();
    base.m3 = Some(crate::state_m3_fixture::fixture_m3_view_data());
    Arc::new(base)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn persistence_roundtrips_and_preserves_unknown_keys() -> CoreResult<()> {
        let dir =
            std::env::temp_dir().join(format!("tpm-m2b-persist-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&dir)?;
        std::fs::write(
            dir.join("widget.json"),
            serde_json::to_string_pretty(&json!({
                "schema_version": 1,
                "future_top_key": "keep-me",
                "widget": {
                    "x": 120,
                    "y": 240,
                    "visible": true,
                    "topmost": false,
                    "desktop_mode": true,
                    "width": 412,
                    "height": 180,
                    "onboarding_dismissed": true,
                    "future_nested_key": 42
                }
            }))?,
        )?;
        let mut p = AppPersistence::load(&dir);
        assert_eq!(p.widget.widget.x, Some(120));
        assert_eq!(p.widget.widget.width, 412);
        assert!(!p.widget.widget.topmost);
        p.widget.widget.x = Some(300);
        p.save_all()?;
        let raw = read_json_value(&dir.join("widget.json"))?.unwrap_or_default();
        assert_eq!(raw["future_top_key"], "keep-me");
        assert_eq!(raw["widget"]["future_nested_key"], 42);
        assert_eq!(raw["widget"]["x"], 300);
        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }

    #[test]
    fn window_geometry_preserves_arbitrary_unknown_keys() -> CoreResult<()> {
        let dir =
            std::env::temp_dir().join(format!("tpm-m3a-geom-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&dir)?;
        std::fs::write(
            dir.join("window_geometry.json"),
            serde_json::to_string_pretty(&json!({
                "main": [600.0, 500.0],
                "future_bool": true,
                "future_str": "keep",
                "future_num": 1.25,
                "future_obj": { "split": 0.42 }
            }))?,
        )?;
        let mut p = AppPersistence::load(&dir);
        p.geometry.insert("main".to_string(), [740.0, 580.0]);
        p.save_all()?;
        let raw = read_json_value(&dir.join("window_geometry.json"))?.unwrap_or_default();
        assert_eq!(raw["main"], json!([740.0, 580.0]));
        assert_eq!(raw["future_bool"], true);
        assert_eq!(raw["future_str"], "keep");
        assert_eq!(raw["future_num"], 1.25);
        assert_eq!(raw["future_obj"]["split"], 0.42);
        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }

    #[test]
    fn waiting_only_fixture_has_no_pulsing_phase() {
        let state = fixture_view_state(true, true);
        assert!(!state.has_pulsing_agent());
        assert_eq!(state.agents[0].phase, AgentPhase::Waiting);
        let active = fixture_view_state(false, false);
        assert!(active.has_pulsing_agent());
        assert!(active.has_waiting_approval());
    }
}
