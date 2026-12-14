"""Wave 3A regression and performance tests: history, two-plan partial failure, metered batch/incremental."""

from __future__ import annotations

import logging
import queue
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from token_plan_monitor.core.history import (
    HistoryEntry,
    QuotaSource,
    account_fingerprint,
    prune,
)
from token_plan_monitor.core.models import (
    Credentials,
    NetworkError,
    ProviderError,
    QuotaWindow,
    Settings,
    TransientProviderError,
    UsageSnapshot,
)
from token_plan_monitor.core.plan_monitor_helper import (
    AccountSlot,
    PollJob,
    build_success_items,
    execute_poll_job,
)
from token_plan_monitor.core.plan_profiles import PlanAccountConfig
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    MeteredLedgerEvent,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.monitor import MeteredMonitor
from token_plan_monitor.metered.proxy import MeteredLocalProxy
from token_plan_monitor.metered.state_builder import (
    merge_incremental_events,
)
from token_plan_monitor.providers.http_common import (
    collect_partial_plan_errors,
    query_two_plans,
)


class _FakeKeyring:
    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self._data.get((service, key))

    def set_password(self, service: str, key: str, value: str) -> None:
        self._data[(service, key)] = value

    def delete_password(self, service: str, key: str) -> None:
        self._data.pop((service, key), None)


def _hist_entry(
    *,
    minutes: int = 0,
    percent: float = 20.0,
    account: str = "aaaaaaaaaaaa",
    plan_type: str = "token_plan",
    now: datetime | None = None,
) -> HistoryEntry:
    base = now or datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    ts = base + timedelta(minutes=minutes)
    return HistoryEntry(
        queried_at=ts,
        account=account,
        plan_type=plan_type,
        windows=(QuotaWindow(kind="five_hour", used_percent=percent, reset_at=base + timedelta(hours=5)),),
    )


def _snap(plan_type: str, used_percent: float = 25.0, minutes: int = 0) -> UsageSnapshot:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC) + timedelta(minutes=minutes)
    return UsageSnapshot(
        plan_type=plan_type,
        windows=(QuotaWindow(kind="five_hour", used_percent=used_percent, reset_at=now + timedelta(hours=5)),),
        queried_at=now,
    )


def _metered_event(
    event_id: str,
    ts: datetime,
    *,
    source: str = "local_proxy",
    model: str = "gpt-4o",
    in_tok: int = 100,
    out_tok: int = 50,
    account_id: str = "acct-1",
) -> MeteredLedgerEvent:
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id=account_id,
        provider="openai_compat",
        model=model,
        usage=TokenUsageBreakdown(input_tokens=in_tok, output_tokens=out_tok),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=Decimal("0"),
        currency="USD",
        pricing_rule_id="test",
        status_code=200,
        latency_ms=10,
        source=source,
    )


# ---------------------------------------------------------------------------
# 1. History: partitioned per-account prune, short-circuit, and slice cache
# ---------------------------------------------------------------------------


def test_prune_enforces_max_rows_per_account_without_evicting_other_accounts():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    acct_a = account_fingerprint("AKLT-high-churn")
    acct_b = account_fingerprint("AKLT-quiet")

    b_rows = [_hist_entry(minutes=i, percent=10.0 + i, account=acct_b, now=now - timedelta(hours=5)) for i in range(2)]
    a_rows = [_hist_entry(minutes=i, percent=20.0 + i, account=acct_a, now=now - timedelta(hours=4)) for i in range(5)]
    combined = b_rows + a_rows

    kept = prune(combined, now, max_rows=3)
    assert [e for e in kept if e.account == acct_b] == b_rows
    assert [e for e in kept if e.account == acct_a] == a_rows[-3:]


def test_append_history_batch_short_circuits_prune_when_noop(tmp_path: Path, monkeypatch):
    import token_plan_monitor.core.storage_history as sh_mod

    storage = Storage(tmp_path, _FakeKeyring())
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    e1 = _hist_entry(minutes=0, percent=10.0, now=now)
    storage.append_history_batch([e1], "volcengine")

    calls = 0
    orig_prune = sh_mod.prune

    def spy_prune(*args, **kwargs):
        nonlocal calls
        calls += 1
        return orig_prune(*args, **kwargs)

    monkeypatch.setattr(sh_mod, "prune", spy_prune)

    # Identical observation within min_gap_seconds -> to_write is empty and head not expired
    e_dup = _hist_entry(minutes=5, percent=10.0, now=now)
    rows = storage.append_history_batch([e_dup], "volcengine")
    assert rows == [e1]
    assert calls == 0


def test_history_account_slice_cache_reuses_tuple_across_polls(tmp_path: Path):
    storage = Storage(tmp_path, _FakeKeyring())
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    acct_a = account_fingerprint("AKLT-a")
    acct_b = account_fingerprint("AKLT-b")
    e_a = _hist_entry(minutes=0, percent=15.0, account=acct_a, now=now)
    e_b = _hist_entry(minutes=1, percent=25.0, account=acct_b, now=now)
    storage.append_history_batch([e_a, e_b], "volcengine")

    path = storage.history_path("volcengine")
    s1 = storage._load_cached_history(path, "volcengine", "cn-beijing", acct_a)
    s2 = storage._load_cached_history(path, "volcengine", "cn-beijing", acct_a)
    assert isinstance(s1, tuple)
    assert s1 is s2
    assert s1 == (e_a,)

    # Appending a new row bumps cache generation and invalidates the slice
    e_a2 = _hist_entry(minutes=20, percent=30.0, account=acct_a, now=now)
    storage.append_history_batch([e_a2], "volcengine")
    s3 = storage._load_cached_history(path, "volcengine", "cn-beijing", acct_a)
    assert s3 is not s1
    assert s3 == (e_a, e_a2)


# ---------------------------------------------------------------------------
# 2. Two-plan partial failure preservation
# ---------------------------------------------------------------------------


def test_query_two_plans_propagates_partial_error_on_either_plan():
    log = logging.getLogger("test_wave3_partial")
    snap1 = _snap("token_plan", 20.0)
    snap2 = _snap("coding_plan", 40.0)

    with collect_partial_plan_errors() as errs1:
        res1 = query_two_plans(
            lambda: (_ for _ in ()).throw(TransientProviderError("rate limited")),
            lambda: snap2,
            logger=log,
            provider_label="Bailian",
            plan1_label="Token Plan",
            plan2_label="Coding Plan",
            no_plan_message="none",
        )
    assert res1 == [snap2]
    assert len(errs1) == 1
    assert isinstance(errs1[0], TransientProviderError)

    with collect_partial_plan_errors() as errs2:
        res2 = query_two_plans(
            lambda: snap1,
            lambda: (_ for _ in ()).throw(NetworkError("timeout")),
            logger=log,
            provider_label="Bailian",
            plan1_label="Token Plan",
            plan2_label="Coding Plan",
            no_plan_message="none",
        )
    assert res2 == [snap1]
    assert len(errs2) == 1
    assert isinstance(errs2[0], NetworkError)


def test_execute_poll_job_preserves_stale_plan_on_partial_failure(tmp_path: Path):
    storage = Storage(tmp_path, _FakeKeyring())
    acct = PlanAccountConfig(
        account_id="acct1",
        provider="bailian",
        region="cn-beijing",
        label="Main",
        plan_scope="all",
    )
    creds = Credentials("ak", "sk")
    source = QuotaSource("bailian", "cn-beijing", account_fingerprint("ak"))
    prev_token = _snap("token_plan", 15.0, minutes=0)
    prev_coding = _snap("coding_plan", 30.0, minutes=0)
    storage.save_plan_snapshots([prev_token, prev_coding], source)

    fresh_coding = _snap("coding_plan", 35.0, minutes=10)

    class _PartialClient:
        def query_all(self, *, plan_scope: str = "all"):
            return query_two_plans(
                lambda: (_ for _ in ()).throw(ProviderError("upstream 502")),
                lambda: fresh_coding,
                logger=logging.getLogger("test_wave3"),
                provider_label="Bailian",
                plan1_label="Token Plan",
                plan2_label="Coding Plan",
                no_plan_message="none",
            )

    slot = AccountSlot(
        account=acct,
        credentials=creds,
        configured=True,
        source=source,
        items=[],
        history=(),
        unassigned_history=0,
        slot_revision=1,
    )
    job = PollJob(
        account=acct,
        credentials=creds,
        source=source,
        slot_revision=1,
        previous_by_plan={"token_plan": prev_token, "coding_plan": prev_coding},
        client_key=("acct1", "bailian", "cn-beijing", creds),
        reuse_client=_PartialClient(),
        settings=Settings(provider="bailian", region="cn-beijing"),
    )

    _, snapshots, error, cache_warning, trends_by_plan, history_rows = execute_poll_job(
        job,
        client_factory=lambda *_: _PartialClient(),
        lock=threading.RLock(),
        slots={"acct1": slot},
        clients={},
        storage=storage,
        commit_fn=lambda tmp, dst: tmp.replace(dst),
        trends_fn=lambda _h, _s: (),
    )
    assert snapshots is not None
    assert isinstance(error, ProviderError)

    # Disk must still hold both plans (token_plan preserved, coding_plan updated)
    on_disk = storage.load_plan_snapshots(source)
    assert set(on_disk.keys()) == {"token_plan", "coding_plan"}
    assert on_disk["token_plan"].windows[0].used_percent == 15.0
    assert on_disk["coding_plan"].windows[0].used_percent == 35.0

    # UI items must include both plans: token_plan as stale with error, coding_plan as ok
    items = build_success_items(
        slot,
        snapshots,
        now=datetime(2026, 12, 1, 12, 10, tzinfo=UTC),
        revision=2,
        attempt_id=1,
        cache_warning=cache_warning,
        alert_threshold=80,
        trends_by_plan=trends_by_plan,
        history_rows=history_rows,
    )
    by_plan = {item.plan_type_filter: item for item in items}
    assert set(by_plan.keys()) == {"token_plan", "coding_plan"}
    assert by_plan["token_plan"].status == "stale"
    assert by_plan["token_plan"].snapshot == prev_token
    assert by_plan["token_plan"].error == "upstream 502"
    assert by_plan["coding_plan"].status == "ok"
    assert by_plan["coding_plan"].snapshot == fresh_coding


# ---------------------------------------------------------------------------
# 3. Metered proxy batch delivery
# ---------------------------------------------------------------------------


def test_proxy_event_writer_loop_delivers_batch_callback():
    batches: list[list[MeteredLedgerEvent]] = []
    single_calls: list[MeteredLedgerEvent] = []
    done = threading.Event()

    def on_batch(batch):
        batches.append(list(batch))
        if sum(len(b) for b in batches) >= 5:
            done.set()

    proxy = MeteredLocalProxy(on_event=single_calls.append, on_events_batch=on_batch)
    q: queue.Queue[MeteredLedgerEvent] = queue.Queue()
    stop = threading.Event()
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    for idx in range(5):
        q.put(_metered_event(f"px-{idx}", now + timedelta(seconds=idx)))

    t = threading.Thread(target=proxy._event_writer_loop, args=(q, stop), daemon=True)
    t.start()
    assert done.wait(timeout=2.0)
    stop.set()
    t.join(timeout=2.0)

    assert single_calls == []
    assert len(batches) == 1
    assert len(batches[0]) == 5


# ---------------------------------------------------------------------------
# 4. Metered incremental merge & steady-state rebuild
# ---------------------------------------------------------------------------


def test_merge_incremental_events_skips_full_dedup_on_steady_state(monkeypatch):
    import token_plan_monitor.metered.state_builder as sb_mod

    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    base = tuple(
        _metered_event(f"ev-{i}", now - timedelta(days=10) + timedelta(minutes=i))
        for i in range(500)
    )

    dedup_sizes: list[int] = []
    orig_dedup = sb_mod.deduplicate_events

    def spy_dedup(events):
        seq = list(events)
        dedup_sizes.append(len(seq))
        return orig_dedup(seq)

    monkeypatch.setattr(sb_mod, "deduplicate_events", spy_dedup)

    # No pending events -> deduplicate_events is NOT called at all
    merged_noop, dropped_noop = merge_incremental_events(
        base, (), retention_cutoff=now - timedelta(days=90)
    )
    assert merged_noop is base
    assert dropped_noop == ()
    assert dedup_sizes == []

    # 1 new event at `now` -> only the ±120s tail window is deduped, not all 500 events
    new_ev = _metered_event("ev-new", now)
    merged_one, _ = merge_incremental_events(
        base, [new_ev], retention_cutoff=now - timedelta(days=90)
    )
    assert len(merged_one) == 501
    assert merged_one[-1] == new_ev
    assert dedup_sizes == [1]


def test_metered_monitor_live_batch_and_rebuild_perf(tmp_path: Path, monkeypatch):
    storage = Storage(tmp_path, _FakeKeyring())
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    monitor = MeteredMonitor(storage, clock=lambda: now)

    batch_writes: list[int] = []
    orig_batch = storage.append_metered_events_batch

    def spy_batch(events):
        ev_list = list(events)
        batch_writes.append(len(ev_list))
        return orig_batch(ev_list)

    monkeypatch.setattr(storage, "append_metered_events_batch", spy_batch)

    evs = [_metered_event(f"px-{i}", now + timedelta(seconds=i)) for i in range(4)]
    monitor._handle_live_events_batch(evs)
    assert batch_writes == [4]

    alerts = monitor._rebuild_state(evaluate_alerts=False)
    assert alerts == []
    state = monitor.get_state()
    assert len(monitor._events) == 4
    assert state.revision == 1

    # Steady-state rebuild with no new events preserves cached tuple
    prev_events = monitor._events
    monitor._rebuild_state(evaluate_alerts=False)
    assert monitor._events is prev_events


def test_r1_electron_helper_filter_and_external_config_lock_timeout(tmp_path: Path):
    from contextlib import contextmanager

    from token_plan_monitor.core.atomic_io import external_config_lock
    from token_plan_monitor.core.process_utils import _is_electron_helper_cmdline

    assert _is_electron_helper_cmdline("Cursor.exe --type=gpu-process") is True
    assert _is_electron_helper_cmdline("Cursor.exe --type=renderer") is True
    assert _is_electron_helper_cmdline("Cursor.exe --type=utility --utility-sub-type=network.mojom.NetworkService") is True
    assert _is_electron_helper_cmdline("Cursor.exe --type=extensionhost") is False
    assert _is_electron_helper_cmdline("Cursor.exe --type=extension-host") is False
    assert _is_electron_helper_cmdline("Cursor.exe --type=utility --utility-sub-type=node.mojom.NodeService") is False

    seen_timeouts: list[float] = []

    @contextmanager
    def _spy_lock(path, *, lock_dir=None, fail_closed=True, timeout=10.0):
        seen_timeouts.append(timeout)
        yield

    cfg = tmp_path / "cfg.json"
    cfg.write_text("{}", encoding="utf-8")
    with external_config_lock(cfg, timeout=3.5, lock_fn=_spy_lock, unsafe_fn=lambda _p: False):
        pass
    assert seen_timeouts == [3.5]
