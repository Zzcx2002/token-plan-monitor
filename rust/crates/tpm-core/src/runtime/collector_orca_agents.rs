#![forbid(unsafe_code)]

//! Orca SQLite domain bundle loader, `c0a0eae` invariants #1–#5 fusion, and parent keepalive.
//! Extracted from `collector_agents.rs` to keep every file strictly `<= 600 LOC`.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::{Path, PathBuf};

use crate::agent::orca_discovery::{
    effective_activity_ms, try_load_domain_sessions_on_conn, try_poll_live_activities_on_conn,
    OrcaLiveActivity, OrcaSessionIndex,
};
use crate::agent::orca_profile::try_load_profile_workspace_maps_with_bots;
use crate::agent::orca_sqlite::{open_sqlite_readonly, SQLITE_RO_BUSY_TIMEOUT_MS};
use crate::agent::{
    agent_display_label, merge_orca_sessions, read_active_profile_id,
    resolve_authoritative_orca_parent, sanitize_id, AgentSession, OrcaOrchestrationSnapshot,
    OrcaProfileMaps, OrcaSessionInfo,
};
use crate::atomic_io::is_unsafe_path;
use crate::metered::readers::OrcaHintIndex;
use crate::schema::agents::AgentPreferences;
use chrono::{DateTime, Utc};

#[cfg(test)]
#[path = "collector_orca_tests.rs"]
mod collector_orca_tests;

pub(crate) const ORCA_LIVE_LOOKBACK_SECS: f64 = 180.0;
pub(crate) const ORCA_COMPLETED_TTL_SECS: f64 = 15.0;
pub(crate) const ORCA_PARENT_GRACE_SECS: f64 = 30.0;

pub(crate) type ProfileWorkspaceMaps = OrcaProfileMaps;

pub(crate) struct OrcaDomainBundle {
    pub(crate) infos: Vec<OrcaSessionInfo>,
    pub(crate) hint_index: OrcaHintIndex,
    pub(crate) session_index: OrcaSessionIndex,
    pub(crate) live_acts: Vec<OrcaLiveActivity>,
}

/// Resolve the active Orca `profile-state.db` path (honoring symlink safety).
#[inline(never)]
pub(crate) fn resolve_profile_db_path(orca_dir: &Path) -> Option<PathBuf> {
    let profiles_dir = orca_dir.join("profiles");
    if is_unsafe_path(&profiles_dir) {
        return None;
    }
    let profile_dir = profiles_dir.join(read_active_profile_id(orca_dir));
    if is_unsafe_path(&profile_dir) {
        return None;
    }
    let profile_db = profile_dir.join("profile-state.db");
    (!is_unsafe_path(&profile_db)).then_some(profile_db)
}

/// Fallible loader for Orca profile workspace maps (`None` on SQLite open/query error).
#[inline(never)]
pub(crate) fn try_load_orca_profile_maps(orca_dir: &Path) -> Option<ProfileWorkspaceMaps> {
    let Some(profile_db) = resolve_profile_db_path(orca_dir) else {
        return Some(OrcaProfileMaps::default());
    };
    try_load_profile_workspace_maps_with_bots(&profile_db)
}

/// Load Orca profile workspace maps (`folder:` + `worktreeMeta` + `bot_folder_ws_ids`) strictly read-only.
#[cfg(test)]
#[inline(never)]
pub(crate) fn load_orca_profile_maps(orca_dir: &Path) -> ProfileWorkspaceMaps {
    try_load_orca_profile_maps(orca_dir).unwrap_or_default()
}

/// Load `agent-session-domain.db` sessions, `OrcaHintIndex`, full `OrcaSessionIndex`,
/// and live activities over ONE read-only SQLite connection (`None` on any error).
#[inline(never)]
pub(crate) fn load_orca_domain_bundle(
    orca_dir: &Path,
    domain_db: &Path,
    profile_maps: &ProfileWorkspaceMaps,
    now: DateTime<Utc>,
) -> Option<OrcaDomainBundle> {
    let conn = open_sqlite_readonly(domain_db, SQLITE_RO_BUSY_TIMEOUT_MS)?;
    let infos = try_load_domain_sessions_on_conn(
        &conn,
        &profile_maps.folder_labels,
        &profile_maps.worktree_labels,
        &profile_maps.bot_folder_ws_ids,
    )
    .ok()?;
    let mut native_entries = Vec::new();
    let mut ws_roots = profile_maps.ws_paths.clone();
    let mut ws_labels_by_path = BTreeMap::new();
    for (wt_id, wt_label) in &profile_maps.worktree_labels {
        let clean = wt_label.trim();
        if !wt_id.is_empty() && !clean.is_empty() {
            let key = crate::agent::norm_path_key(Path::new(&format!("__wt__/{wt_id}")));
            ws_labels_by_path.insert(key, clean.to_string());
        }
    }
    for s in &infos {
        if !s.workspace_path.is_empty() {
            let p = PathBuf::from(&s.workspace_path);
            let norm = crate::agent::norm_path_key(&p);
            if !norm.is_empty() && !s.workspace_label.is_empty() {
                ws_labels_by_path.insert(norm.clone(), s.workspace_label.clone());
            }
            if norm.contains("/.orca/")
                || norm.ends_with("/.orca")
                || norm.contains("/orca/workspaces/")
            {
                ws_roots.push(p);
            }
        }
        for nid in &s.native_session_ids {
            native_entries.push((s.agent_id.clone(), nid.clone(), s.orca_session_id.clone()));
        }
    }
    let hint_index = OrcaHintIndex::new(Some(orca_dir), &ws_roots, &native_entries);
    let mut session_index = OrcaSessionIndex::new(
        infos.clone(),
        Some(orca_dir.to_path_buf()),
        ws_roots,
        ws_labels_by_path,
        BTreeMap::new(),
    );
    let live_acts = if !infos.is_empty() {
        try_poll_live_activities_on_conn(
            &conn,
            &mut session_index,
            now,
            ORCA_LIVE_LOOKBACK_SECS,
            ORCA_COMPLETED_TTL_SECS,
        )
        .ok()?
    } else {
        Vec::new()
    };
    Some(OrcaDomainBundle {
        infos,
        hint_index,
        session_index,
        live_acts,
    })
}

/// Build target executable names from `all_catalog_entries()` + enabled custom rules.
#[inline(never)]
pub fn build_candidate_exes(prefs: &AgentPreferences) -> HashSet<String> {
    crate::runtime::collector_orca_remote::build_candidate_exes_impl(prefs)
}

pub(crate) fn is_agent_enabled(enabled: &[String], agent_id: &str) -> bool {
    enabled.is_empty() || enabled.iter().any(|s| s == agent_id)
}

/// Resolve the platform Orca `userData` directory matching `orca_sqlite.py:171-190`.
#[cfg(windows)]
pub fn default_orca_user_data_dir() -> Option<PathBuf> {
    if let Some(env_dir) = std::env::var_os("ORCA_USER_DATA_DIR") {
        let s = env_dir.to_string_lossy();
        let trimmed = s.trim();
        if !trimmed.is_empty() {
            return Some(PathBuf::from(trimmed));
        }
    }
    if let Some(appdata) = std::env::var_os("APPDATA") {
        let trimmed = appdata.to_string_lossy().trim().to_string();
        if !trimmed.is_empty() {
            return Some(PathBuf::from(trimmed).join("orca"));
        }
    }
    std::env::var_os("USERPROFILE").map(|h| {
        PathBuf::from(h)
            .join("AppData")
            .join("Roaming")
            .join("orca")
    })
}

#[cfg(target_os = "macos")]
pub fn macos_orca_user_data_dir_from(home: Option<&Path>) -> Option<PathBuf> {
    home.map(|h| h.join("Library").join("Application Support").join("orca"))
}

#[cfg(target_os = "macos")]
pub fn default_orca_user_data_dir() -> Option<PathBuf> {
    if let Some(env_dir) = std::env::var_os("ORCA_USER_DATA_DIR") {
        let s = env_dir.to_string_lossy();
        let trimmed = s.trim();
        if !trimmed.is_empty() {
            return Some(PathBuf::from(trimmed));
        }
    }
    let home = std::env::var_os("HOME").map(PathBuf::from);
    macos_orca_user_data_dir_from(home.as_deref())
}

#[cfg(not(any(windows, target_os = "macos")))]
pub fn default_orca_user_data_dir() -> Option<PathBuf> {
    std::env::var_os("ORCA_USER_DATA_DIR")
        .map(|s| s.to_string_lossy().trim().to_string())
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .or_else(|| {
            std::env::var_os("XDG_CONFIG_HOME")
                .map(|d| PathBuf::from(d).join("orca"))
                .or_else(|| {
                    std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".config").join("orca"))
                })
        })
}

/// Prefer `data_dir` when it directly contains Orca DBs (tests/overrides), otherwise OS default.
#[inline(never)]
pub(crate) fn resolve_orca_db_dir(data_dir: &Path) -> Option<PathBuf> {
    if data_dir.join("agent-session-domain.db").is_file()
        || data_dir.join("orchestration.db").is_file()
    {
        return Some(data_dir.to_path_buf());
    }
    default_orca_user_data_dir()
}

/// Resolve workspace label preferring `info`, live `activity`, explicit `worktree_labels`, then index.
pub fn resolve_orca_ws_label<'a>(
    info_ws: &'a str,
    act_ws: &'a str,
    worktree_id: &str,
    orca_index: Option<&'a OrcaSessionIndex>,
    worktree_labels: Option<&'a BTreeMap<String, String>>,
) -> &'a str {
    if !info_ws.is_empty() {
        return info_ws;
    }
    if !act_ws.is_empty() {
        return act_ws;
    }
    if !worktree_id.is_empty() {
        if let Some(lbl) = worktree_labels.and_then(|m| m.get(worktree_id)) {
            if !lbl.is_empty() {
                return lbl.as_str();
            }
        }
        if let Some(idx) = orca_index {
            let key = PathBuf::from(format!("__wt__/{worktree_id}"));
            let lbl = idx.workspace_label_for_path(&key);
            if !lbl.is_empty() {
                return lbl;
            }
        }
    }
    ""
}

pub(crate) fn is_info_slept(info: &OrcaSessionInfo) -> bool {
    info.lease_slept_at_ms > 0 && !info.lease_live
}

pub(crate) fn is_info_released(info: &OrcaSessionInfo) -> bool {
    info.lease_claim_status.eq_ignore_ascii_case("released")
}

fn info_updated_utc(info: &OrcaSessionInfo) -> DateTime<Utc> {
    let ms = effective_activity_ms(info);
    if ms > 0 {
        DateTime::from_timestamp_millis(ms).unwrap_or(DateTime::UNIX_EPOCH)
    } else {
        DateTime::UNIX_EPOCH
    }
}

fn clean_session_key_id(raw: &str, fallback: &str) -> String {
    let c = sanitize_id(raw, 64);
    if !c.is_empty() {
        return c;
    }
    let fb = sanitize_id(fallback, 64);
    if !fb.is_empty() {
        fb
    } else {
        raw.to_string()
    }
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
fn make_orca_session(
    info: &OrcaSessionInfo,
    key_raw: &str,
    phase: &str,
    detail: &str,
    started_at: Option<DateTime<Utc>>,
    updated_at: DateTime<Utc>,
    owner_pid: Option<u32>,
    parent_orca: Option<&str>,
    parent_ref: Option<&str>,
    role_hint: &str,
    ws_label: &str,
) -> Option<AgentSession> {
    let clean_id = clean_session_key_id(key_raw, &info.orca_session_id);
    let skey = format!("orca:{}:{clean_id}", info.agent_id);
    let is_sub = parent_orca.is_some();
    let label = agent_display_label(&info.agent_id, false);
    let mut sess = AgentSession::try_new(
        &info.agent_id,
        &label,
        phase,
        "orca_session",
        &skey,
        detail,
        started_at,
        updated_at,
        owner_pid,
        is_sub,
        if is_sub { parent_ref } else { None },
        if is_sub {
            Some(clean_id.as_str())
        } else {
            None
        },
        if is_sub { role_hint } else { "" },
        "orca",
        ws_label,
        Some(&info.orca_session_id),
        parent_orca,
    )
    .ok()?;
    sess.is_bot = if is_sub {
        info.is_bot && !info.is_bot_ws_only
    } else {
        info.is_bot
    };
    Some(sess)
}

/// Fuse Orca domain records, TTL-filtered live activities, `OrcaSessionIndex`
/// (`embedded_subagent_parents` + `folder:` labels), and `orchestration.db`
/// enforcing `c0a0eae` invariants #1–#5. Uses flat `Vec` lookups for compact `.text`.
#[cfg(test)]
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(crate) fn fuse_orca_infos_full(
    infos: &[OrcaSessionInfo],
    live_acts: &[&OrcaLiveActivity],
    orca_index: Option<&OrcaSessionIndex>,
    orch: Option<&OrcaOrchestrationSnapshot>,
    enabled_agents: &[String],
    prev_by_key: &BTreeMap<String, AgentSession>,
    merged: &mut BTreeMap<String, AgentSession>,
    now: DateTime<Utc>,
) {
    let mut remote_hosts = HashMap::new();
    fuse_orca_infos_with_remotes(
        infos,
        live_acts,
        orca_index,
        orch,
        enabled_agents,
        prev_by_key,
        merged,
        &mut remote_hosts,
        now,
    );
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(crate) fn fuse_orca_infos_with_remotes(
    infos: &[OrcaSessionInfo],
    live_acts: &[&OrcaLiveActivity],
    orca_index: Option<&OrcaSessionIndex>,
    orch: Option<&OrcaOrchestrationSnapshot>,
    enabled_agents: &[String],
    prev_by_key: &BTreeMap<String, AgentSession>,
    merged: &mut BTreeMap<String, AgentSession>,
    remote_hosts: &mut HashMap<String, String>,
    now: DateTime<Utc>,
) {
    let mut orca_sessions: Vec<AgentSession> = Vec::with_capacity(infos.len());
    let mut emitted_pos: Vec<(&str, usize)> = Vec::with_capacity(infos.len());
    let mut active_child_creators: Vec<String> = Vec::new();

    for info in infos {
        if !is_agent_enabled(enabled_agents, &info.agent_id)
            || is_info_slept(info)
            || is_info_released(info)
        {
            continue;
        }
        let native_id = info
            .native_session_ids
            .first()
            .map(String::as_str)
            .unwrap_or("");
        let auth = resolve_authoritative_orca_parent(
            Some(&info.orca_session_id),
            &info.agent_id,
            native_id,
            orca_index,
            orch,
        );
        let act = live_acts
            .iter()
            .copied()
            .find(|a| a.orca_session_id == info.orca_session_id);
        let mut parent_orca = auth.parent_orca_session_id;
        let mut role_hint = auth.role_hint;
        if parent_orca.is_none() {
            if let Some(a) = act {
                if let Some(ref po) = a.parent_orca_session_id {
                    parent_orca = Some(po.clone());
                    if role_hint.is_empty() {
                        role_hint = if a.subagent_group_key.is_empty() {
                            "子代理".to_string()
                        } else {
                            a.subagent_group_key.clone()
                        };
                    }
                }
            }
        }
        // D-27/D-35: dormant Orca bots stay hidden; embedded subagents never inherit `is_bot_ws`.
        let eff_is_bot = if parent_orca.is_some() {
            info.is_bot && !info.is_bot_ws_only
        } else {
            info.is_bot
        };
        if act.is_none() && (eff_is_bot || info.is_background || effective_activity_ms(info) == 0) {
            continue;
        }
        // Invariant #1: `lease_live == true` defaults to `idle` ("等待中") with its REAL timestamp.
        let (phase, detail, started_at, updated_at, owner_pid) = if let Some(a) = act {
            (
                a.phase.as_str(),
                a.detail.as_str(),
                a.started_at,
                a.updated_at,
                a.owner_pid.or(info.owner_pid),
            )
        } else {
            (
                "idle",
                "等待中",
                None,
                info_updated_utc(info),
                info.owner_pid,
            )
        };
        if let Some(ref po) = parent_orca {
            if matches!(phase, "running" | "waiting_approval")
                && !active_child_creators.iter().any(|c| c == po)
            {
                active_child_creators.push(po.clone());
            }
        }
        let parent_ref = auth
            .parent_native_session_id
            .as_deref()
            .or(parent_orca.as_deref());
        let wt_id = orch
            .and_then(|o| o.parent_for_session(&info.orca_session_id))
            .map(|r| r.worktree_id.as_str())
            .unwrap_or("");
        let ws_label = resolve_orca_ws_label(
            &info.workspace_label,
            act.map(|a| a.workspace_label.as_str()).unwrap_or(""),
            wt_id,
            orca_index,
            None,
        );
        let key_raw = if native_id.is_empty() {
            info.orca_session_id.as_str()
        } else {
            native_id
        };
        if let Some(sess) = make_orca_session(
            info,
            key_raw,
            phase,
            detail,
            started_at,
            updated_at,
            owner_pid,
            parent_orca.as_deref(),
            parent_ref,
            &role_hint,
            ws_label,
        ) {
            emitted_pos.push((info.orca_session_id.as_str(), orca_sessions.len()));
            orca_sessions.push(sess);
        }
    }

    // Cross-host remote dispatches (fresh per-cycle side map, zero SSH, zero local L3 suppression).
    let (remote_sessions, remote_creators) =
        crate::runtime::collector_orca_remote::synthesize_remote_sessions(
            orch,
            infos,
            orca_index,
            enabled_agents,
            now,
            remote_hosts,
        );
    for rc in remote_creators {
        if !active_child_creators.iter().any(|c| c == &rc) {
            active_child_creators.push(rc);
        }
    }
    orca_sessions.extend(remote_sessions);

    // Invariant #5: Keep parent coordinators alive in `waiting("等待子任务")` while active/grace
    // children exist (`ORCA_PARENT_GRACE_SECS = 30.0`, no 180s cap).
    let mut creator_candidates: Vec<String> = active_child_creators.clone();
    if let Some(o) = orch {
        for k in o.children_by_creator_session.keys() {
            if !creator_candidates.iter().any(|c| c == k) {
                creator_candidates.push(k.clone());
            }
        }
        for k in o.remote_creator_session_ids() {
            if !creator_candidates.iter().any(|c| c == &k) {
                creator_candidates.push(k);
            }
        }
    }
    for creator_sid in creator_candidates {
        let has_children = active_child_creators.iter().any(|c| c == &creator_sid)
            || orch.is_some_and(|o| {
                o.has_active_or_grace_children(&creator_sid, now, ORCA_PARENT_GRACE_SECS)
            });
        if !has_children {
            continue;
        }
        if let Some(&(_, pos)) = emitted_pos.iter().find(|(sid, _)| *sid == creator_sid) {
            let s = &mut orca_sessions[pos];
            if !s.is_subagent && matches!(s.phase.as_str(), "idle" | "waiting") {
                s.phase = "waiting".to_string();
                s.detail = "等待子任务".to_string();
                s.started_at = None;
            }
            continue;
        }
        let Some(c_info) = orca_index
            .and_then(|idx| idx.lookup_by_orca_session_id(&creator_sid))
            .or_else(|| infos.iter().find(|i| i.orca_session_id == creator_sid))
        else {
            continue;
        };
        if !is_agent_enabled(enabled_agents, &c_info.agent_id)
            || is_info_slept(c_info)
            || is_info_released(c_info)
        {
            continue;
        }
        let raw_id = c_info
            .native_session_ids
            .first()
            .map(String::as_str)
            .unwrap_or(&c_info.orca_session_id);
        let ts = info_updated_utc(c_info);
        let upd = if ts > DateTime::UNIX_EPOCH { ts } else { now };
        if let Some(sess) = make_orca_session(
            c_info,
            raw_id,
            "waiting",
            "等待子任务",
            None,
            upd,
            c_info.owner_pid,
            None,
            None,
            "",
            &c_info.workspace_label,
        ) {
            orca_sessions.push(sess);
        }
    }

    if !orca_sessions.is_empty() {
        merge_orca_sessions(&orca_sessions, prev_by_key, merged);
    }
}
