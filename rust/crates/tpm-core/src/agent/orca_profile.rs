#![forbid(unsafe_code)]

//! Read-only Orca profile metadata loader (`orca-profile-index.json` + `profile-state.db`).
//! Exact parity with `src/token_plan_monitor/core/orca_sqlite.py:264-357`.

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use rusqlite::Connection;
use serde_json::Value;

use crate::agent::orca_sqlite::{
    norm_path_key, open_sqlite_readonly, sanitize_label, try_table_columns,
    SQLITE_RO_BUSY_TIMEOUT_MS,
};
use crate::atomic_io::{is_unsafe_path, is_unsafe_path_tree};

fn is_safe_profile_id(id: &str) -> bool {
    !id.is_empty()
        && id != "."
        && id != ".."
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
}

/// Read active Orca profile ID from `orca-profile-index.json` (fallback `"local-default"`).
pub fn read_active_profile_id(base_dir: &Path) -> String {
    let idx_path = base_dir.join("orca-profile-index.json");
    if is_unsafe_path(&idx_path) {
        return "local-default".to_string();
    }
    let Ok(text) = fs::read_to_string(&idx_path) else {
        return "local-default".to_string();
    };
    let Ok(raw) = serde_json::from_str::<Value>(&text) else {
        return "local-default".to_string();
    };
    if let Some(pid) = raw.get("activeProfileId").and_then(Value::as_str) {
        let clean = pid.trim();
        if is_safe_profile_id(clean) {
            return clean.to_string();
        }
    }
    "local-default".to_string()
}

/// Parsed Orca `profile-state.db` workspace maps including bot folder workspace IDs.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct OrcaProfileMaps {
    pub folder_labels: BTreeMap<String, String>,
    pub worktree_labels: BTreeMap<String, String>,
    pub ws_paths: Vec<PathBuf>,
    pub bot_folder_ws_ids: HashSet<String>,
}

/// Return `(folder_ws_id -> label, worktree_id -> label, workspace_paths)` from `profile-state.db`.
pub fn load_profile_workspace_maps(
    profile_db: &Path,
) -> (
    BTreeMap<String, String>,
    BTreeMap<String, String>,
    Vec<PathBuf>,
) {
    let maps = load_profile_workspace_maps_with_bots(profile_db);
    (maps.folder_labels, maps.worktree_labels, maps.ws_paths)
}

fn try_load_profile_maps_on_conn(conn: &Connection) -> rusqlite::Result<OrcaProfileMaps> {
    let mut folder_labels = BTreeMap::new();
    let mut worktree_labels = BTreeMap::new();
    let mut ws_paths = Vec::new();
    let mut bot_folder_ws_ids = HashSet::new();

    let mut docs: Vec<(String, Value)> = Vec::new();
    let doc_cols = try_table_columns(conn, "profile_state_documents")?;
    if doc_cols.contains("domain") && doc_cols.contains("payload") {
        let mut stmt = conn.prepare(
            "SELECT domain, payload FROM profile_state_documents \
             WHERE domain IN ('bots', 'folderWorkspaces', 'worktreeMeta', 'repos')",
        )?;
        let rows = stmt.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?;
        for row in rows {
            let (dom, payload) = row?;
            if let Ok(val) = serde_json::from_str::<Value>(&payload) {
                docs.push((dom, val));
            }
        }
    }
    let get_doc = |name: &str| docs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v);

    if let Some(raw_folders) = get_doc("folderWorkspaces").and_then(Value::as_array) {
        for fw in raw_folders {
            let Some(obj) = fw.as_object() else {
                continue;
            };
            let Some(fid) = obj
                .get("id")
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
            else {
                continue;
            };
            let name = obj
                .get("name")
                .and_then(Value::as_str)
                .map(|s| sanitize_label(s, 32))
                .unwrap_or_default();
            if !name.is_empty() {
                folder_labels.insert(format!("folder:{fid}"), name);
            }
            if let Some(fpath) = obj
                .get("folderPath")
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty())
            {
                let fnorm = norm_path_key(Path::new(fpath));
                if fnorm.contains("/.orca/")
                    || fnorm.ends_with("/.orca")
                    || fnorm.contains("/orca/workspaces/")
                {
                    ws_paths.push(PathBuf::from(fpath));
                }
            }
        }
    }

    if let Some(raw_bots) = get_doc("bots").and_then(Value::as_array) {
        for bot in raw_bots {
            let Some(obj) = bot.as_object() else {
                continue;
            };
            let Some(fw_id) = obj
                .get("folderWorkspaceId")
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
            else {
                continue;
            };
            let key = format!("folder:{fw_id}");
            bot_folder_ws_ids.insert(key.clone());
            let bname = obj
                .get("name")
                .and_then(Value::as_str)
                .map(|s| sanitize_label(s, 32))
                .unwrap_or_default();
            if !bname.is_empty() {
                folder_labels.insert(key, bname);
            }
        }
    }

    if let Some(raw_wt_meta) = get_doc("worktreeMeta").and_then(Value::as_object) {
        for (wt_id, meta) in raw_wt_meta {
            if let Some(dname) = meta
                .get("displayName")
                .and_then(Value::as_str)
                .map(|s| sanitize_label(s, 32))
                .filter(|s| !s.is_empty())
            {
                worktree_labels.insert(wt_id.clone(), dname);
            }
        }
    }

    let part_cols = try_table_columns(conn, "profile_state_document_parts")?;
    if part_cols.contains("domain")
        && part_cols.contains("part_key")
        && part_cols.contains("payload")
    {
        let mut stmt = conn.prepare(
            "SELECT part_key, payload FROM profile_state_document_parts WHERE domain = 'worktreeMeta'",
        )?;
        let rows = stmt.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?;
        for row in rows {
            let (part_key, payload) = row?;
            let wt_id = match serde_json::from_str::<Value>(&part_key) {
                Ok(Value::Array(arr)) => arr
                    .first()
                    .and_then(Value::as_str)
                    .unwrap_or(part_key.as_str())
                    .to_string(),
                Ok(Value::String(s)) => s,
                _ => part_key,
            };
            if let Ok(meta) = serde_json::from_str::<Value>(&payload) {
                if let Some(dname) = meta
                    .get("displayName")
                    .and_then(Value::as_str)
                    .map(|s| sanitize_label(s, 32))
                    .filter(|s| !s.is_empty())
                {
                    worktree_labels.insert(wt_id, dname);
                }
            }
        }
    }

    Ok(OrcaProfileMaps {
        folder_labels,
        worktree_labels,
        ws_paths,
        bot_folder_ws_ids,
    })
}

/// Fallible loader for `profile-state.db` workspace labels, paths, and `bot_folder_ws_ids`.
pub fn try_load_profile_workspace_maps_with_bots(profile_db: &Path) -> Option<OrcaProfileMaps> {
    if is_unsafe_path_tree(profile_db) || !profile_db.is_file() {
        return Some(OrcaProfileMaps::default());
    }
    let conn = open_sqlite_readonly(profile_db, SQLITE_RO_BUSY_TIMEOUT_MS)?;
    try_load_profile_maps_on_conn(&conn).ok()
}

/// Load `profile-state.db` workspace labels, workspace paths, and `bot_folder_ws_ids`.
pub fn load_profile_workspace_maps_with_bots(profile_db: &Path) -> OrcaProfileMaps {
    try_load_profile_workspace_maps_with_bots(profile_db).unwrap_or_default()
}
