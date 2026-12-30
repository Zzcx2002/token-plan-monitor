#![forbid(unsafe_code)]

//! Validation methods for `SettingsState`
//! (extracted from `settings/mod.rs` to keep both files well under 520 LOC).

use std::collections::HashMap;
use std::time::Instant;

#[cfg(test)]
use super::apply_hookup;
use super::{
    guard_mimo_plan_key, security, AgentProbeEntry, SettingsState, EDIT_ACC_BASE_URL,
    EDIT_ACC_INTERVAL, EDIT_ACC_KEY, EDIT_ACC_SK, EDIT_ACC_THRESH, EDIT_ACC_TIER_OVERRIDE,
    EDIT_AGENT_COOLDOWN, EDIT_MET_BUDGET_DAY, EDIT_MET_BUDGET_MON, EDIT_MET_LABEL, EDIT_MET_PORT,
    EDIT_MET_SPIKE, EDIT_PREFS_REFRESH_MINUTES, EDIT_PREFS_RETENTION,
};

impl SettingsState {
    /// Validate account fields; returns `true` if valid, else triggers validation breakthrough.
    pub fn validate_account(&mut self) -> bool {
        let interval = self.acc_poll_interval.trim().parse::<u32>().unwrap_or(0);
        if interval < 15 {
            self.raise_validation_error(EDIT_ACC_INTERVAL, "轮询间隔必须 >= 15 秒");
            return false;
        }
        let thresh = self
            .acc_alert_threshold
            .trim()
            .parse::<u32>()
            .unwrap_or(999);
        if thresh > 100 {
            self.raise_validation_error(EDIT_ACC_THRESH, "告警阈值必须在 0–100% 之间");
            return false;
        }
        if let Err(msg) = security::validate_plan_base_url(&self.acc_provider, &self.acc_base_url) {
            self.raise_validation_error(EDIT_ACC_BASE_URL, msg);
            return false;
        }
        if let Err(msg) = security::normalize_plan_scope(&self.acc_provider, &self.acc_plan_scope) {
            self.status_feedback = Some((msg, true));
            return false;
        }
        if matches!(self.acc_provider.as_str(), "volcengine" | "bailian") {
            let ak_empty = self.acc_key.trim().is_empty();
            let sk_empty = self.acc_sk.trim().is_empty();
            if ak_empty && !sk_empty {
                self.raise_validation_error(
                    EDIT_ACC_KEY,
                    "填写 Secret Access Key 时必须同时填写 Access Key ID",
                );
                return false;
            }
            if !ak_empty && sk_empty {
                self.raise_validation_error(
                    EDIT_ACC_SK,
                    "填写 Access Key ID 时必须同时填写 Secret Access Key",
                );
                return false;
            }
        }
        if self.acc_provider == "xiaomi_mimo" && !self.acc_key.trim().is_empty() {
            if let Err(e) = guard_mimo_plan_key(&self.acc_key) {
                self.raise_validation_error(EDIT_ACC_KEY, e.to_string());
                return false;
            }
        }
        if !self.acc_tier_override.trim().is_empty()
            && tpm_core::providers::models::sanitize_plan_tier_override(&self.acc_tier_override)
                .is_none()
        {
            self.raise_validation_error(
                EDIT_ACC_TIER_OVERRIDE,
                "等级仅支持标准档位（如 Free / Pro / Max / Ultra），或留空自动识别",
            );
            return false;
        }
        true
    }

    /// Strict save validation (`D-51`): blocks saving a NEW non-keyless plan account
    /// with empty credentials while allowing existing accounts to omit credentials
    /// to preserve stored Vault secrets. Wired into `apply.rs`/`dispatch.rs` in R10B-2.
    pub fn validate_account_for_save(&mut self) -> bool {
        if !self.validate_account() {
            return false;
        }
        let is_new = self.plan_accounts.get(self.selected_plan_idx).is_none();
        let is_keyless = matches!(self.acc_provider.as_str(), "antigravity" | "codex");
        if is_new && !is_keyless {
            let creds_empty = if matches!(self.acc_provider.as_str(), "volcengine" | "bailian") {
                self.acc_key.trim().is_empty() && self.acc_sk.trim().is_empty()
            } else {
                self.acc_key.trim().is_empty()
            };
            if creds_empty {
                self.raise_validation_error(EDIT_ACC_KEY, "新建该服务商账号时请先填写监控凭据");
                return false;
            }
        }
        true
    }

    /// Validate metered account label requirement (`B-05`), proxy port & budgets.
    pub fn validate_metered(&mut self) -> bool {
        if self.met_edit_label.trim().is_empty()
            && (!self.met_edit_base_url.trim().is_empty() || !self.met_edit_key.trim().is_empty())
        {
            self.raise_validation_error(
                EDIT_MET_LABEL,
                "已填写 Base URL 或 API Key，请先填写按量账号备注名称",
            );
            return false;
        }
        let port = self.met_proxy_port.trim().parse::<u32>().unwrap_or(0);
        if !(1024..=65535).contains(&port) {
            self.raise_validation_error(EDIT_MET_PORT, "代理端口必须在 1024–65535 之间");
            return false;
        }
        let checks = [
            (EDIT_MET_BUDGET_DAY, self.met_daily_budget.clone(), "日预算"),
            (
                EDIT_MET_BUDGET_MON,
                self.met_monthly_budget.clone(),
                "月预算",
            ),
            (
                EDIT_MET_SPIKE,
                self.met_spike_10m.clone(),
                "10 分钟飙升阈值",
            ),
        ];
        for (field_id, raw, label) in checks {
            let trimmed = raw.trim();
            if !trimmed.is_empty() {
                match trimmed.parse::<rust_decimal::Decimal>() {
                    Ok(v) if v >= rust_decimal::Decimal::ZERO => {}
                    _ => {
                        self.raise_validation_error(field_id, format!("{label}必须为非负数字"));
                        return false;
                    }
                }
            }
        }
        super::page_metered_adv::validate_metered_adv(self)
    }

    /// Validate preferences retention days (`7..=365`) and metered refresh minutes (`5..=1440`).
    pub fn validate_prefs(&mut self) -> bool {
        let raw_mins = self.prefs_refresh_minutes.trim();
        if !raw_mins.is_empty() {
            let mins = raw_mins.parse::<u32>().unwrap_or(0);
            if !(5..=1440).contains(&mins) {
                self.raise_validation_error(
                    EDIT_PREFS_REFRESH_MINUTES,
                    "刷新间隔需在 5–1440 分钟之间",
                );
                return false;
            }
        }
        let days = self.prefs_retention_days.trim().parse::<u32>().unwrap_or(0);
        if !(7..=365).contains(&days) {
            self.raise_validation_error(EDIT_PREFS_RETENTION, "保留天数必须在 7–365 之间");
            return false;
        }
        true
    }

    /// Validate agent cooldown (`5–600s`).
    pub fn validate_agents(&mut self) -> bool {
        let cd = self.agent_cooldown_secs.trim().parse::<u32>().unwrap_or(0);
        if !(5..=600).contains(&cd) {
            self.raise_validation_error(EDIT_AGENT_COOLDOWN, "通知冷却时间必须在 5–600 秒之间");
            return false;
        }
        true
    }

    /// Validate MiMo `tp-` vs `sk-` guard and MiMo Vault reuse before writing hookup config.
    #[cfg(test)]
    pub fn validate_hookup_key(&mut self) -> bool {
        let mimo_account_id = apply_hookup::resolve_mimo_plan_account_id(self);
        apply_hookup::validate_hookup_key_with(self, || {
            let vault = tpm_core::vault::CredentialVault::new(
                tpm_core::vault::WinVaultKeyring::production(),
            );
            vault
                .load_plan_credentials("xiaomi_mimo", mimo_account_id.as_deref())
                .map(|opt| opt.map(|c| c.secret_access_key))
                .map_err(|e| e.to_string())
        })
    }

    /// Apply async agent probe result ONLY if generation matches (monotonic guard).
    pub fn apply_probe_results(&mut self, gen: u64, results: HashMap<String, AgentProbeEntry>) {
        if gen == self.probe_gen {
            if let Some(e) = results.get("claude_code") {
                self.claude_hook_installed = e.channel == "Hook" && e.detected;
            }
            if let Some(e) = results.get("antigravity") {
                self.antigravity_hook_installed = e.channel == "Hook" && e.detected;
            }
            self.agent_probe_cache = results;
            self.probe_in_flight = false;
            self.probe_last_at = Some(Instant::now());
        }
    }
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;

    use tpm_core::schema::config::PlanAccountConfig;

    use super::*;

    fn mk_account(provider: &str) -> PlanAccountConfig {
        PlanAccountConfig {
            account_id: format!("default_{provider}"),
            provider: provider.to_string(),
            region: "cn-beijing".to_string(),
            label: "Existing".to_string(),
            enabled: true,
            plan_scope: "all".to_string(),
            extra: BTreeMap::new(),
        }
    }

    #[test]
    fn validate_account_for_save_blocks_new_empty_and_allows_existing_or_keyless() {
        for provider in ["volcengine", "bailian", "xiaomi_mimo"] {
            let mut st = SettingsState {
                acc_provider: provider.to_string(),
                ..SettingsState::default()
            };
            assert!(
                !st.validate_account_for_save(),
                "expected reject for {provider}"
            );
            assert_eq!(st.pending_focus_field, Some(EDIT_ACC_KEY));
            let err = st.field_error(EDIT_ACC_KEY).unwrap_or_default();
            assert!(!err.is_empty() && !err.contains('_') && !err.contains('\u{2192}'));

            // Existing account edit with empty credentials keeps stored Vault secret.
            st.validation_error = None;
            st.plan_accounts.push(mk_account(provider));
            st.selected_plan_idx = 0;
            assert!(
                st.validate_account_for_save(),
                "expected allow edit for {provider}"
            );
        }

        for (provider, ak, sk) in [
            ("volcengine", "AKTEST", "SKTEST"),
            ("bailian", "LTAITEST", "SKTEST"),
            ("xiaomi_mimo", "tp-valid-123", ""),
        ] {
            let mut st = SettingsState {
                acc_provider: provider.to_string(),
                acc_key: ak.to_string(),
                acc_sk: sk.to_string(),
                ..SettingsState::default()
            };
            assert!(
                st.validate_account_for_save(),
                "expected allow new for {provider}"
            );
        }

        let mut bad_mimo = SettingsState {
            acc_provider: "xiaomi_mimo".to_string(),
            acc_key: "sk-metered-wrong".to_string(),
            ..SettingsState::default()
        };
        assert!(!bad_mimo.validate_account_for_save());

        for provider in ["antigravity", "codex"] {
            let mut st = SettingsState {
                acc_provider: provider.to_string(),
                ..SettingsState::default()
            };
            assert!(
                st.validate_account_for_save(),
                "expected keyless allow for {provider}"
            );
        }
    }
}
