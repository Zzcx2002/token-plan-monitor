#![forbid(unsafe_code)]

use super::*;
fn test_view_state() -> crate::runtime::state::ViewState {
    crate::runtime::state::ViewState {
        accounts: Vec::new(),
        active_plan_index: 0,
        metered: crate::runtime::state::MeteredSummaryView {
            enabled: false,
            today_cost: rust_decimal::Decimal::ZERO,
            month_cost: rust_decimal::Decimal::ZERO,
            currency_symbol: "¥".to_string(),
            currency_code: "CNY".to_string(),
            usd_to_cny_rate: None,
            is_estimated: false,
            today_tokens: 0,
            today_dims: crate::runtime::state_m3::TokenDims::default(),
            live_tok_s: 0.0,
            accounts: Vec::new(),
        },
        agents: Vec::new(),
        agent_overflow: 0,
        updated_label: "00:00".to_string(),
        is_refreshing: false,
        theme_pref: "system".to_string(),
        system_is_dark: false,
        card_style: crate::runtime::state::CardStyle::Bar,
        card_plan_mode: crate::runtime::state::CardPlanMode::Single,
        card_metered_mode: crate::runtime::state::CardMeteredMode::Summary,
        card_tab_mode: crate::runtime::state::CardTabMode::Plans,
        top_most: false,
        agent_enabled: true,
        agent_show_island: true,
        agent_show_on_card: true,
        agent_island_show_idle: true,
        m3: None,
    }
}

use crate::runtime::state::{AgentRowView, PlanAccountView, WindowQuotaView};

#[test]
fn quota_low_edge_trigger_rearms_and_detects_reset() {
    let mut ev = AlertEvaluator::new();
    let now = Utc::now();
    let mut s = test_view_state();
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
            ..Default::default()
        }],
        ..Default::default()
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
    let mut s = test_view_state();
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
            ..Default::default()
        }],
        ..Default::default()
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
        workspace: None,
        remote_host: None,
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
    let mut s = test_view_state();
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
        workspace: None,
        remote_host: None,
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
