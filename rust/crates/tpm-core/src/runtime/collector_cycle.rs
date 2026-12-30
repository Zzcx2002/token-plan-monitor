#![forbid(unsafe_code)]

//! Single background polling cycle extracted from `collector.rs`
//! (keeps both `collector.rs` and `collector_cycle.rs` well under 520 LOC).

use std::collections::HashSet;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Instant;

use crate::http::default_transport;
use crate::ledger::compute_events_dir_fingerprint;
use crate::runtime::proc_platform::{poll_data_dir_dirty, DataDirWatcher, ProcessSampler};
use crate::runtime::WakeSink;
use crate::schema::config::ConfigFile;
use crate::schema::metered::MeteredPreferences;
use crate::schema::read_json_value;
use crate::vault::{CredentialVault, SecretBackend};
use chrono::Utc;

use crate::runtime::alerts::{AlertEvaluator, AlertPolicy};
use crate::runtime::collector::collector_perf::{
    disabled_quota_account_ids, log_err_display, log_warn_display, resolve_local_poll_interval,
    ANTIGRAVITY_EXES,
};
use crate::runtime::collector::{
    plan_poll_interval, should_poll_plans, should_trigger_agy_early_refresh, AlertMailbox,
    CycleState, PlanPollSig,
};
use crate::runtime::collector_agents::{build_candidate_exes, sync_and_collect_agents};
use crate::runtime::collector_history_io::{persist_snapshot_and_history, quota_account_hash};
use crate::runtime::collector_live::{
    has_live_antigravity_process, load_cached_snapshot_at, load_plan_history_for_account,
    poll_plan_account_full, query_antigravity_tier1_only, resolve_account_display,
};
use crate::runtime::collector_metered::{
    fetch_metered_balances_with_vault, load_metered_aggregates_cached,
};
use crate::runtime::collector_plan_view::snapshot_to_plan_view;
use crate::runtime::collector_proxy::{reconcile_lazy_proxy_with_backend, LazyProxyHandle};
use crate::runtime::plan_projection::apply_plan_tier_override;
use crate::runtime::state::SharedStateHandle;
use crate::runtime::state_load::{
    default_agents_file_with_idle, load_live_view_state_with_agents,
    read_agents_file_with_retry_default,
};
use crate::runtime::state_m3::M3ViewData;

#[inline]
fn is_cancelled(stop_flag: &AtomicBool) -> bool {
    stop_flag.load(Ordering::Acquire)
}

#[allow(clippy::too_many_arguments)]
pub fn run_one_cycle(
    data_dir: &Path,
    wake_sink: &WakeSink,
    mailbox: &SharedStateHandle,
    alerts: &AlertMailbox,
    evaluator: &mut AlertEvaluator,
    spi: &mut dyn ProcessSampler,
    watcher: &mut DataDirWatcher,
    proxy_handle: &mut Option<LazyProxyHandle>,
    last_proxy_error: &mut Option<String>,
    cycle_state: &mut CycleState,
    secret_backend: &dyn SecretBackend,
    default_island_show_idle: bool,
    system_is_dark: bool,
    allow_live_credentials: bool,
    force_plan_poll: bool,
    stop_flag: &AtomicBool,
) {
    if is_cancelled(stop_flag) {
        return;
    }
    let now = Utc::now();
    let cfg = read_json_value(&data_dir.join("config.json"))
        .ok()
        .flatten()
        .map(|v| ConfigFile::from_json_tolerant(&v))
        .unwrap_or_default();
    let agents_file = match read_agents_file_with_retry_default(data_dir, default_island_show_idle)
    {
        Ok(af) => {
            cycle_state.last_good_agents_prefs = Some(af.clone());
            af
        }
        Err(err) => {
            crate::runtime::runtime_log_warn(
                "collector",
                &format!("agents.json read failed; retaining last good prefs: {err}"),
            );
            cycle_state
                .last_good_agents_prefs
                .clone()
                .unwrap_or_else(|| default_agents_file_with_idle(default_island_show_idle))
        }
    };
    let metered_prefs = read_json_value(&data_dir.join("metered.json"))
        .ok()
        .flatten()
        .map(|v| MeteredPreferences::from_json_tolerant(&v))
        .unwrap_or_default();

    let now_inst = Instant::now();
    let dir_dirty = poll_data_dir_dirty(watcher);
    let force_scan = force_plan_poll || dir_dirty;
    cycle_state.poll_interval = resolve_local_poll_interval(&cfg);

    if is_cancelled(stop_flag) {
        return;
    }
    reconcile_lazy_proxy_with_backend(
        data_dir,
        &metered_prefs,
        proxy_handle,
        last_proxy_error,
        secret_backend,
    );

    if is_cancelled(stop_flag) {
        return;
    }
    let mut invalidate_ledger = false;
    if let Some(ledger) = cycle_state.rw_ledger.ensure_open(data_dir) {
        let mut writes = 0u64;
        let events_dir = data_dir.join("metered").join("events");
        if events_dir.is_dir() {
            let cur_fp = compute_events_dir_fingerprint(&events_dir).ok();
            let db_fp = ledger.imported_jsonl_fingerprint().ok().flatten();
            let unchanged = cur_fp.is_some() && cur_fp == db_fp;
            if unchanged {
                cycle_state.last_jsonl_fp = cur_fp;
            } else {
                match ledger.migrate_jsonl_dir_with_cancel(&events_dir, &|| is_cancelled(stop_flag))
                {
                    Ok(Some(rep)) => {
                        cycle_state.last_jsonl_fp = cur_fp;
                        writes = writes.saturating_add(rep.lines_read as u64);
                    }
                    Ok(None) => return,
                    Err(err) => {
                        log_err_display("collector", "migrate_jsonl_dir failed", &err);
                        cycle_state.last_jsonl_fp = None;
                        invalidate_ledger = true;
                    }
                }
            }
        }
        if is_cancelled(stop_flag) {
            return;
        }
        if allow_live_credentials && !invalidate_ledger {
            let proxy_ports: Vec<u16> = proxy_handle
                .as_ref()
                .map(|h| vec![h.port])
                .unwrap_or_default();
            let out = cycle_state
                .reader_state
                .poll_and_persist_cached_with_cancel(
                    data_dir,
                    &metered_prefs.log_reader,
                    ledger,
                    &proxy_ports,
                    now,
                    &mut cycle_state.orca_cache,
                    &mut cycle_state.agent_signals.log_watchers,
                    &agents_file.agents.enabled_agents,
                    force_scan,
                    now_inst,
                    stop_flag,
                );
            if out.cancelled || is_cancelled(stop_flag) {
                return;
            }
            writes = writes.saturating_add(out.events_written as u64);
            if out.ledger_error {
                invalidate_ledger = true;
            }
            if let Some(fp) = out.new_events_fingerprint {
                cycle_state.last_jsonl_fp = Some(fp);
            }
        }
        if invalidate_ledger {
            cycle_state.rw_ledger.invalidate();
        } else {
            cycle_state.rw_ledger.record_writes(writes);
            cycle_state.rw_ledger.maybe_checkpoint_passive(now_inst);
        }
    }

    if is_cancelled(stop_flag) {
        return;
    }

    let enabled_sig: Vec<PlanPollSig> = cfg
        .settings
        .accounts
        .iter()
        .filter(|a| a.enabled)
        .map(|a| {
            let base_url = a
                .extra
                .get("base_url")
                .and_then(serde_json::Value::as_str)
                .map(str::trim)
                .unwrap_or("")
                .to_string();
            (
                a.account_id.clone(),
                a.provider.clone(),
                a.region.clone(),
                a.plan_scope.trim().to_string(),
                base_url,
            )
        })
        .collect();
    let do_plan_poll = allow_live_credentials
        && !cfg.settings.accounts.is_empty()
        && should_poll_plans(
            force_plan_poll,
            now_inst,
            cycle_state.next_plan_poll_at,
            &cycle_state.cached_plan_sig,
            &enabled_sig,
        );
    let agy_ids: HashSet<&str> = cfg
        .settings
        .accounts
        .iter()
        .filter(|a| a.enabled && a.provider == "antigravity")
        .map(|a| a.account_id.as_str())
        .collect();
    let has_stale_agy = allow_live_credentials
        && !agy_ids.is_empty()
        && cycle_state
            .cached_plan_accounts
            .as_ref()
            .is_some_and(|accs| {
                accs.iter()
                    .any(|a| a.is_stale && agy_ids.contains(a.id.as_str()))
            });
    let need_agy_spi = (do_plan_poll && !agy_ids.is_empty()) || has_stale_agy;
    let mut combined_targets: HashSet<String> = if agents_file.agents.enabled {
        build_candidate_exes(&agents_file.agents)
    } else {
        HashSet::new()
    };
    if need_agy_spi {
        for exe in ANTIGRAVITY_EXES {
            combined_targets.insert((*exe).to_string());
        }
    }
    let spi_rows = if combined_targets.is_empty() {
        cycle_state.last_good_spi_rows.clear();
        Vec::new()
    } else {
        match spi.poll_rows(&combined_targets, Some(std::process::id())) {
            Ok(rows) => {
                cycle_state.last_good_spi_rows = rows.clone();
                rows
            }
            Err(err) => {
                log_warn_display(
                    "collector",
                    "spi.poll failed; retaining previous snapshot",
                    &err,
                );
                cycle_state.last_good_spi_rows.clone()
            }
        }
    };
    let cur_agy_alive = need_agy_spi && has_live_antigravity_process(&spi_rows);

    if is_cancelled(stop_flag) {
        return;
    }
    let mut base =
        (*load_live_view_state_with_agents(data_dir, system_is_dark, &agents_file)).clone();
    let threshold = f64::from(cfg.settings.alert.threshold_percent);
    if !cfg.settings.accounts.is_empty() {
        if do_plan_poll {
            let vault = CredentialVault::new(secret_backend);
            let load_cred = |provider: &str, account_id: &str| {
                vault
                    .load_plan_credentials(provider, Some(account_id))
                    .ok()
                    .flatten()
                    .and_then(|c| {
                        crate::providers::models::Credentials::new(
                            &c.access_key_id,
                            &c.secret_access_key,
                        )
                        .ok()
                    })
            };
            let mut polled_accounts = Vec::new();
            for acc in cfg.settings.accounts.iter().filter(|a| a.enabled) {
                if is_cancelled(stop_flag) {
                    return;
                }
                let transport = default_transport();
                let local_cache = cycle_state
                    .local_provider_caches
                    .entry(acc.account_id.clone())
                    .or_default();
                polled_accounts.push(poll_plan_account_full(
                    data_dir,
                    acc,
                    threshold,
                    transport,
                    &load_cred,
                    Some(&spi_rows),
                    Some(local_cache),
                    stop_flag,
                    now,
                ));
            }
            let any_fresh_success = polled_accounts
                .iter()
                .any(|a| !a.is_stale && a.last_error.is_none() && !a.windows.is_empty());
            cycle_state.cached_plan_accounts = Some(polled_accounts.clone());
            if any_fresh_success {
                let updated_label = now
                    .with_timezone(&chrono::Local)
                    .format("%H:%M")
                    .to_string();
                cycle_state.cached_plan_updated_label = Some(updated_label.clone());
                base.updated_label = updated_label;
            } else if let Some(ref lbl) = cycle_state.cached_plan_updated_label {
                base.updated_label = lbl.clone();
            }
            cycle_state.cached_plan_sig = enabled_sig;
            cycle_state.next_plan_poll_at =
                Some(now_inst + plan_poll_interval(cfg.settings.refresh_minutes));
            base.accounts = polled_accounts;
        } else if let Some(cached) = cycle_state.cached_plan_accounts.as_mut() {
            if allow_live_credentials
                && !is_cancelled(stop_flag)
                && should_trigger_agy_early_refresh(
                    has_stale_agy,
                    cycle_state.prev_agy_alive,
                    cur_agy_alive,
                    now_inst,
                    cycle_state.last_agy_early_refresh_at,
                )
            {
                let prev_next = cycle_state.next_plan_poll_at;
                cycle_state.last_agy_early_refresh_at = Some(now_inst);
                cycle_state.next_plan_poll_at = Some(now_inst);
                let mut any_fresh = false;
                for acc in cfg
                    .settings
                    .accounts
                    .iter()
                    .filter(|a| a.enabled && a.provider == "antigravity")
                {
                    if is_cancelled(stop_flag) {
                        return;
                    }
                    let cache = cycle_state
                        .local_provider_caches
                        .entry(acc.account_id.clone())
                        .or_default();
                    let scope = if acc.plan_scope.trim().is_empty() {
                        "all"
                    } else {
                        acc.plan_scope.trim()
                    };
                    if let Ok(snap) = query_antigravity_tier1_only(
                        default_transport(),
                        &spi_rows,
                        scope,
                        Some(cache),
                        now,
                    ) {
                        let hash = quota_account_hash(&acc.provider, None);
                        persist_snapshot_and_history(data_dir, acc, hash.as_deref(), &snap);
                        let (name, brand_id) = resolve_account_display(acc);
                        let mut view = snapshot_to_plan_view(
                            &acc.account_id,
                            &name,
                            &brand_id,
                            &snap,
                            threshold,
                            now,
                        );
                        apply_plan_tier_override(&mut view, acc);
                        if let Some(slot) = cached.iter_mut().find(|x| x.id == acc.account_id) {
                            *slot = view;
                        } else {
                            cached.push(view);
                        }
                        any_fresh = true;
                    }
                }
                if any_fresh {
                    let lbl = now
                        .with_timezone(&chrono::Local)
                        .format("%H:%M")
                        .to_string();
                    cycle_state.cached_plan_updated_label = Some(lbl);
                }
                cycle_state.next_plan_poll_at = Some(prev_next.unwrap_or_else(|| {
                    now_inst + plan_poll_interval(cfg.settings.refresh_minutes)
                }));
            }
            for slot in cached.iter_mut().filter(|a| a.is_stale) {
                if let Some(acc) = cfg
                    .settings
                    .accounts
                    .iter()
                    .find(|a| a.enabled && a.account_id == slot.id)
                {
                    let fallback_hash = quota_account_hash(&acc.provider, None);
                    let hash_ref = cycle_state
                        .cached_account_hashes
                        .get(&acc.account_id)
                        .map(String::as_str)
                        .or(fallback_hash.as_deref());
                    let (name, brand_id) = resolve_account_display(acc);
                    if let Some(mut refreshed) = load_cached_snapshot_at(
                        data_dir, acc, hash_ref, &name, &brand_id, threshold, now, None,
                    ) {
                        if slot.stale_hint.is_some() {
                            refreshed.stale_hint = slot.stale_hint.clone();
                        }
                        *slot = refreshed;
                    }
                }
            }
            base.accounts = cached.clone();
            if let Some(ref lbl) = cycle_state.cached_plan_updated_label {
                base.updated_label = lbl.clone();
            }
        }
    }
    if need_agy_spi {
        cycle_state.prev_agy_alive = cur_agy_alive;
    }

    if is_cancelled(stop_flag) {
        return;
    }
    let agent_bundle = sync_and_collect_agents(
        data_dir,
        &agents_file.agents,
        &spi_rows,
        &mut cycle_state.orca_cache,
        &mut cycle_state.agent_signals,
        &mut base,
        now,
    );

    if is_cancelled(stop_flag) {
        return;
    }
    let retention_days = crate::runtime::collector_retention::load_retention_days(data_dir);
    let _ = crate::runtime::collector_retention::prune_history_by_retention(
        data_dir,
        retention_days,
        now,
    );
    let mut account_hashes = cycle_state.cached_account_hashes.clone();
    if allow_live_credentials {
        account_hashes.clear();
        let vault = CredentialVault::new(secret_backend);
        for acc in cfg.settings.accounts.iter().filter(|a| a.enabled) {
            if is_cancelled(stop_flag) {
                return;
            }
            let creds = vault
                .load_plan_credentials(&acc.provider, Some(&acc.account_id))
                .ok()
                .flatten()
                .and_then(|c| {
                    crate::providers::models::Credentials::new(
                        &c.access_key_id,
                        &c.secret_access_key,
                    )
                    .ok()
                });
            if let Some(h) = crate::runtime::collector_history_io::quota_account_hash(
                &acc.provider,
                creds.as_ref(),
            ) {
                account_hashes.insert(acc.account_id.clone(), h);
            }
        }
        cycle_state.cached_account_hashes = account_hashes.clone();
    }
    if let Some(ref sel) = cycle_state.selected_history_account {
        let still_enabled = cfg
            .settings
            .accounts
            .iter()
            .any(|a| a.enabled && a.account_id == *sel);
        if !still_enabled {
            cycle_state.selected_history_account = None;
        }
    }
    let preserved_ui_prefs = base
        .m3
        .as_ref()
        .map(|m| m.dashboard.ui_prefs)
        .unwrap_or_default();
    let mut m3 = M3ViewData {
        agent_groups: agent_bundle.overview_groups,
        island_group_keys: agent_bundle.island_group_keys,
        agent_summary_text: agent_bundle.summary_pill_text,
        agent_summary_tone: agent_bundle.summary_pill_tone,
        history: load_plan_history_for_account(
            data_dir,
            &cfg,
            &account_hashes,
            cycle_state.selected_history_account.as_deref(),
        ),
        ..M3ViewData::default()
    };
    if is_cancelled(stop_flag) {
        return;
    }
    let mut metered_alerts = Vec::new();
    let metered_balances = if !metered_prefs.accounts.is_empty() {
        if allow_live_credentials {
            let transport = default_transport();
            let fetched =
                fetch_metered_balances_with_vault(&metered_prefs, secret_backend, &transport, now);
            cycle_state.cached_metered_balances = fetched.clone();
            fetched
        } else {
            cycle_state.cached_metered_balances.clone()
        }
    } else {
        cycle_state.cached_metered_balances.clear();
        std::collections::HashMap::new()
    };
    if is_cancelled(stop_flag) {
        return;
    }
    if let Some(agg) = load_metered_aggregates_cached(
        data_dir,
        &metered_prefs,
        &metered_balances,
        now,
        &mut cycle_state.agg_cache,
    ) {
        base.metered = agg.summary;
        m3.metered_models = agg.models;
        m3.token_stats = agg.token_stats;
        m3.history.metered_points = agg.metered_points;
        m3.history.metered_points_by_account = agg.metered_points_by_account;
        m3.history.metered_account_options = agg.metered_account_options;
        m3.history.currency_symbol = base.metered.currency_symbol.clone();
        m3.dashboard = agg.dashboard;
        if metered_prefs.alert_enabled {
            metered_alerts = evaluator.evaluate_metered(&agg.budget_inputs, now);
        }
    }

    m3.dashboard.ui_prefs = preserved_ui_prefs;
    m3.dashboard
        .populate_hero_runtime(&base.accounts, &m3.agent_groups, &base.agents);
    if let Some(ref err) = last_proxy_error {
        m3.proxy_error = Some(err.clone());
    }
    base.m3 = Some(Arc::new(m3));

    if is_cancelled(stop_flag) {
        return;
    }
    let policy = AlertPolicy {
        quota_enabled: cfg.settings.alert.enabled,
        notify_on_reset: cfg.settings.alert.notify_on_reset,
        agent_enabled: agents_file.agents.enabled,
        notify_on_complete: agents_file.agents.notify_on_complete,
        notify_on_approval: agents_file.agents.notify_on_approval,
        notify_subagent_complete: agents_file.agents.notify_on_subagent_complete,
        agent_cooldown_secs: u64::from(agents_file.agents.notify_cooldown_seconds),
    };
    let disabled_quota = disabled_quota_account_ids(&cfg);
    let mut fired =
        evaluator.evaluate_view_state_with_disabled(&base, policy, &disabled_quota, now);
    fired.extend(metered_alerts);
    alerts.push_all(fired);

    mailbox.publish(Arc::new(base));
    (wake_sink)();
}
