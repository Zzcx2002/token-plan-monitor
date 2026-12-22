"""Pure state-reconciliation and official-bill merge helpers for MeteredMonitor."""
from __future__ import annotations

import inspect
import logging
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

from ..core.models import PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, Credentials, QueryError
from ..core.plan_profiles import split_target_id
from .alerts import MeteredAlertEvent, evaluate_metered_alerts
from .log_sources import LOCAL_LOG_ACCOUNT_IDS, LOG_SOURCES
from .models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE,
    METERED_RETENTION_DAYS,
    DailyCostBucket,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    MeteredViewState,
    OfficialDailyBill,
)
from .providers import MeteredProviderSpec, get_metered_provider
from .reconcile_cache import ReconcileCache
from .reconciler import (
    DEDUP_WINDOW_SECONDS,
    REQUEST_ID_DEDUP_WINDOW_SECONDS,
    billing_tz_for_provider,
    build_view_state,
    deduplicate_events,
)
from .token_stats import build_token_island_summary

logger = logging.getLogger(__name__)


def merge_incremental_events(
    base: tuple[MeteredLedgerEvent, ...],
    pending: Sequence[MeteredLedgerEvent],
    *,
    retention_cutoff: datetime,
    has_rank_upgrade: bool = False,
) -> tuple[tuple[MeteredLedgerEvent, ...], tuple[MeteredLedgerEvent, ...]]:
    """Incrementally prune expired head events and merge new events without O(N) re-sort."""
    if base and base[0].timestamp < retention_cutoff:
        cutoff_idx = bisect_left(base, retention_cutoff, key=lambda e: e.timestamp)
        dropped = base[:cutoff_idx]
        live_base = base[cutoff_idx:]
    else:
        dropped = ()
        live_base = base

    if not pending:
        return live_base, dropped

    expired_pending: list[MeteredLedgerEvent] = []
    live_pending: list[MeteredLedgerEvent] = []
    for ev in pending:
        if ev.timestamp < retention_cutoff:
            expired_pending.append(ev)
        else:
            live_pending.append(ev)
    if expired_pending:
        dropped = (*dropped, *expired_pending)
    if not live_pending:
        return live_base, dropped

    if not live_base:
        return deduplicate_events(live_pending), dropped

    min_ts = min(e.timestamp for e in live_pending)
    max_ts = max(e.timestamp for e in live_pending)
    window_sec = (
        REQUEST_ID_DEDUP_WINDOW_SECONDS
        if any(e.request_id for e in live_pending)
        else DEDUP_WINDOW_SECONDS
    )
    window = timedelta(seconds=window_sec)
    lo = bisect_left(live_base, min_ts - window, key=lambda e: e.timestamp)
    hi = bisect_right(live_base, max_ts + window, key=lambda e: e.timestamp)
    if has_rank_upgrade:
        pending_ids = {e.event_id for e in live_pending}
        outer_matches: list[MeteredLedgerEvent] = []
        head_list: list[MeteredLedgerEvent] = []
        for e in live_base[:lo]:
            if e.event_id in pending_ids:
                outer_matches.append(e)
            else:
                head_list.append(e)
        tail_list: list[MeteredLedgerEvent] = []
        for e in live_base[hi:]:
            if e.event_id in pending_ids:
                outer_matches.append(e)
            else:
                tail_list.append(e)
        mid = deduplicate_events((*live_base[lo:hi], *outer_matches, *live_pending))
        if outer_matches and (
            (head_list and mid and mid[0].timestamp < head_list[-1].timestamp)
            or (tail_list and mid and mid[-1].timestamp > tail_list[0].timestamp)
        ):
            return deduplicate_events((*head_list, *mid, *tail_list)), dropped
        return (*head_list, *mid, *tail_list), dropped
    mid = deduplicate_events((*live_base[lo:hi], *live_pending))
    return live_base[:lo] + mid + live_base[hi:], dropped


def _group_events_by_account(
    events: Sequence[MeteredLedgerEvent],
) -> dict[str, tuple[MeteredLedgerEvent, ...]]:
    grouped: dict[str, list[MeteredLedgerEvent]] = defaultdict(list)
    for ev in events:
        grouped[ev.account_id].append(ev)
    return {aid: tuple(evs) for aid, evs in grouped.items()}


def _update_events_by_account(
    prev_by_account: Mapping[str, tuple[MeteredLedgerEvent, ...]] | None,
    *,
    base: tuple[MeteredLedgerEvent, ...],
    pending: Sequence[MeteredLedgerEvent],
    merged: tuple[MeteredLedgerEvent, ...],
    dropped: tuple[MeteredLedgerEvent, ...],
    retention_cutoff: datetime,
    has_rank_upgrade: bool,
) -> dict[str, tuple[MeteredLedgerEvent, ...]] | None:
    """Update per-account event tuples in O(1) for unchanged accounts."""
    if prev_by_account is None:
        return None
    if not pending and not dropped:
        if not merged:
            return {}
        if prev_by_account and sum(len(v) for v in prev_by_account.values()) == len(merged):
            return dict(prev_by_account)
        return _group_events_by_account(merged)
    if (not prev_by_account and base) or has_rank_upgrade:
        fresh = _group_events_by_account(merged)
        return {
            aid: (prev_by_account[aid] if aid in prev_by_account and prev_by_account[aid] == evs else evs)
            for aid, evs in fresh.items()
        }

    affected: set[str] = {ev.account_id for ev in dropped}
    live_pending: list[MeteredLedgerEvent] = []
    for ev in pending:
        affected.add(ev.account_id)
        if ev.timestamp >= retention_cutoff:
            live_pending.append(ev)

    if live_pending and base:
        if base[0].timestamp < retention_cutoff:
            cutoff_idx = bisect_left(base, retention_cutoff, key=lambda e: e.timestamp)
            live_base = base[cutoff_idx:]
        else:
            live_base = base
        if live_base:
            min_ts = min(e.timestamp for e in live_pending)
            max_ts = max(e.timestamp for e in live_pending)
            window_sec = (
                REQUEST_ID_DEDUP_WINDOW_SECONDS
                if any(e.request_id for e in live_pending)
                else DEDUP_WINDOW_SECONDS
            )
            window = timedelta(seconds=window_sec)
            lo = bisect_left(live_base, min_ts - window, key=lambda e: e.timestamp)
            hi = bisect_right(live_base, max_ts + window, key=lambda e: e.timestamp)
            for ev in live_base[lo:hi]:
                affected.add(ev.account_id)

    next_map = dict(prev_by_account)
    if not affected:
        return next_map
    if not dropped and base and live_pending and base[0].timestamp >= retention_cutoff:
        mid_end = len(merged) - (len(live_base) - hi)
        mid_by_aid: dict[str, list[MeteredLedgerEvent]] = {aid: [] for aid in affected}
        for ev in merged[lo:mid_end]:
            bucket = mid_by_aid.get(ev.account_id)
            if bucket is not None:
                bucket.append(ev)
        win_lo, win_hi = min_ts - window, max_ts + window
        for aid, mid_list in mid_by_aid.items():
            prev_tup = prev_by_account.get(aid, ())
            p_lo = bisect_left(prev_tup, win_lo, key=lambda e: e.timestamp)
            p_hi = bisect_right(prev_tup, win_hi, key=lambda e: e.timestamp)
            new_tup = prev_tup[:p_lo] + tuple(mid_list) + prev_tup[p_hi:]
            if not new_tup:
                next_map.pop(aid, None)
            else:
                next_map[aid] = prev_tup if (prev_tup == new_tup) else new_tup
        return next_map
    rebuilt: dict[str, list[MeteredLedgerEvent]] = {aid: [] for aid in affected}
    for ev in merged:
        bucket = rebuilt.get(ev.account_id)
        if bucket is not None:
            bucket.append(ev)
    for aid, ev_list in rebuilt.items():
        if not ev_list:
            next_map.pop(aid, None)
        else:
            new_tup = tuple(ev_list)
            old_tup = prev_by_account.get(aid)
            next_map[aid] = old_tup if (old_tup is not None and old_tup == new_tup) else new_tup
    return next_map


def run_incremental_rebuild(
    *,
    now_dt: datetime,
    snap: dict[str, Any],
    evaluate_alerts: bool,
    reconcile_cache: ReconcileCache | None = None,
    prior_bucket_cache: dict[str, tuple[tuple[Any, ...], tuple[DailyCostBucket, ...]]] | None = None,
    session_started_at: datetime | None = None,
) -> tuple[
    tuple[MeteredLedgerEvent, ...],
    MeteredViewState,
    list[MeteredAlertEvent],
    dict[tuple[str, str], str],
    dict[str, datetime],
    tuple[MeteredLedgerEvent, ...],
    dict[str, tuple[tuple[Any, ...], tuple[DailyCostBucket, ...]]],
]:
    """Merge incremental events and compute rebuilt state in one pass."""
    cutoff = now_dt - timedelta(days=METERED_RETENTION_DAYS)
    merged, dropped = merge_incremental_events(
        snap["events"],
        snap["pending_events"],
        retention_cutoff=cutoff,
        has_rank_upgrade=snap["has_rank_upgrade"],
    )
    next_events_by_account = _update_events_by_account(
        snap.get("events_by_account"),
        base=snap["events"],
        pending=snap["pending_events"],
        merged=merged,
        dropped=dropped,
        retention_cutoff=cutoff,
        has_rank_upgrade=snap["has_rank_upgrade"],
    )
    if next_events_by_account is not None:
        snap["next_events_by_account"] = next_events_by_account
    working_cache = dict(prior_bucket_cache) if prior_bucket_cache is not None else {}
    if working_cache and (snap["pending_events"] or dropped):
        acct_providers = {a.account_id: a.provider for a in snap["prefs"].accounts}
        today_by_aid: dict[str, str] = {}

        def _is_prior(ev: MeteredLedgerEvent) -> bool:
            aid = ev.account_id
            btz = billing_tz_for_provider(acct_providers.get(aid, ev.provider))
            t_str = today_by_aid.get(aid)
            if t_str is None:
                t_str = now_dt.astimezone(btz).strftime("%Y-%m-%d")
                today_by_aid[aid] = t_str
            return ev.timestamp.astimezone(btz).strftime("%Y-%m-%d") < t_str

        has_prior_input = False
        for ev in (*snap["pending_events"], *dropped):
            if _is_prior(ev):
                has_prior_input = True
                working_cache.pop(ev.account_id, None)
                if ev.source == "local_proxy":
                    for log_aid in LOCAL_LOG_ACCOUNT_IDS:
                        working_cache.pop(log_aid, None)
        if working_cache:
            skip_prior_diff = False
            if not has_prior_input and not snap["has_rank_upgrade"]:
                live_pending = [ev for ev in snap["pending_events"] if ev.timestamp >= cutoff]
                if not live_pending:
                    skip_prior_diff = True
                else:
                    min_ts = min(e.timestamp for e in live_pending)
                    window_sec = (
                        REQUEST_ID_DEDUP_WINDOW_SECONDS
                        if any(e.request_id for e in live_pending)
                        else DEDUP_WINDOW_SECONDS
                    )
                    window_start = min_ts - timedelta(seconds=window_sec)
                    skip_prior_diff = True
                    for aid, (cache_key, _buckets) in working_cache.items():
                        prov = acct_providers.get(
                            aid,
                            cache_key[0]
                            if isinstance(cache_key, tuple) and cache_key
                            else METERED_PROVIDER_OPENAI_COMPAT,
                        )
                        btz = billing_tz_for_provider(prov)
                        today_start = now_dt.astimezone(btz).replace(
                            hour=0, minute=0, second=0, microsecond=0,
                        )
                        if window_start.astimezone(btz) < today_start:
                            skip_prior_diff = False
                            break
            if not skip_prior_diff:
                before_prior: dict[str, list[MeteredLedgerEvent]] = {aid: [] for aid in working_cache}
                after_prior: dict[str, list[MeteredLedgerEvent]] = {aid: [] for aid in working_cache}
                for ev in snap["events"]:
                    if ev.account_id in before_prior and _is_prior(ev):
                        before_prior[ev.account_id].append(ev)
                for ev in merged:
                    if ev.account_id in after_prior and _is_prior(ev):
                        after_prior[ev.account_id].append(ev)
                for aid, prev_evs in before_prior.items():
                    if prev_evs != after_prior[aid]:
                        working_cache.pop(aid, None)
    deduped, new_state, alerts, next_armed, next_cd = compute_rebuilt_state(
        now_dt=now_dt,
        prefs=snap["prefs"],
        events=merged,
        bills_by_id=snap["bills_by_id"],
        balances_by_id=snap["balances_by_id"],
        errors_by_id=snap["errors_by_id"],
        last_sync_by_id=snap["last_sync_by_id"],
        truncated_by_id=snap["truncated_by_id"],
        armed_alerts=snap["armed_alerts"],
        spike_cooldowns=snap["spike_cooldowns"],
        proxy_running=snap["proxy_running"],
        proxy_port=snap["proxy_port"],
        proxy_error=snap["proxy_error"],
        proxy_token=snap.get("proxy_token"),
        is_refreshing=snap["is_refreshing"],
        revision=snap["next_rev"],
        evaluate_alerts=evaluate_alerts,
        already_deduped=True,
        reconcile_cache=reconcile_cache,
        prior_bucket_cache=working_cache,
        events_by_account=next_events_by_account,
        session_started_at=session_started_at,
    )
    return deduped, new_state, alerts, next_armed, next_cd, dropped, working_cache


def compute_rebuilt_state(
    *,
    now_dt: datetime,
    prefs: MeteredPreferences,
    events: Sequence[MeteredLedgerEvent],
    bills_by_id: dict[str, list[OfficialDailyBill]],
    balances_by_id: dict[str, MeteredBalance | None],
    errors_by_id: dict[str, tuple[str | None, str | None]],
    last_sync_by_id: dict[str, datetime],
    truncated_by_id: dict[str, bool],
    armed_alerts: dict[tuple[str, str], str],
    spike_cooldowns: dict[str, datetime],
    proxy_running: bool,
    proxy_port: int,
    proxy_error: str | None,
    proxy_token: str | None = None,
    is_refreshing: bool = False,
    revision: int,
    evaluate_alerts: bool,
    already_deduped: bool = False,
    reconcile_cache: ReconcileCache | None = None,
    prior_bucket_cache: dict[str, tuple[tuple[Any, ...], tuple[DailyCostBucket, ...]]] | None = None,
    events_by_account: Mapping[str, tuple[MeteredLedgerEvent, ...]] | None = None,
    session_started_at: datetime | None = None,
) -> tuple[
    tuple[MeteredLedgerEvent, ...],
    MeteredViewState,
    list[MeteredAlertEvent],
    dict[tuple[str, str], str],
    dict[str, datetime],
]:
    if already_deduped:
        deduped = tuple(events)
    else:
        retention_cutoff = now_dt - timedelta(days=METERED_RETENTION_DAYS)
        pruned_events = [e for e in events if e.timestamp >= retention_cutoff]
        deduped = deduplicate_events(pruned_events)
    cache = reconcile_cache if reconcile_cache is not None else ReconcileCache()
    by_account: Mapping[str, Sequence[MeteredLedgerEvent]] = (
        events_by_account if events_by_account is not None else _group_events_by_account(deduped)
    )

    account_states: list[MeteredAccountState] = []
    all_bills: list[OfficialDailyBill] = []
    configured_ids = {a.account_id for a in prefs.accounts}

    def _reconcile_with_prior_cache(
        cfg: MeteredAccountConfig,
        *,
        bal: MeteredBalance | None,
        bills: Sequence[OfficialDailyBill],
        acct_events: Sequence[MeteredLedgerEvent],
        status: str,
        last_synced_at: datetime | None,
        error: str | None = None,
        error_category: str | None = None,
        bills_truncated: bool = False,
    ) -> MeteredAccountState:
        btz = billing_tz_for_provider(cfg.provider)
        today_str = now_dt.astimezone(btz).strftime("%Y-%m-%d")
        cache_key = (cfg.provider, today_str)
        cached_entry = prior_bucket_cache.get(cfg.account_id) if prior_bucket_cache is not None else None
        cached_prior = cached_entry[1] if (cached_entry is not None and cached_entry[0] == cache_key) else None
        acct_state = cache.reconcile(
            cfg,
            balance=bal,
            bills=bills,
            events=acct_events,
            status=status,
            last_synced_at=last_synced_at,
            error=error,
            error_category=error_category,
            bills_truncated=bills_truncated,
            already_deduped=True,
            cached_prior_buckets=cached_prior,
            now=now_dt,
        )
        if prior_bucket_cache is not None and cached_prior is None:
            prior_bucket_cache[cfg.account_id] = (
                cache_key,
                tuple(b for b in acct_state.daily_buckets if b.date < today_str),
            )
        return acct_state

    for acct in prefs.accounts:
        bills = bills_by_id.get(acct.account_id, [])
        all_bills.extend(bills)
        bal = balances_by_id.get(acct.account_id)
        err_msg, err_cat = errors_by_id.get(acct.account_id, (None, None))
        synced_at = last_sync_by_id.get(acct.account_id)
        acct_events = by_account.get(acct.account_id, ())

        if not acct.enabled:
            st = "disabled"
        elif err_msg is not None:
            st = "stale" if (bal is not None or bills) else (
                "unconfigured" if err_cat == "configuration" else "error"
            )
        elif bal is not None or bills or acct_events:
            st = "ok"
        else:
            st = "empty"

        account_states.append(
            _reconcile_with_prior_cache(
                acct,
                bal=bal,
                bills=bills,
                acct_events=acct_events,
                status=st,
                last_synced_at=synced_at,
                error=err_msg,
                error_category=err_cat,
                bills_truncated=truncated_by_id.get(acct.account_id, False),
            )
        )

    if prefs.log_reader.enabled:
        for spec in LOG_SOURCES:
            log_id = spec.account_id
            if log_id in configured_ids:
                continue
            acct_events = by_account.get(log_id, ())
            if acct_events:
                synth_cfg = MeteredAccountConfig(
                    account_id=log_id,
                    provider=METERED_PROVIDER_OPENAI_COMPAT,
                    label=spec.synthetic_account_label,
                    currency="USD",
                )
                account_states.append(
                    _reconcile_with_prior_cache(
                        synth_cfg,
                        bal=None,
                        bills=(),
                        acct_events=acct_events,
                        status="ok",
                        last_synced_at=acct_events[-1].timestamp,
                    )
                )

    enabled_aids = {a.config.account_id for a in account_states if a.config.enabled}
    disabled_aids = {a.config.account_id for a in account_states if not a.config.enabled}
    allowed_ev_aids = enabled_aids | ((LOCAL_LOG_ACCOUNT_IDS - disabled_aids) if prefs.log_reader.enabled else set())
    all_events_enabled = not disabled_aids and set(by_account).issubset(allowed_ev_aids)
    new_state = build_view_state(
        account_states, events=deduped, bills=all_bills, fx_config=prefs.fx,
        proxy_running=proxy_running, proxy_port=proxy_port, proxy_error=proxy_error,
        proxy_token=proxy_token, log_reader_active=prefs.log_reader.enabled,
        is_refreshing=is_refreshing, revision=revision, already_deduped=True,
        all_events_enabled=all_events_enabled, reconciled_from_inputs=True, now=now_dt,
    )
    new_state = replace(
        new_state,
        island_summary=build_token_island_summary(new_state, now=now_dt, session_started_at=session_started_at),
    )

    if not evaluate_alerts:
        return deduped, new_state, [], dict(armed_alerts), dict(spike_cooldowns)
    alerts, next_armed, next_cd = evaluate_metered_alerts(
        account_states, deduped, armed_alerts, spike_cooldowns, now=now_dt, enabled=prefs.alert_enabled,
    )
    return deduped, new_state, alerts, next_armed, next_cd


def merge_official_bills(
    existing: Iterable[OfficialDailyBill],
    fetched: Iterable[OfficialDailyBill],
    start_d: date,
    end_d: date,
    cutoff_d: date,
) -> list[OfficialDailyBill]:
    """Preserve prior-month cached bills within retention window while replacing [start_d, end_d]."""
    start_s = start_d.isoformat()
    end_s = end_d.isoformat()
    cutoff_s = cutoff_d.isoformat()
    existing_list = list(existing)
    fetched_list = list(fetched)
    kept = [
        b for b in existing_list
        if b.date >= cutoff_s and (b.date < start_s or b.date > end_s)
    ]
    # An empty upstream response must not erase cached bills for the requested
    # window (that would silently downgrade the UI to estimates); keep them.
    # The retention cutoff applies here too, even though today's callers always
    # pass start_d >= cutoff_d — a future caller must not resurrect stale bills
    # by widening the range past the cutoff.
    source = fetched_list or [
        b for b in existing_list if max(start_s, cutoff_s) <= b.date <= end_s
    ]
    merged = [*kept, *source]
    merged.sort(key=lambda b: (b.date, b.model, b.currency))
    return merged


def compute_account_poll_start(
    *,
    billing_today: date,
    is_manual_full: bool,
    last_sync_dt: datetime | None,
    has_cached_bills: bool,
    existing_dates: set[str],
    billing_tz: Any,
) -> date:
    """Compute the inclusive start date for polling an account's official bills."""
    month_start = date(billing_today.year, billing_today.month, 1)
    if is_manual_full or last_sync_dt is None or not has_cached_bills:
        start_d = month_start
        if billing_today.day <= 3:
            yesterday_str = (billing_today - timedelta(days=1)).isoformat()
            prev_month_end_str = (month_start - timedelta(days=1)).isoformat()
            if yesterday_str not in existing_dates or prev_month_end_str not in existing_dates:
                start_d = billing_today - timedelta(days=7)
        return start_d
    last_sync_date = (
        last_sync_dt.astimezone(billing_tz) if billing_tz else last_sync_dt.astimezone()
    ).date()
    return max(
        month_start,
        min(billing_today - timedelta(days=2), last_sync_date - timedelta(days=1)),
    )


def resolve_account_secrets(
    storage: Any,
    config: MeteredAccountConfig,
    *,
    override_key: str | None = None,
    override_creds: Credentials | None = None,
) -> tuple[str | None, Credentials | None]:
    """Resolve API key or AK/SK credentials for a metered account from storage."""
    spec = get_metered_provider(config.provider)
    if spec.auth_kind == "ak_sk":
        if override_creds is not None:
            return None, override_creds
        if config.reuse_plan_credentials:
            plan_provider = (
                PROVIDER_VOLCENGINE
                if config.provider == METERED_PROVIDER_VOLCENGINE
                else PROVIDER_BAILIAN
            )
            settings = storage.load_settings()
            creds: Credentials | None = None
            if settings.accounts:
                active_acct_id, _ = split_target_id(settings.active_target_id)
                candidates = [
                    acct for acct in settings.effective_accounts()
                    if acct.enabled and acct.provider == plan_provider
                ]
                candidates.sort(key=lambda a: a.account_id != active_acct_id)
                for acct in candidates:
                    creds = storage.load_credentials(
                        plan_provider, account_id=acct.account_id
                    )
                    if creds is not None:
                        break
            else:
                creds = storage.load_credentials(plan_provider)
            if creds is not None:
                return None, creds
        ak = storage.load_metered_secret(config.account_id, "access_key_id")
        sk = storage.load_metered_secret(config.account_id, "secret_access_key")
        if ak and sk:
            return None, Credentials(ak, sk)
        return None, None
    key = (
        override_key
        if override_key is not None
        else storage.load_metered_secret(config.account_id, "api_key")
    )
    return key, None


def client_accepts_respect_env_proxy(client_factory: Callable[..., Any]) -> bool:
    """Return True if ``client_factory`` accepts ``respect_env_proxy`` or ``**kwargs``."""
    try:
        params = inspect.signature(client_factory).parameters
    except (TypeError, ValueError):
        return False
    return "respect_env_proxy" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def poll_account_client(
    *,
    acct: MeteredAccountConfig,
    spec: MeteredProviderSpec,
    api_key: str | None,
    creds: Credentials | None,
    client_factory: Callable[..., Any],
    clock: Callable[[], datetime],
    start_d: date,
    billing_today: date,
    error_details: dict[str, Any] | None = None,
    respect_env_proxy: bool = False,
) -> tuple[MeteredBalance | None, list[OfficialDailyBill] | None, bool, str | None, str | None]:
    """Fetch balance and daily bills in isolated try/except blocks so bill failure preserves balance.

    ``error_details`` is an optional out-sink: when the recorded error came from
    a ``QueryError``, ``"retry_after"`` receives its provider-supplied hint so
    the caller can honour it without changing this function's return arity.
    """
    balance: MeteredBalance | None = None
    bills: list[OfficialDailyBill] | None = None
    truncated = False
    err_msg: str | None = None
    err_cat: str | None = None

    factory_kwargs: dict[str, Any] = {
        "api_key": api_key,
        "credentials": creds,
        "clock": clock,
    }
    if client_accepts_respect_env_proxy(client_factory):
        factory_kwargs["respect_env_proxy"] = respect_env_proxy
    client = client_factory(acct, **factory_kwargs)
    try:
        if spec.supports_balance or acct.provider == METERED_PROVIDER_OPENAI_COMPAT:
            try:
                balance = client.fetch_balance()
            except QueryError as exc:
                err_msg, err_cat = exc.message, exc.category
                if error_details is not None:
                    error_details["retry_after"] = exc.retry_after
            except Exception as exc:
                logger.exception("Unexpected error fetching balance for %s", acct.account_id)
                err_msg, err_cat = str(exc) or "未知错误", "provider"

        if spec.supports_daily_bill:
            try:
                bills = list(client.fetch_daily_bills(start_d, billing_today))
                truncated = bool(getattr(client, "last_bills_truncated", False))
            except QueryError as exc:
                if err_msg is None:
                    err_msg, err_cat = exc.message, exc.category
                    if error_details is not None:
                        error_details["retry_after"] = exc.retry_after
            except Exception as exc:
                logger.exception("Unexpected error fetching bills for %s", acct.account_id)
                if err_msg is None:
                    err_msg, err_cat = str(exc) or "未知错误", "provider"
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()

    return balance, bills, truncated, err_msg, err_cat
