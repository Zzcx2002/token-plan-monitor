#![forbid(unsafe_code)]

//! Reconcile custom agent specs without regenerating positional `custom_0` / `custom_1` IDs.

use std::collections::HashSet;

use crate::agent::catalog::{make_custom_slug, sanitize_detail};
use crate::schema::agents::{is_safe_pattern, CustomAgentSpec};

fn is_positional_custom_id(id: &str) -> bool {
    id.strip_prefix("custom_")
        .is_some_and(|rest| !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit()))
}

fn unique_custom_id(base_slug: &str, used: &mut HashSet<String>) -> String {
    let base = format!("custom:{base_slug}");
    if used.insert(base.clone()) {
        return base;
    }
    let mut n = 2u32;
    loop {
        let cand = format!("{base}-{n}");
        if used.insert(cand.clone()) {
            return cand;
        }
        n = n.saturating_add(1);
    }
}

/// Reconcile a comma/newline-separated custom keyword list against existing specs,
/// preserving `custom:<slug>`, custom `label`, and `extra` fields on matches.
pub fn reconcile_custom_agents_csv(
    existing: &[CustomAgentSpec],
    keywords_csv: &str,
) -> Vec<CustomAgentSpec> {
    let mut out = Vec::new();
    let mut used = HashSet::new();
    for part in keywords_csv.split([',', '，', ';', '\n']) {
        let token = part.trim();
        if token.is_empty() || token.chars().count() > 40 || !is_safe_pattern(token) {
            continue;
        }
        if let Some(prev) = existing
            .iter()
            .find(|c| c.pattern.eq_ignore_ascii_case(token) || c.label.eq_ignore_ascii_case(token))
        {
            let mut kept = prev.clone();
            if is_positional_custom_id(&kept.agent_id) {
                kept.agent_id = unique_custom_id(&make_custom_slug(&kept.pattern), &mut used);
            } else {
                used.insert(kept.agent_id.clone());
            }
            out.push(kept);
            continue;
        }
        let id = unique_custom_id(&make_custom_slug(token), &mut used);
        out.push(CustomAgentSpec {
            agent_id: id,
            label: sanitize_detail(token, 40),
            pattern: sanitize_detail(&token.to_lowercase(), 40),
            extra: Default::default(),
        });
    }
    out
}

/// Preserve `custom:<slug>`, `label`, and `extra` when callers submit positional
/// `custom_0`/`custom_1` custom agent entries via `save_config` (`D1-P1-01`).
pub fn reconcile_incoming_custom_agents(
    existing: &[CustomAgentSpec],
    incoming: Vec<CustomAgentSpec>,
) -> Vec<CustomAgentSpec> {
    let mut out = Vec::with_capacity(incoming.len());
    let mut used = HashSet::new();
    for mut item in incoming {
        let is_pos = is_positional_custom_id(&item.agent_id);
        let matched = existing
            .iter()
            .find(|c| c.pattern.eq_ignore_ascii_case(&item.pattern));
        if let Some(prev) = matched {
            if is_pos || item.agent_id == prev.agent_id {
                if !is_positional_custom_id(&prev.agent_id) {
                    item.agent_id = prev.agent_id.clone();
                } else {
                    item.agent_id = unique_custom_id(&make_custom_slug(&item.pattern), &mut used);
                }
                if is_pos && item.label.eq_ignore_ascii_case(&item.pattern) {
                    item.label = prev.label.clone();
                }
                for (k, v) in &prev.extra {
                    item.extra.entry(k.clone()).or_insert_with(|| v.clone());
                }
            }
        } else if is_pos {
            item.agent_id = unique_custom_id(&make_custom_slug(&item.pattern), &mut used);
        }
        used.insert(item.agent_id.clone());
        out.push(item);
    }
    out
}
