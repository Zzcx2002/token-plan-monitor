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

use std::collections::HashSet;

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
#[derive(Default)]
pub struct AlertEvaluator {
    quota_armed: Vec<(String, bool)>,
    prev_window_used: Vec<(String, (f64, String))>,
    balance_armed: Vec<(String, bool)>,
    daily_fired: Vec<String>,
    monthly_fired: Vec<String>,
    spike_cooldown: Vec<(String, DateTime<Utc>)>,
    agent_cooldown: Vec<(String, DateTime<Utc>)>,
    prev_agent_phases: Vec<(String, AgentPhase)>,
}

impl AlertEvaluator {
    pub fn new() -> Self {
        Self::default()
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
            if acc.is_stale {
                continue;
            }
            let acc_quota_enabled =
                policy.quota_enabled && !disabled_quota_accounts.contains(&acc.id);
            for w in &acc.windows {
                if w.risk == crate::collector_plan_view::RESET_PENDING_LABEL {
                    continue;
                }
                let key = key2(&acc.id, &w.label);
                let remaining = (100.0 - w.used_percent).clamp(0.0, 100.0);
                let armed = armed_entry(&mut self.quota_armed, &key);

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
                if let Some((prev_used, prev_reset)) = get_pair(&self.prev_window_used, &key) {
                    let drop = *prev_used - w.used_percent;
                    let reset_changed = !prev_reset.is_empty()
                        && !w.reset_label.is_empty()
                        && *prev_reset != w.reset_label;
                    if (reset_changed && drop >= 5.0) || (prev_reset.is_empty() && drop >= 20.0) {
                        *armed_entry(&mut self.quota_armed, &key) = true;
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
                set_pair(
                    &mut self.prev_window_used,
                    key,
                    (w.used_percent, w.reset_label.clone()),
                );
            }
        }

        // Categories 3 & 4: agent_waiting_approval / agent_completed with cooldown.
        for row in &state.agents {
            let prev = set_pair(&mut self.prev_agent_phases, row.title.clone(), row.phase);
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
                let ckey = key2(&row.title, cat_id);
                let cooled =
                    get_pair(&self.agent_cooldown, &ckey).is_none_or(|ts| now - *ts >= cooldown);
                if cooled {
                    set_pair(&mut self.agent_cooldown, ckey, now);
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
                let armed = armed_entry(&mut self.balance_armed, &acc.account_id);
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
                let k80 = key3(&acc.account_id, &acc.billing_day, 80);
                let k100 = key3(&acc.account_id, &acc.billing_day, 100);
                if pct >= Decimal::from(100) {
                    if mark_fired(&mut self.daily_fired, k100) {
                        let _ = mark_fired(&mut self.daily_fired, k80);
                        push_budget_alert(
                            &mut out,
                            "daily_budget_100",
                            " 日预算已用尽",
                            "今日",
                            acc,
                            acc.daily_spend,
                            budget,
                        );
                    }
                } else if pct >= Decimal::from(80) && mark_fired(&mut self.daily_fired, k80) {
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
                let k80 = key3(&acc.account_id, &acc.billing_month, 80);
                let k100 = key3(&acc.account_id, &acc.billing_month, 100);
                if pct >= Decimal::from(100) {
                    if mark_fired(&mut self.monthly_fired, k100) {
                        let _ = mark_fired(&mut self.monthly_fired, k80);
                        push_budget_alert(
                            &mut out,
                            "monthly_budget_100",
                            " 月预算已用尽",
                            "本月",
                            acc,
                            acc.monthly_spend,
                            budget,
                        );
                    }
                } else if pct >= Decimal::from(80) && mark_fired(&mut self.monthly_fired, k80) {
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
                    let cooled = get_pair(&self.spike_cooldown, &acc.account_id)
                        .is_none_or(|ts| now - *ts >= spike_cd);
                    if cooled {
                        set_pair(&mut self.spike_cooldown, acc.account_id.clone(), now);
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

fn key2(a: &str, b: &str) -> String {
    let mut s = String::with_capacity(a.len() + 1 + b.len());
    s.push_str(a);
    s.push('\0');
    s.push_str(b);
    s
}

fn key3(a: &str, b: &str, tier: u8) -> String {
    let mut s = key2(a, b);
    s.push('\0');
    s.push(char::from(tier));
    s
}

fn armed_entry<'a>(list: &'a mut Vec<(String, bool)>, key: &str) -> &'a mut bool {
    if let Some(pos) = list.iter().position(|(k, _)| k == key) {
        return &mut list[pos].1;
    }
    list.push((key.to_string(), true));
    let idx = list.len() - 1;
    &mut list[idx].1
}

fn get_pair<'a, V>(list: &'a [(String, V)], key: &str) -> Option<&'a V> {
    list.iter().find(|(k, _)| k == key).map(|(_, v)| v)
}

fn set_pair<V>(list: &mut Vec<(String, V)>, key: String, val: V) -> Option<V> {
    if let Some(pos) = list.iter().position(|(k, _)| k == &key) {
        return Some(std::mem::replace(&mut list[pos].1, val));
    }
    list.push((key, val));
    None
}

fn mark_fired(list: &mut Vec<String>, key: String) -> bool {
    if list.iter().any(|k| k == &key) {
        false
    } else {
        list.push(key);
        true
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
#[path = "alerts_tests.rs"]
mod tests;
