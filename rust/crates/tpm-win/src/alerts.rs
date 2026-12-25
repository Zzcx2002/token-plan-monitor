#![forbid(unsafe_code)]

//! 8-category alert & cooldown evaluator matching `win32_ui_parity_spec.md` §3.1:
//! 1. `low_quota` (armed edge trigger)
//! 2. `reset` (cycle reset boundary / `reset_at` change + >=5% drop / >=20% drop)
//! 3. `agent_waiting_approval` (transition + cooldown 5–600s default 30s)
//! 4. `agent_completed` (transition + cooldown)
//! 5. `low_balance` (armed edge trigger)
//! 6. `daily_budget_80` / `daily_budget_100` (once per billing-tz day; 100% suppresses 80%)
//! 7. `monthly_budget_80` / `monthly_budget_100` (once per billing-tz month; 100% suppresses 80%)
//! 8. `spend_spike` (10m rolling >= threshold, 30m cooldown)

use std::collections::{BTreeMap, BTreeSet, HashSet};

use chrono::{DateTime, Duration, Utc};
use rust_decimal::Decimal;

use crate::state::{AgentPhase, ViewState};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AlertNotification {
    pub dedup_key: String,
    pub title: String,
    pub body: String,
    pub warning: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct MeteredBudgetInput {
    pub account_id: String,
    pub label: String,
    pub currency_symbol: String,
    pub balance: Option<Decimal>,
    pub balance_threshold: Option<Decimal>,
    pub billing_day: String,
    pub billing_month: String,
    pub daily_spend: Decimal,
    pub daily_budget: Option<Decimal>,
    pub monthly_spend: Decimal,
    pub monthly_budget: Option<Decimal>,
    pub spend_10m: Decimal,
    pub spike_10m_threshold: Option<Decimal>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AlertPolicy {
    pub quota_enabled: bool,
    pub notify_on_reset: bool,
    pub agent_enabled: bool,
    pub notify_on_complete: bool,
    pub notify_on_approval: bool,
    pub notify_subagent_complete: bool,
    pub agent_cooldown_secs: u64,
}

impl AlertPolicy {
    #[cfg(test)]
    pub fn all_enabled(agent_cooldown_secs: u64) -> Self {
        Self {
            quota_enabled: true,
            notify_on_reset: true,
            agent_enabled: true,
            notify_on_complete: true,
            notify_on_approval: true,
            notify_subagent_complete: true,
            agent_cooldown_secs,
        }
    }
}

/// Stateful 8-category alert evaluator owning armed flags, daily/monthly markers, and cooldowns.
pub struct AlertEvaluator {
    quota_armed: BTreeMap<(String, String), bool>,
    prev_window_used: BTreeMap<(String, String), (f64, String)>,
    balance_armed: BTreeMap<String, bool>,
    daily_fired: BTreeSet<(String, String, u8)>,
    monthly_fired: BTreeSet<(String, String, u8)>,
    spike_cooldown: BTreeMap<String, DateTime<Utc>>,
    agent_cooldown: BTreeMap<(String, String), DateTime<Utc>>,
    prev_agent_phases: BTreeMap<String, AgentPhase>,
}

impl Default for AlertEvaluator {
    fn default() -> Self {
        Self::new()
    }
}

impl AlertEvaluator {
    pub fn new() -> Self {
        Self {
            quota_armed: BTreeMap::new(),
            prev_window_used: BTreeMap::new(),
            balance_armed: BTreeMap::new(),
            daily_fired: BTreeSet::new(),
            monthly_fired: BTreeSet::new(),
            spike_cooldown: BTreeMap::new(),
            agent_cooldown: BTreeMap::new(),
            prev_agent_phases: BTreeMap::new(),
        }
    }

    /// Evaluate quota (`low_quota`, `reset`) and agent (`agent_waiting_approval`, `agent_completed`) alerts.
    #[cfg(test)]
    pub fn evaluate_view_state(
        &mut self,
        state: &ViewState,
        policy: AlertPolicy,
        now: DateTime<Utc>,
    ) -> Vec<AlertNotification> {
        let none_disabled = HashSet::new();
        self.evaluate_view_state_with_disabled(state, policy, &none_disabled, now)
    }

    /// Evaluate quota and agent alerts, suppressing quota notifications for accounts in `disabled_quota_accounts`.
    #[inline(never)]
    pub fn evaluate_view_state_with_disabled(
        &mut self,
        state: &ViewState,
        policy: AlertPolicy,
        disabled_quota_accounts: &HashSet<String>,
        now: DateTime<Utc>,
    ) -> Vec<AlertNotification> {
        let mut out = Vec::new();
        let cooldown = Duration::seconds(policy.agent_cooldown_secs.clamp(5, 600) as i64);

        for acc in &state.accounts {
            let acc_quota_enabled =
                policy.quota_enabled && !disabled_quota_accounts.contains(&acc.id);
            for w in &acc.windows {
                let key = (acc.id.clone(), w.label.clone());
                let remaining = (100.0 - w.used_percent).clamp(0.0, 100.0);
                let armed = self.quota_armed.entry(key.clone()).or_insert(true);

                // Category 1: low_quota edge trigger.
                if *armed && remaining < w.threshold_percent {
                    *armed = false;
                    if acc_quota_enabled {
                        let mut dk = String::with_capacity(acc.id.len() + 1 + w.label.len());
                        dk.push_str(&acc.id);
                        dk.push(':');
                        dk.push_str(&w.label);
                        push_alert(
                            &mut out,
                            "low_quota",
                            &dk,
                            &acc.name,
                            " 配额偏低",
                            &format!(
                                "{} 窗口剩余 {:.0}%（阈值 {:.0}%）",
                                w.label, remaining, w.threshold_percent
                            ),
                            true,
                        );
                    }
                } else if !*armed && remaining >= w.threshold_percent {
                    *armed = true;
                }

                // Category 2: reset detection.
                if let Some((prev_used, prev_reset)) = self.prev_window_used.get(&key) {
                    let drop = *prev_used - w.used_percent;
                    let reset_changed = !prev_reset.is_empty()
                        && !w.reset_label.is_empty()
                        && *prev_reset != w.reset_label;
                    if (reset_changed && drop >= 5.0) || (prev_reset.is_empty() && drop >= 20.0) {
                        *self.quota_armed.entry(key.clone()).or_insert(true) = true;
                        if acc_quota_enabled && policy.notify_on_reset {
                            let mut dk = String::with_capacity(acc.id.len() + 1 + w.label.len());
                            dk.push_str(&acc.id);
                            dk.push(':');
                            dk.push_str(&w.label);
                            push_alert(
                                &mut out,
                                "reset",
                                &dk,
                                &acc.name,
                                " 配额已重置",
                                &format!("{} 窗口已恢复至 {:.0}%", w.label, remaining),
                                false,
                            );
                        }
                    }
                }
                self.prev_window_used
                    .insert(key, (w.used_percent, w.reset_label.clone()));
            }
        }

        // Categories 3 & 4: agent_waiting_approval / agent_completed with cooldown.
        for row in &state.agents {
            let prev = self.prev_agent_phases.insert(row.title.clone(), row.phase);
            if prev == Some(row.phase) {
                continue;
            }
            if !policy.agent_enabled {
                continue;
            }
            let cat = match row.phase {
                AgentPhase::WaitingApproval if policy.notify_on_approval => {
                    Some(("agent_waiting_approval", "等待审批", true))
                }
                AgentPhase::Completed
                    if policy.notify_on_complete
                        && (!row.is_subagent || policy.notify_subagent_complete) =>
                {
                    Some(("agent_completed", "任务已完成", false))
                }
                _ => None,
            };
            if let Some((cat_id, label, warning)) = cat {
                let ckey = (row.title.clone(), cat_id.to_string());
                let cooled = self
                    .agent_cooldown
                    .get(&ckey)
                    .is_none_or(|ts| now - *ts >= cooldown);
                if cooled {
                    self.agent_cooldown.insert(ckey, now);
                    let mut sfx = String::with_capacity(1 + label.len());
                    sfx.push(' ');
                    sfx.push_str(label);
                    let body = if row.status_text.is_empty() {
                        label
                    } else {
                        row.status_text.as_str()
                    };
                    push_alert(
                        &mut out, cat_id, &row.title, &row.title, &sfx, body, warning,
                    );
                }
            }
        }
        out
    }

    /// Evaluate metered alerts (categories 5–8): `low_balance`, `daily_budget_*`, `monthly_budget_*`, `spend_spike`.
    #[inline(never)]
    pub fn evaluate_metered(
        &mut self,
        accounts: &[MeteredBudgetInput],
        now: DateTime<Utc>,
    ) -> Vec<AlertNotification> {
        let mut out = Vec::new();
        let spike_cd = Duration::minutes(30);

        for acc in accounts {
            // Category 5: low_balance armed edge trigger.
            if let (Some(bal), Some(thresh)) = (acc.balance, acc.balance_threshold) {
                let armed = self
                    .balance_armed
                    .entry(acc.account_id.clone())
                    .or_insert(true);
                if *armed && bal < thresh {
                    *armed = false;
                    push_metered_alert(
                        &mut out,
                        "low_balance",
                        &acc.account_id,
                        &acc.label,
                        " 余额偏低",
                        &format!(
                            "当前余额 {}{bal}，低于阈值 {}{thresh}",
                            acc.currency_symbol, acc.currency_symbol
                        ),
                    );
                } else if !*armed && bal >= thresh {
                    *armed = true;
                }
            }

            // Category 6: daily_budget_80 / daily_budget_100 (100% suppresses 80%).
            if let Some(budget) = acc.daily_budget.filter(|b| *b > Decimal::ZERO) {
                let pct = acc.daily_spend * Decimal::from(100) / budget;
                let k80 = (acc.account_id.clone(), acc.billing_day.clone(), 80u8);
                let k100 = (acc.account_id.clone(), acc.billing_day.clone(), 100u8);
                if pct >= Decimal::from(100) && !self.daily_fired.contains(&k100) {
                    self.daily_fired.insert(k100);
                    self.daily_fired.insert(k80);
                    push_budget_alert(
                        &mut out,
                        "daily_budget_100",
                        " 日预算已用尽",
                        "今日",
                        acc,
                        acc.daily_spend,
                        budget,
                    );
                } else if pct >= Decimal::from(80) && !self.daily_fired.contains(&k80) {
                    self.daily_fired.insert(k80);
                    push_budget_alert(
                        &mut out,
                        "daily_budget_80",
                        " 日预算达到 80%",
                        "今日",
                        acc,
                        acc.daily_spend,
                        budget,
                    );
                }
            }

            // Category 7: monthly_budget_80 / monthly_budget_100 (100% suppresses 80%).
            if let Some(budget) = acc.monthly_budget.filter(|b| *b > Decimal::ZERO) {
                let pct = acc.monthly_spend * Decimal::from(100) / budget;
                let k80 = (acc.account_id.clone(), acc.billing_month.clone(), 80u8);
                let k100 = (acc.account_id.clone(), acc.billing_month.clone(), 100u8);
                if pct >= Decimal::from(100) && !self.monthly_fired.contains(&k100) {
                    self.monthly_fired.insert(k100);
                    self.monthly_fired.insert(k80);
                    push_budget_alert(
                        &mut out,
                        "monthly_budget_100",
                        " 月预算已用尽",
                        "本月",
                        acc,
                        acc.monthly_spend,
                        budget,
                    );
                } else if pct >= Decimal::from(80) && !self.monthly_fired.contains(&k80) {
                    self.monthly_fired.insert(k80);
                    push_budget_alert(
                        &mut out,
                        "monthly_budget_80",
                        " 月预算达到 80%",
                        "本月",
                        acc,
                        acc.monthly_spend,
                        budget,
                    );
                }
            }

            // Category 8: spend_spike (30-minute cooldown).
            if let Some(thresh) = acc.spike_10m_threshold.filter(|t| *t > Decimal::ZERO) {
                if acc.spend_10m >= thresh {
                    let cooled = self
                        .spike_cooldown
                        .get(&acc.account_id)
                        .is_none_or(|ts| now - *ts >= spike_cd);
                    if cooled {
                        self.spike_cooldown.insert(acc.account_id.clone(), now);
                        push_metered_alert(
                            &mut out,
                            "spend_spike",
                            &acc.account_id,
                            &acc.label,
                            " 消费短时飙升",
                            &format!(
                                "近 10 分钟消费 {}{}（阈值 {}{thresh}）",
                                acc.currency_symbol, acc.spend_10m, acc.currency_symbol
                            ),
                        );
                    }
                }
            }
        }
        out
    }
}

#[inline(never)]
fn push_alert(
    out: &mut Vec<AlertNotification>,
    kind: &str,
    id: &str,
    label: &str,
    title_sfx: &str,
    body: &str,
    warning: bool,
) {
    let mut dedup_key = String::with_capacity(kind.len() + 1 + id.len());
    dedup_key.push_str(kind);
    dedup_key.push(':');
    dedup_key.push_str(id);
    let mut title = String::with_capacity(label.len() + title_sfx.len());
    title.push_str(label);
    title.push_str(title_sfx);
    out.push(AlertNotification {
        dedup_key,
        title,
        body: body.to_string(),
        warning,
    });
}

#[inline(never)]
fn push_metered_alert(
    out: &mut Vec<AlertNotification>,
    kind: &str,
    id: &str,
    label: &str,
    title_sfx: &str,
    body: &str,
) {
    push_alert(out, kind, id, label, title_sfx, body, true);
}

#[inline(never)]
fn push_budget_alert(
    out: &mut Vec<AlertNotification>,
    kind: &str,
    title_sfx: &str,
    period: &str,
    acc: &MeteredBudgetInput,
    spend: Decimal,
    budget: Decimal,
) {
    push_metered_alert(
        out,
        kind,
        &acc.account_id,
        &acc.label,
        title_sfx,
        &format!(
            "{period}已消费 {}{spend} / 预算 {}{budget}",
            acc.currency_symbol, acc.currency_symbol
        ),
    );
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::{fixture_view_state, AgentRowView, PlanAccountView, WindowQuotaView};

    #[test]
    fn quota_low_edge_trigger_rearms_and_detects_reset() {
        let mut ev = AlertEvaluator::new();
        let now = Utc::now();
        let mut s = (*fixture_view_state(true, true)).clone();
        s.accounts = vec![PlanAccountView {
            id: "a1".to_string(),
            name: "Claude".to_string(),
            brand_id: "claude".to_string(),
            tone: "warning".to_string(),
            windows: vec![WindowQuotaView {
                label: "5h".to_string(),
                used_percent: 93.0,
                tone: "warning".to_string(),
                risk: String::new(),
                threshold_percent: 10.0,
                reset_label: "1h".to_string(),
            }],
            last_error: None,
            is_stale: false,
        }];
        let first = ev.evaluate_view_state(&s, AlertPolicy::all_enabled(30), now);
        assert_eq!(first.len(), 1);
        assert!(first[0].dedup_key.starts_with("low_quota:"));

        // Same reading stays disarmed.
        assert!(ev
            .evaluate_view_state(&s, AlertPolicy::all_enabled(30), now)
            .is_empty());

        // Reset triggers reset alert and re-arms.
        s.accounts[0].windows[0].used_percent = 5.0;
        s.accounts[0].windows[0].reset_label = "5h".to_string();
        let reset_ev = ev.evaluate_view_state(&s, AlertPolicy::all_enabled(30), now);
        assert_eq!(reset_ev.len(), 1);
        assert!(reset_ev[0].dedup_key.starts_with("reset:"));
    }

    #[test]
    fn alert_policy_suppresses_disabled_categories() {
        let mut ev = AlertEvaluator::new();
        let now = Utc::now();
        let mut s = (*fixture_view_state(true, true)).clone();
        s.accounts = vec![PlanAccountView {
            id: "a1".to_string(),
            name: "Volc".to_string(),
            brand_id: "volcengine".to_string(),
            tone: "warning".to_string(),
            windows: vec![WindowQuotaView {
                label: "5h".to_string(),
                used_percent: 95.0,
                tone: "warning".to_string(),
                risk: String::new(),
                threshold_percent: 10.0,
                reset_label: "1h".to_string(),
            }],
            last_error: None,
            is_stale: false,
        }];
        s.agents = vec![AgentRowView {
            title: "Claude Code".to_string(),
            brand_id: "claude_code".to_string(),
            phase: AgentPhase::WaitingApproval,
            status_text: "等待审批".to_string(),
            is_subagent: false,
            is_last_child: false,
            elapsed_label: "1s".to_string(),
            subagent_count: 0,
            subagent_kind: String::new(),
            elapsed_base_secs: Some(1),
            is_orca: false,
            is_bot: false,
            source: "hook".to_string(),
        }];
        let mut policy = AlertPolicy::all_enabled(30);
        policy.notify_on_reset = false;
        policy.notify_on_approval = false;
        policy.notify_on_complete = false;
        let first = ev.evaluate_view_state(&s, policy, now);
        assert_eq!(first.len(), 1);
        assert!(first[0].dedup_key.starts_with("low_quota:"));

        // Reset with notify_on_reset=false must be suppressed.
        s.accounts[0].windows[0].used_percent = 5.0;
        s.accounts[0].windows[0].reset_label = "5h".to_string();
        s.agents[0].phase = AgentPhase::Completed;
        assert!(ev.evaluate_view_state(&s, policy, now).is_empty());

        // Disabling quota_enabled suppresses low_quota too.
        policy.quota_enabled = false;
        s.accounts[0].windows[0].used_percent = 95.0;
        assert!(ev.evaluate_view_state(&s, policy, now).is_empty());
    }

    #[test]
    fn agent_cooldown_and_budget_suppression_work() {
        let mut ev = AlertEvaluator::new();
        let t0 = Utc::now();
        let mut s = (*fixture_view_state(true, true)).clone();
        s.agents = vec![AgentRowView {
            title: "Claude Code".to_string(),
            brand_id: "claude_code".to_string(),
            phase: AgentPhase::WaitingApproval,
            status_text: "等待审批".to_string(),
            is_subagent: false,
            is_last_child: false,
            elapsed_label: "1s".to_string(),
            subagent_count: 0,
            subagent_kind: String::new(),
            elapsed_base_secs: Some(1),
            is_orca: false,
            is_bot: false,
            source: "hook".to_string(),
        }];
        assert_eq!(
            ev.evaluate_view_state(&s, AlertPolicy::all_enabled(30), t0)
                .len(),
            1
        );
        s.agents[0].phase = AgentPhase::Running;
        assert!(ev
            .evaluate_view_state(&s, AlertPolicy::all_enabled(30), t0)
            .is_empty());
        s.agents[0].phase = AgentPhase::WaitingApproval;
        // Still within 30s cooldown.
        assert!(ev
            .evaluate_view_state(&s, AlertPolicy::all_enabled(30), t0 + Duration::seconds(10))
            .is_empty());
        // Transition again after cooldown expires: fires.
        s.agents[0].phase = AgentPhase::Running;
        assert!(ev
            .evaluate_view_state(&s, AlertPolicy::all_enabled(30), t0 + Duration::seconds(20))
            .is_empty());
        s.agents[0].phase = AgentPhase::WaitingApproval;
        assert_eq!(
            ev.evaluate_view_state(&s, AlertPolicy::all_enabled(30), t0 + Duration::seconds(31))
                .len(),
            1
        );

        // Daily budget straight to 100% suppresses 80%.
        let acc = MeteredBudgetInput {
            account_id: "m1".to_string(),
            label: "DeepSeek".to_string(),
            currency_symbol: "¥".to_string(),
            balance: Some(Decimal::from(5)),
            balance_threshold: Some(Decimal::from(10)),
            billing_day: "2026-12-23".to_string(),
            billing_month: "2026-12".to_string(),
            daily_spend: Decimal::from(100),
            daily_budget: Some(Decimal::from(100)),
            monthly_spend: Decimal::from(85),
            monthly_budget: Some(Decimal::from(100)),
            spend_10m: Decimal::from(20),
            spike_10m_threshold: Some(Decimal::from(15)),
        };
        let m_ev = ev.evaluate_metered(std::slice::from_ref(&acc), t0);
        assert_eq!(m_ev.len(), 4);
        assert!(m_ev.iter().any(|e| e.dedup_key == "low_balance:m1"));
        assert!(m_ev.iter().any(|e| e.dedup_key == "daily_budget_100:m1"));
        assert!(!m_ev.iter().any(|e| e.dedup_key == "daily_budget_80:m1"));
        assert!(m_ev.iter().any(|e| e.dedup_key == "monthly_budget_80:m1"));
        assert!(m_ev.iter().any(|e| e.dedup_key == "spend_spike:m1"));
        // Repeat immediately produces 0 alerts.
        assert!(ev
            .evaluate_metered(&[acc], t0 + Duration::minutes(1))
            .is_empty());
    }
}
