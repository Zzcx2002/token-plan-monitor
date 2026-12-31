#![forbid(unsafe_code)]

//! Isolated offline M3-A fixture data for `--m3-telemetry`.
//! Zero network, zero WinCred, zero `%LOCALAPPDATA%`.

use std::sync::Arc;

use rust_decimal::Decimal;

use crate::state::{AgentPhase, AgentRowView};
use crate::state_m3::{
    AgentGroupView, HistoryCycle, HistorySample, HistoryViewData, M3ViewData, MeteredHistoryPoint,
    MeteredModelRowView, SparklineBucket, TokenDims, TokenModelRow, TokenStatsViewData,
};

/// Build an isolated offline M3-A fixture exercising every visual state & overflow branch.
pub fn fixture_m3_view_data() -> Arc<M3ViewData> {
    let mut agent_groups = Vec::with_capacity(27);
    let brands = ["claude_code", "codex", "antigravity", "deepseek", "hermes"];
    for i in 0..27usize {
        let phase = match i % 5 {
            0 => AgentPhase::Running,
            1 => AgentPhase::Waiting,
            2 => AgentPhase::WaitingApproval,
            3 => AgentPhase::Completed,
            _ => AgentPhase::Idle,
        };
        let raw_status = match i {
            1 => "等待子任务",
            6 => "等待输入",
            11 => "触发限流，等待重试",
            _ => "",
        };
        let mut subagents = Vec::new();
        if i == 0 {
            for s in 0..14usize {
                let sub_phase = if s < 3 {
                    AgentPhase::Running
                } else if s == 3 {
                    AgentPhase::Waiting
                } else {
                    AgentPhase::Completed
                };
                subagents.push(AgentRowView {
                    title: format!("执行任务 {s:02} · 审查模块"),
                    brand_id: brands[(s + 1) % brands.len()].to_string(),
                    phase: sub_phase,
                    status_text: if s == 3 {
                        "等待输入".to_string()
                    } else {
                        sub_phase.status_label().to_string()
                    },
                    is_subagent: true,
                    is_last_child: s == 13,
                    elapsed_label: format!("{}s", 12 + s * 7),
                    subagent_count: 0,
                    subagent_kind: "探索".to_string(),
                    elapsed_base_secs: Some((12 + s * 7) as u64),
                    is_orca: s % 3 == 0,
                    is_bot: false,
                    source: if s % 3 == 0 {
                        "orca_session"
                    } else {
                        "session_log"
                    }
                    .to_string(),
                    workspace: None,
                    remote_host: None,
                });
            }
        }
        agent_groups.push(AgentGroupView {
            id: format!("grp-{i:02}"),
            parent: AgentRowView {
                title: format!("会话 #{i:02} · 监控项目"),
                brand_id: brands[i % brands.len()].to_string(),
                phase,
                status_text: phase.status_label().to_string(),
                is_subagent: false,
                is_last_child: false,
                elapsed_label: format!("{}m", i + 1),
                subagent_count: subagents.len(),
                subagent_kind: String::new(),
                elapsed_base_secs: Some(((i + 1) * 60) as u64),
                is_orca: i == 0,
                is_bot: false,
                source: if i == 0 {
                    "orca_session"
                } else {
                    "session_log"
                }
                .to_string(),
                workspace: None,
                remote_host: None,
            },
            collapsed_phase: phase,
            raw_status: raw_status.to_string(),
            waiting_for_subagents: i == 1,
            subagents,
            is_orphan: false,
        });
    }

    let base_ep = {
        let now_u = chrono::Utc::now();
        let loc = now_u.with_timezone(&chrono::Local);
        loc.date_naive()
            .and_hms_opt(0, 1, 0)
            .and_then(|dt| dt.and_local_timezone(chrono::Local).single())
            .map(|dt| dt.timestamp())
            .unwrap_or_else(|| now_u.timestamp())
    };
    let fmt_model = tpm_core::presentation::brand::format_model_display_name;
    let models = vec![
        TokenModelRow {
            model_key: "claude-opus-4-6".to_string(),
            display_name: fmt_model("claude-opus-4-6"),
            brand_id: "claude".to_string(),
            source_id: "claude_code".to_string(),
            source_label: "Claude Code".to_string(),
            requests: 42,
            dims: TokenDims {
                input: 120_000,
                cache_read: 410_000,
                cache_write: 0,
                pure_output: 38_000,
                reasoning: 22_000,
            },
            recent_epoch: base_ep + 30,
            active_live: true,
        },
        TokenModelRow {
            model_key: "gpt-5.3-codex".to_string(),
            display_name: fmt_model("gpt-5.3-codex"),
            brand_id: "codex".to_string(),
            source_id: "codex".to_string(),
            source_label: "Codex".to_string(),
            requests: 31,
            dims: TokenDims {
                input: 95_000,
                cache_read: 210_000,
                cache_write: 0,
                pure_output: 26_000,
                reasoning: 14_000,
            },
            recent_epoch: base_ep + 20,
            active_live: false,
        },
        TokenModelRow {
            model_key: "deepseek-v4-pro".to_string(),
            display_name: fmt_model("deepseek-v4-pro"),
            brand_id: "deepseek".to_string(),
            source_id: "proxy".to_string(),
            source_label: "本地代理".to_string(),
            requests: 27,
            dims: TokenDims {
                input: 62_000,
                cache_read: 145_000,
                cache_write: 0,
                pure_output: 19_000,
                reasoning: 11_000,
            },
            recent_epoch: base_ep + 10,
            active_live: false,
        },
        TokenModelRow {
            model_key: "qwen3.8-max".to_string(),
            display_name: fmt_model("qwen3.8-max"),
            brand_id: "qwen".to_string(),
            source_id: "official".to_string(),
            source_label: "官方账单".to_string(),
            requests: 19,
            dims: TokenDims {
                input: 38_000,
                cache_read: 80_000,
                cache_write: 0,
                pure_output: 12_000,
                reasoning: 6_000,
            },
            recent_epoch: base_ep,
            active_live: false,
        },
    ];

    let total_tok: u64 = models.iter().map(|m| m.dims.total()).sum();
    let metered_models = models
        .iter()
        .enumerate()
        .map(|(i, m)| MeteredModelRowView {
            model_key: m.model_key.clone(),
            display_name: m.display_name.clone(),
            brand_id: m.brand_id.clone(),
            cost: Decimal::from_i128_with_scale((295 - i as i128 * 55).max(30), 2),
            tokens: m.dims.total(),
            share_pct: if total_tok == 0 {
                0.0
            } else {
                m.dims.total() as f64 / total_tok as f64 * 100.0
            },
        })
        .collect();

    let buckets = (0..18usize)
        .map(|i| {
            let base = 25_000 + (i as u64 * 7_300) % 48_000;
            SparklineBucket {
                label: format!("{:02}:00", 6 + i),
                dims: TokenDims {
                    input: base * 2 / 5,
                    cache_read: base * 2,
                    cache_write: 0,
                    pure_output: base / 4,
                    reasoning: base / 7,
                },
                by_model: vec![
                    ("claude-opus-4-6".to_string(), base * 3 / 2),
                    ("gpt-5.3-codex".to_string(), base * 4 / 5),
                    ("deepseek-v4-pro".to_string(), base / 2),
                ],
            }
        })
        .collect();

    let cycles = vec![
        HistoryCycle {
            account_id: Some("demo-volc".to_string()),
            samples: vec![
                HistorySample {
                    timestamp_label: "00:00".to_string(),
                    x_norm: 0.0,
                    remaining_pct: 96.0,
                    used_pct: 4.0,
                    absolute_label: Some("4 / 100 次".to_string()),
                },
                HistorySample {
                    timestamp_label: "04:00".to_string(),
                    x_norm: 0.16,
                    remaining_pct: 64.0,
                    used_pct: 36.0,
                    absolute_label: Some("36 / 100 次".to_string()),
                },
                HistorySample {
                    timestamp_label: "08:00".to_string(),
                    x_norm: 0.34,
                    remaining_pct: 18.0,
                    used_pct: 82.0,
                    absolute_label: Some("82 / 100 次".to_string()),
                },
            ],
        },
        HistoryCycle {
            account_id: Some("demo-bailian".to_string()),
            samples: vec![
                HistorySample {
                    timestamp_label: "10:00".to_string(),
                    x_norm: 0.42,
                    remaining_pct: 100.0,
                    used_pct: 0.0,
                    absolute_label: Some("0 / 100 次".to_string()),
                },
                HistorySample {
                    timestamp_label: "14:00".to_string(),
                    x_norm: 0.65,
                    remaining_pct: 72.0,
                    used_pct: 28.0,
                    absolute_label: Some("28 / 100 次".to_string()),
                },
                HistorySample {
                    timestamp_label: "18:00".to_string(),
                    x_norm: 0.85,
                    remaining_pct: 41.0,
                    used_pct: 59.0,
                    absolute_label: Some("59 / 100 次".to_string()),
                },
                HistorySample {
                    timestamp_label: "20:00".to_string(),
                    x_norm: 1.0,
                    remaining_pct: 32.0,
                    used_pct: 68.0,
                    absolute_label: Some("68 / 100 次".to_string()),
                },
            ],
        },
    ];

    let metered_points = (0..12usize)
        .map(|i| {
            let cost = 1.2 + ((i * 7) % 11) as f64 * 0.48;
            let base = 40_000 + i as u64 * 12_000;
            MeteredHistoryPoint {
                bucket: format!("12/{:02}", 12 + i),
                is_official: i < 8,
                cost,
                cost_dec: Decimal::from_i128_with_scale((cost * 100.0).round() as i128, 2),
                dims: TokenDims {
                    input: base,
                    cache_read: base * 2,
                    cache_write: 0,
                    pure_output: base / 2,
                    reasoning: base / 4,
                },
                cache_rate_pct: (48.0 + (i as f64 * 3.1)).min(88.0),
            }
        })
        .collect();

    Arc::new(M3ViewData {
        agent_groups,
        island_group_keys: Vec::new(),
        agent_summary_text: String::new(),
        agent_summary_tone: String::new(),
        metered_models,
        token_stats: TokenStatsViewData {
            models,
            models_by_range: Default::default(),
            has_windowed_models: false,
            buckets,
            delta_tokens: 14_820,
        },
        history: HistoryViewData {
            cycles,
            reset_marks_x: vec![0.40],
            threshold_pct: 10.0,
            metered_points,
            metered_points_by_account: std::collections::BTreeMap::new(),
            metered_account_options: Vec::new(),
            daily_budget: Some(4.5),
            currency_symbol: "¥".to_string(),
            unit_label: "次".to_string(),
        },
        proxy_error: None,
        dashboard: crate::state_dashboard::DashboardViewData::default(),
    })
}
