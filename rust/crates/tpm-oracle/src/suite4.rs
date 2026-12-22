#![forbid(unsafe_code)]

//! Golden Oracle Suite 4: 14 Agents, Process Detection, Orca Read-Only SQLite & Fusion,
//! `c0a0eae` Zero-False-Waiting FSM, Grouping, and Notifications.

use std::collections::BTreeMap;

use chrono::{DateTime, TimeZone, Utc};
use serde_json::{json, Value};
use tpm_core::agent::{
    agent_brand_icon_id, agent_display_label, agent_sf_symbol, catalog_entry_for,
    evaluate_agent_notifications, extract_lease_meta, format_custom_patterns, format_elapsed,
    group_agent_sessions, id_matches, match_process, parse_custom_patterns, session_status_text,
    subagent_display_role, visible_hud_sessions, AgentActivitySnapshot, AgentPreferences,
    AgentSession, ProcessActivityTracker, ProcessSample, AGENT_CATALOG, AGENT_CATALOG_VERSION,
    DEFAULT_ENABLED_AGENTS, V2_AUTO_ENABLED_AGENTS,
};
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::schema::agents::CustomAgentSpec;

pub fn run_suite4_fixture(fixture: &Value) -> CoreResult<Value> {
    let op = fixture
        .get("op")
        .and_then(Value::as_str)
        .ok_or_else(|| CoreError::Validation("suite4 fixture missing op".to_string()))?;
    let inp = fixture.get("input").unwrap_or(&Value::Null);

    match op {
        "catalog_info" => op_catalog_info(inp),
        "match_process" => op_match_process(inp),
        "process_tracker" => op_process_tracker(inp),
        "extract_lease_meta" => op_extract_lease_meta(inp),
        "orca_sqlite_discovery" => crate::suite4_orca::op_orca_sqlite_discovery(inp),
        "orca_fusion" => crate::suite4_orca::op_orca_fusion(inp),
        "merge_agent_signals" => crate::suite4_orca::op_merge_agent_signals(inp),
        "grouping" => op_grouping(inp),
        "notifications" => op_notifications(inp),
        "snapshot_props" => op_snapshot_props(inp),
        other => Err(CoreError::Validation(format!(
            "unsupported suite4 op: {other}"
        ))),
    }
}

pub(crate) fn parse_dt(raw: &str) -> CoreResult<DateTime<Utc>> {
    let norm = raw.trim().replace('Z', "+00:00");
    DateTime::parse_from_rfc3339(&norm)
        .map(|dt| dt.with_timezone(&Utc))
        .map_err(|e| CoreError::Validation(format!("invalid timestamp {raw}: {e}")))
}

fn parse_opt_dt(val: Option<&Value>) -> CoreResult<Option<DateTime<Utc>>> {
    match val {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) if !s.trim().is_empty() => Ok(Some(parse_dt(s)?)),
        Some(other) => Err(CoreError::Validation(format!(
            "invalid optional timestamp: {other}"
        ))),
    }
}

fn dt_to_iso_z(dt: DateTime<Utc>) -> String {
    if dt.timestamp_subsec_nanos() == 0 {
        dt.format("%Y-%m-%dT%H:%M:%SZ").to_string()
    } else {
        dt.format("%Y-%m-%dT%H:%M:%S%.3fZ").to_string()
    }
}

pub(crate) fn parse_prefs(val: Option<&Value>) -> AgentPreferences {
    let (prefs, _) = AgentPreferences::from_json_with_migration(val);
    prefs
}

fn parse_custom_specs(val: Option<&Value>) -> Vec<CustomAgentSpec> {
    val.and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(CustomAgentSpec::from_json_tolerant)
                .collect()
        })
        .unwrap_or_default()
}

pub(crate) fn parse_session(val: &Value) -> CoreResult<AgentSession> {
    let obj = val
        .as_object()
        .ok_or_else(|| CoreError::Validation("session must be an object".to_string()))?;
    let s = |k: &str| obj.get(k).and_then(Value::as_str).unwrap_or("");
    let opt_s = |k: &str| obj.get(k).and_then(Value::as_str).filter(|x| !x.is_empty());
    let updated_at = parse_opt_dt(obj.get("updated_at"))?
        .unwrap_or_else(|| Utc.timestamp_opt(0, 0).single().unwrap_or_else(Utc::now));
    let started_at = parse_opt_dt(obj.get("started_at"))?;
    let pid = obj
        .get("pid")
        .and_then(Value::as_u64)
        .and_then(|v| u32::try_from(v).ok());
    let is_sub = obj
        .get("is_subagent")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    AgentSession::try_new(
        s("agent_id"),
        s("label"),
        s("phase"),
        s("source"),
        s("session_key"),
        s("detail"),
        started_at,
        updated_at,
        pid,
        is_sub,
        opt_s("parent_session_id"),
        opt_s("subagent_id"),
        s("subagent_type"),
        s("host_app"),
        s("workspace_label"),
        opt_s("orca_session_id"),
        opt_s("parent_orca_session_id"),
    )
}

pub(crate) fn session_to_json(s: &AgentSession) -> Value {
    json!({
        "agent_id": s.agent_id,
        "label": s.label,
        "phase": s.phase,
        "source": s.source,
        "session_key": s.session_key,
        "detail": s.detail,
        "started_at": s.started_at.map(dt_to_iso_z),
        "updated_at": dt_to_iso_z(s.updated_at),
        "pid": s.pid,
        "is_subagent": s.is_subagent,
        "parent_session_id": s.parent_session_id,
        "subagent_id": s.subagent_id,
        "subagent_type": s.subagent_type,
        "host_app": s.host_app,
        "workspace_label": s.workspace_label,
        "orca_session_id": s.orca_session_id,
        "parent_orca_session_id": s.parent_orca_session_id,
    })
}

fn op_catalog_info(inp: &Value) -> CoreResult<Value> {
    let entries: Vec<Value> = AGENT_CATALOG
        .iter()
        .map(|e| {
            json!({
                "agent_id": e.agent_id,
                "label": e.label,
                "short_label": e.short_label,
                "sf_symbol": e.sf_symbol,
                "default_enabled": e.default_enabled,
                "supports_claude_hook": e.supports_claude_hook,
                "process_names": e.process_names,
                "arg_markers": e.arg_markers,
                "cpu_active_threshold": e.cpu_active_threshold,
                "is_ide_host": e.is_ide_host,
                "brand_icon": e.brand_icon,
            })
        })
        .collect();
    let lookup_id = inp.get("lookup_id").and_then(Value::as_str).unwrap_or("");
    let custom_raw = inp
        .get("custom_patterns")
        .and_then(Value::as_str)
        .unwrap_or("");
    let parsed_custom = parse_custom_patterns(custom_raw).map(|specs| {
        json!({
            "ok": true,
            "formatted": format_custom_patterns(&specs),
            "specs": specs.iter().map(|s| json!({
                "agent_id": s.agent_id,
                "label": s.label,
                "pattern": s.pattern,
            })).collect::<Vec<_>>(),
        })
    });
    let custom_json = match parsed_custom {
        Ok(v) => v,
        Err(_) => json!({ "ok": false }),
    };
    let (migrated_prefs, migrated) =
        AgentPreferences::from_json_with_migration(inp.get("prefs_raw"));
    Ok(json!({
        "catalog_version": AGENT_CATALOG_VERSION,
        "count": AGENT_CATALOG.len(),
        "default_enabled_agents": DEFAULT_ENABLED_AGENTS,
        "v2_auto_enabled_agents": V2_AUTO_ENABLED_AGENTS,
        "entries": entries,
        "lookup": if lookup_id.is_empty() {
            Value::Null
        } else {
            json!({
                "display_label": agent_display_label(lookup_id, false),
                "short_label": agent_display_label(lookup_id, true),
                "sf_symbol": agent_sf_symbol(lookup_id),
                "brand_icon": agent_brand_icon_id(lookup_id),
            })
        },
        "custom": custom_json,
        "migrated": migrated,
        "enabled_agents": migrated_prefs.enabled_agents,
    }))
}

fn op_match_process(inp: &Value) -> CoreResult<Value> {
    let enabled_ids: Vec<String> = inp
        .get("enabled_agents")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(Value::as_str)
                .map(String::from)
                .collect()
        })
        .unwrap_or_else(|| {
            AGENT_CATALOG
                .iter()
                .map(|e| e.agent_id.to_string())
                .collect()
        });
    let enabled_entries: Vec<_> = enabled_ids
        .iter()
        .filter_map(|id| catalog_entry_for(id))
        .collect();
    let custom_specs = parse_custom_specs(inp.get("custom_agents"));
    let samples: Vec<ProcessSample> = inp
        .get("samples")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(|v| serde_json::from_value(v.clone()).ok())
                .collect()
        })
        .unwrap_or_default();

    let results: Vec<Value> = samples
        .iter()
        .map(
            |s| match match_process(s, &enabled_entries, &custom_specs) {
                Some(m) => json!({
                    "pid": s.pid,
                    "matched": true,
                    "agent_id": m.agent_id,
                    "label": m.label,
                    "cpu_threshold": m.cpu_threshold,
                    "is_ide_host": m.is_ide_host,
                }),
                None => json!({
                    "pid": s.pid,
                    "matched": false,
                }),
            },
        )
        .collect();
    Ok(json!({ "results": results }))
}

fn op_process_tracker(inp: &Value) -> CoreResult<Value> {
    let prefs = parse_prefs(inp.get("prefs"));
    let mut tracker = ProcessActivityTracker::new();
    let ticks = inp
        .get("ticks")
        .and_then(Value::as_array)
        .ok_or_else(|| CoreError::Validation("process_tracker requires ticks".to_string()))?;
    let mut out_ticks = Vec::with_capacity(ticks.len());
    for tick in ticks {
        let now = parse_dt(
            tick.get("now")
                .and_then(Value::as_str)
                .ok_or_else(|| CoreError::Validation("tick missing now".to_string()))?,
        )?;
        let samples: Vec<ProcessSample> = tick
            .get("samples")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(|v| serde_json::from_value(v.clone()).ok())
                    .collect()
            })
            .unwrap_or_default();
        let (mut sessions, _) = tracker.evaluate(&samples, &prefs, now);
        sessions.sort_by(|a, b| a.session_key.cmp(&b.session_key));
        out_ticks.push(json!({
            "sessions": sessions.iter().map(session_to_json).collect::<Vec<_>>(),
        }));
    }
    Ok(json!({ "ticks": out_ticks }))
}

fn op_extract_lease_meta(inp: &Value) -> CoreResult<Value> {
    let meta = extract_lease_meta(inp);
    Ok(json!({
        "claim_status": meta.claim_status,
        "lease_live": meta.lease_live,
        "owner_pid": meta.owner_pid,
        "slept_at_ms": meta.slept_at_ms,
    }))
}

fn op_grouping(inp: &Value) -> CoreResult<Value> {
    let mut sessions = Vec::new();
    if let Some(arr) = inp.get("sessions").and_then(Value::as_array) {
        for item in arr {
            sessions.push(parse_session(item)?);
        }
    }
    let include_idle = inp
        .get("include_idle")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let compact = inp.get("compact").and_then(Value::as_bool).unwrap_or(false);
    let now_opt = parse_opt_dt(inp.get("now"))?;
    let snap = AgentActivitySnapshot {
        sessions: sessions.clone(),
        observed_at: now_opt,
    };
    let visible = visible_hud_sessions(Some(&snap), include_idle);
    let groups = group_agent_sessions(Some(&snap), include_idle);
    let elapsed_out = match (inp.get("elapsed_started_at"), now_opt) {
        (Some(v), Some(now)) => format_elapsed(parse_opt_dt(Some(v))?, now),
        _ => String::new(),
    };
    Ok(json!({
        "visible_keys": visible.iter().map(|s| s.session_key.clone()).collect::<Vec<_>>(),
        "elapsed": elapsed_out,
        "groups": groups.iter().map(|g| json!({
            "group_key": g.group_key,
            "agent_id": g.agent_id,
            "effective_phase": g.effective_phase,
            "display_phase_expanded": g.display_phase(false),
            "display_phase_collapsed": g.display_phase(true),
            "has_waiting_subagent": g.has_waiting_subagent(),
            "parent_title": g.parent_title(false),
            "parent_title_short": g.parent_title(true),
            "conversation_id": g.conversation_id,
            "conversation_tag": g.conversation_tag,
            "parent_waiting_subagents": g.parent_waiting_subagents,
            "host_app": g.host_app,
            "workspace_label": g.workspace_label,
            "parent_status": g.parent.as_ref().map(|p| session_status_text(p, compact, g.parent_waiting_subagents)),
            "subagents": g.subagents.iter().map(|sub| json!({
                "session_key": sub.session_key,
                "phase": sub.phase,
                "role": subagent_display_role(sub),
                "status": session_status_text(sub, compact, false),
            })).collect::<Vec<_>>(),
        })).collect::<Vec<_>>(),
    }))
}

fn op_notifications(inp: &Value) -> CoreResult<Value> {
    let prefs = parse_prefs(inp.get("prefs"));
    let id_checks: Vec<bool> = inp
        .get("id_pairs")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .map(|pair| {
                    let a = pair.get(0).and_then(Value::as_str).unwrap_or("");
                    let b = pair.get(1).and_then(Value::as_str).unwrap_or("");
                    id_matches(a, b)
                })
                .collect()
        })
        .unwrap_or_default();

    let mut prev: Option<AgentActivitySnapshot> = None;
    let mut cooldowns = BTreeMap::new();
    let mut out_ticks = Vec::new();
    if let Some(ticks) = inp.get("ticks").and_then(Value::as_array) {
        for tick in ticks {
            let now = parse_dt(
                tick.get("now")
                    .and_then(Value::as_str)
                    .ok_or_else(|| CoreError::Validation("tick missing now".to_string()))?,
            )?;
            let mut sessions = Vec::new();
            if let Some(arr) = tick.get("sessions").and_then(Value::as_array) {
                for item in arr {
                    sessions.push(parse_session(item)?);
                }
            }
            let cur = AgentActivitySnapshot {
                sessions,
                observed_at: Some(now),
            };
            let (events, next_cd) =
                evaluate_agent_notifications(prev.as_ref(), &cur, &prefs, &cooldowns, now);
            out_ticks.push(json!({
                "events": events.iter().map(|e| json!({
                    "category": e.category,
                    "agent_id": e.agent_id,
                    "label": e.label,
                    "session_key": e.session_key,
                    "detail": e.detail,
                    "is_subagent": e.is_subagent,
                    "subagent_type": e.subagent_type,
                    "host_app": e.host_app,
                    "workspace_label": e.workspace_label,
                })).collect::<Vec<_>>(),
                "cooldown_count": next_cd.len(),
            }));
            cooldowns = next_cd;
            prev = Some(cur);
        }
    }
    Ok(json!({
        "id_checks": id_checks,
        "ticks": out_ticks,
    }))
}

fn op_snapshot_props(inp: &Value) -> CoreResult<Value> {
    let mut sessions = Vec::new();
    if let Some(arr) = inp.get("sessions").and_then(Value::as_array) {
        for item in arr {
            sessions.push(parse_session(item)?);
        }
    }
    let snap = AgentActivitySnapshot {
        sessions,
        observed_at: parse_opt_dt(inp.get("observed_at"))?,
    };
    Ok(json!({
        "has_live_activity": snap.has_live_activity(),
        "primary_phase": snap.primary_phase(),
        "tray_activity": snap.tray_activity(),
        "main_count": snap.main_sessions().len(),
        "subagent_count": snap.subagent_sessions().len(),
        "active_count": snap.active_sessions().len(),
        "waiting_count": snap.waiting_sessions().len(),
        "running_count": snap.running_sessions().len(),
        "standby_count": snap.standby_sessions().len(),
        "idle_count": snap.idle_sessions().len(),
        "structural_key": snap.structural_key(),
    }))
}
