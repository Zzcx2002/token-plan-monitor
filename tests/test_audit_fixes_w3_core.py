"""Regression tests for Wave 3 core, provider, and CLI audit fixes."""
from __future__ import annotations

import os
import sys
import threading
import warnings
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import token_plan_monitor.__main__ as main_mod
from token_plan_monitor.core import claude_code, codex_cli, export
from token_plan_monitor.core.atomic_io import advisory_lock
from token_plan_monitor.core.claude_controller import ClaudeHookupState
from token_plan_monitor.core.codex_controller import CodexHookupState
from token_plan_monitor.core.history import HistoryEntry, QuotaSource, account_fingerprint
from token_plan_monitor.core.model_catalog import ModelCatalogError, _fetch_model_ids_at_url
from token_plan_monitor.core.models import (
    CacheError,
    ConfigurationError,
    Credentials,
    NetworkError,
    QuotaWindow,
    Settings,
    TransientProviderError,
    UsageSnapshot,
)
from token_plan_monitor.core.monitor import UsageMonitor
from token_plan_monitor.core.plan_account_sync import (
    apply_slot_outcomes,
    prepare_saved_accounts,
    transient_retry_delay,
)
from token_plan_monitor.core.plan_monitor_helper import (
    AccountSlot,
    PollJob,
    account_client_key,
    apply_preferences_to_slots,
    collect_due_jobs,
    execute_poll_job,
    persist_account_snapshots,
)
from token_plan_monitor.core.plan_poll_runner import run_monitor_poll_loop
from token_plan_monitor.core.plan_profiles import PlanAccountConfig
from token_plan_monitor.core.settings_rules import (
    FieldValidationError,
    validate_claude_configuration,
    validate_codex_configuration,
    validate_configuration,
)
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.providers.codex import CodexClient, _scan_candidates_for_rate_limits
from token_plan_monitor.providers.http_common import (
    PartialPlanSnapshots,
    request_with_keepalive_retry,
)
from token_plan_monitor.providers.mimo import XiaomiMiMoTokenPlanClient
from token_plan_monitor.providers.registry import query_client_plans


class _FakeKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.data.pop((service, username), None)


def _snap(plan_type: str, used: float, *, ts: datetime) -> UsageSnapshot:
    return UsageSnapshot(
        plan_type=plan_type,
        plan_name=plan_type,
        queried_at=ts,
        windows=(
            QuotaWindow(
                kind="five_hour",
                used_percent=used,
                reset_at=ts + timedelta(hours=3),
            ),
        ),
    )


def _account(account_id: str = "acct1", provider: str = "bailian", region: str = "cn-beijing") -> PlanAccountConfig:
    return PlanAccountConfig(
        account_id=account_id,
        provider=provider,
        region=region,
        label="Main",
        plan_scope="all",
    )


# ---------------------------------------------------------------------------
# P1-1: UsageMonitor.start() monotonic revision + execute_poll_job pre-persist guard
# ---------------------------------------------------------------------------


def test_usage_monitor_start_increments_revision_across_restarts(tmp_path: Path) -> None:
    storage = Storage(tmp_path, _FakeKeyring())
    monitor = UsageMonitor(storage, client_factory=lambda *_: SimpleNamespace(query_all=lambda **_: [], close=lambda: None))
    monitor.start()
    first_rev = monitor._revision
    assert first_rev >= 1
    monitor.stop(timeout=2.0)

    monitor.start()
    second_rev = monitor._revision
    monitor.stop(timeout=2.0)
    assert second_rev > first_rev


def test_execute_poll_job_skips_persist_when_stopped_or_source_changed(tmp_path: Path) -> None:
    storage = Storage(tmp_path, _FakeKeyring())
    acct = _account()
    creds = Credentials("ak1", "sk1")
    source1 = QuotaSource("bailian", "cn-beijing", account_fingerprint("ak1"))
    source2 = QuotaSource("bailian", "cn-beijing", account_fingerprint("ak2"))
    old_ts = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    new_ts = datetime(2026, 12, 1, 11, 0, tzinfo=UTC)
    old_snap = _snap("coding_plan", 20.0, ts=old_ts)
    fresh_snap = _snap("coding_plan", 60.0, ts=new_ts)
    storage.save_plan_snapshots([old_snap], source1)

    class _StubClient:
        def query_all(self, *, plan_scope: str = "all"):
            return [fresh_snap]

        def close(self) -> None:
            pass

    slot = AccountSlot(
        account=acct,
        credentials=creds,
        configured=True,
        source=source1,
        items=[],
        history=(),
        unassigned_history=0,
        slot_revision=3,
    )
    job = PollJob(
        account=acct,
        credentials=creds,
        source=source1,
        slot_revision=3,
        previous_by_plan={},
        client_key=account_client_key(acct, creds, 3),
        reuse_client=_StubClient(),
        settings=Settings(provider="bailian", region="cn-beijing"),
    )

    # 1. stop_event set mid-flight (after query): must not persist.
    stop_ev = threading.Event()

    class _StoppingClient:
        def query_all(self, *, plan_scope: str = "all"):
            stop_ev.set()
            return [fresh_snap]

        def close(self) -> None:
            pass

    job_stop = PollJob(
        account=acct,
        credentials=creds,
        source=source1,
        slot_revision=3,
        previous_by_plan={},
        client_key=account_client_key(acct, creds, 3),
        reuse_client=_StoppingClient(),
        settings=Settings(provider="bailian", region="cn-beijing"),
    )
    execute_poll_job(
        job_stop,
        client_factory=lambda *_: _StoppingClient(),
        lock=threading.RLock(),
        slots={"acct1": slot},
        clients={},
        storage=storage,
        commit_fn=lambda tmp, dst: tmp.replace(dst),
        trends_fn=lambda _h, _s: (),
        stop_event=stop_ev,
    )
    assert storage.load_plan_snapshots(source1)["coding_plan"].windows[0].used_percent == 20.0

    # 2. live.source changed even with matching slot_revision: must not persist.
    slot.source = source2
    execute_poll_job(
        job,
        client_factory=lambda *_: _StubClient(),
        lock=threading.RLock(),
        slots={"acct1": slot},
        clients={},
        storage=storage,
        commit_fn=lambda tmp, dst: tmp.replace(dst),
        trends_fn=lambda _h, _s: (),
        stop_event=threading.Event(),
    )
    assert storage.load_plan_snapshots(source1)["coding_plan"].windows[0].used_percent == 20.0


# ---------------------------------------------------------------------------
# P1-2: account_client_key includes slot_revision & in-flight guard
# ---------------------------------------------------------------------------


def test_account_client_key_includes_slot_revision_and_blocks_inflight_reuse() -> None:
    acct = _account()
    creds = Credentials("ak", "sk")
    k1 = account_client_key(acct, creds, 1)
    k2 = account_client_key(acct, creds, 2)
    assert k1 != k2

    source = QuotaSource("bailian", "cn-beijing", account_fingerprint("ak"))
    slot = AccountSlot(
        account=acct,
        credentials=creds,
        configured=True,
        source=source,
        items=[],
        history=(),
        unassigned_history=0,
        slot_revision=1,
        pending=True,
    )
    sentinel_client = object()
    jobs = collect_due_jobs(
        {"acct1": slot},
        {k1: sentinel_client},
        Settings(provider="bailian", region="cn-beijing"),
        now_mono=100.0,
        in_flight_keys={k1},
    )
    assert len(jobs) == 1
    assert jobs[0].client_key == k1
    assert jobs[0].reuse_client is None


# ---------------------------------------------------------------------------
# P1-3: Codex fallback regression guard & storage_history older-tail skip
# ---------------------------------------------------------------------------


def test_codex_client_rejects_older_session_fallback_after_live_query(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    newer_ts = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    later_ts = datetime(2026, 12, 1, 10, 5, tzinfo=UTC)

    session_file = sessions / "rollout.jsonl"
    session_file.write_text(
        '{"timestamp":"2026-12-01T09:00:00Z","type":"event_msg","payload":{"type":"token_count","rate_limits":{"primary":{"used_percent":10,"window_minutes":300,"resets_at":1796136000}}}}\n',
        encoding="utf-8",
    )

    fail = False
    now = newer_ts

    def _app_server():
        if fail:
            raise TransientProviderError("app-server busy")
        return {
            "result": {
                "rateLimits": {
                    "primary": {"usedPercent": 55, "windowDurationMins": 300, "resetsAt": 1796136000}
                }
            }
        }

    client = CodexClient(
        Settings(provider="codex", region="local"),
        app_server_fn=_app_server,
        sessions_root=sessions,
        clock=lambda: now,
    )
    live_snap = client.query()
    assert live_snap.windows[0].used_percent == 55.0

    fail = True
    now = later_ts
    with pytest.raises(TransientProviderError):
        client.query()


def test_apply_slot_outcomes_and_execute_poll_job_reject_regressive_snapshot(tmp_path: Path) -> None:
    storage = Storage(tmp_path, _FakeKeyring())
    acct = _account(account_id="codex1", provider="codex", region="local")
    source = QuotaSource("codex", "local", account_fingerprint("codex1"))
    newer_ts = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    older_ts = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    newer_snap = _snap("codex_plan", 65.0, ts=newer_ts)
    older_snap = _snap("codex_plan", 10.0, ts=older_ts)
    storage.save_plan_snapshots([newer_snap], source)

    class _RegressingClient:
        def query_all(self, *, plan_scope: str = "all"):
            return [older_snap]

        def close(self) -> None:
            pass

    slot = AccountSlot(
        account=acct,
        credentials=None,
        configured=True,
        source=source,
        items=[],
        history=(),
        unassigned_history=0,
        slot_revision=1,
    )
    # Seed slot with newer_snap via apply_slot_outcomes first.
    seed_job = PollJob(
        account=acct,
        credentials=None,
        source=source,
        slot_revision=1,
        previous_by_plan={},
        client_key=account_client_key(acct, None, 1),
        reuse_client=None,
        settings=Settings(provider="codex", region="local"),
    )
    apply_slot_outcomes(
        {"codex1": slot},
        [(seed_job, [newer_snap], None, None, {}, ())],
        settings=Settings(provider="codex", region="local"),
        revision=1,
        now_dt=newer_ts,
        now_mono=10.0,
        source_alerts={(source, "codex_plan"): {"five_hour": False}},
    )
    assert slot.items[0].snapshot == newer_snap

    # execute_poll_job must reject older_snap and leave newer_snap on disk.
    reg_job = PollJob(
        account=acct,
        credentials=None,
        source=source,
        slot_revision=1,
        previous_by_plan={"codex_plan": newer_snap},
        client_key=account_client_key(acct, None, 1),
        reuse_client=_RegressingClient(),
        settings=Settings(provider="codex", region="local"),
    )
    outcome = execute_poll_job(
        reg_job,
        client_factory=lambda *_: _RegressingClient(),
        lock=threading.RLock(),
        slots={"codex1": slot},
        clients={},
        storage=storage,
        commit_fn=lambda tmp, dst: tmp.replace(dst),
        trends_fn=lambda _h, _s: (),
    )
    assert outcome[1] is None
    assert outcome[2] is not None
    assert storage.load_plan_snapshots(source)["codex_plan"].windows[0].used_percent == 65.0

    # apply_slot_outcomes called directly with a regressive snapshot must keep newer_snap as stale and emit no reset alert.
    events = apply_slot_outcomes(
        {"codex1": slot},
        [(reg_job, [older_snap], None, None, {}, ())],
        settings=Settings(provider="codex", region="local"),
        revision=2,
        now_dt=newer_ts + timedelta(minutes=5),
        now_mono=310.0,
        source_alerts={(source, "codex_plan"): {"five_hour": False}},
    )
    assert events == []
    assert slot.items[0].status == "stale"
    assert slot.items[0].snapshot == newer_snap
    assert slot.items[0].error is not None


def test_append_history_batch_skips_entries_older_than_tail(tmp_path: Path) -> None:
    storage = Storage(tmp_path, _FakeKeyring())
    acct_fp = account_fingerprint("ak1")
    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    t_old = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    e_new = HistoryEntry(
        queried_at=t1,
        account=acct_fp,
        plan_type="coding_plan",
        windows=(QuotaWindow(kind="five_hour", used_percent=50.0),),
    )
    e_old = HistoryEntry(
        queried_at=t_old,
        account=acct_fp,
        plan_type="coding_plan",
        windows=(QuotaWindow(kind="five_hour", used_percent=10.0),),
    )
    storage.append_history_batch([e_new], "bailian", region="cn-beijing")
    rows = storage.append_history_batch([e_old], "bailian", region="cn-beijing")
    assert rows == [e_new]


# ---------------------------------------------------------------------------
# P1-4: Partial transient failure backoff + uncached partial warning visibility
# ---------------------------------------------------------------------------


def test_apply_slot_outcomes_partial_transient_failure_backoff_and_visible_warning() -> None:
    acct = _account()
    creds = Credentials("ak", "sk")
    source = QuotaSource("bailian", "cn-beijing", account_fingerprint("ak"))
    now_dt = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    fresh_coding = _snap("coding_plan", 30.0, ts=now_dt)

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
        previous_by_plan={},  # No prior cache for failed plan!
        client_key=account_client_key(acct, creds, 1),
        reuse_client=None,
        settings=Settings(provider="bailian", region="cn-beijing", refresh_minutes=15),
    )
    err = TransientProviderError("部分套餐限流", retry_after=45.0)
    apply_slot_outcomes(
        {"acct1": slot},
        [(job, [fresh_coding], err, None, {}, ())],
        settings=Settings(provider="bailian", region="cn-beijing", refresh_minutes=15),
        revision=2,
        now_dt=now_dt,
        now_mono=100.0,
        source_alerts={},
    )
    assert slot.consecutive_transient_failures == 1
    expected_delay = min(15 * 60, transient_retry_delay(1, 45.0))
    assert slot.next_run == pytest.approx(100.0 + expected_delay)
    assert len(slot.items) == 1
    assert slot.items[0].status == "ok"
    assert slot.items[0].error == "部分套餐限流"


# ---------------------------------------------------------------------------
# P1-5: apply_preferences_to_slots skips backoff/unconfigured slots
# ---------------------------------------------------------------------------


def test_apply_preferences_to_slots_preserves_backoff_and_skips_unconfigured() -> None:
    now_dt = datetime(2026, 12, 1, 12, 5, tzinfo=UTC)
    last_dt = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    acct_ok = _account("ok_acct")
    acct_unconf = _account("unconf_acct")
    acct_trans = _account("trans_acct")
    acct_auth = _account("auth_acct")

    slots = {
        "ok_acct": AccountSlot(
            account=acct_ok, credentials=Credentials("ak", "sk"), configured=True,
            source=QuotaSource("bailian", "cn-beijing", account_fingerprint("a1")), items=[], history=(),
            unassigned_history=0, slot_revision=1, last_attempt_at=last_dt, next_run=999.0,
        ),
        "unconf_acct": AccountSlot(
            account=acct_unconf, credentials=None, configured=False,
            source=None, items=[], history=(), unassigned_history=0,
            slot_revision=1, last_attempt_at=last_dt, next_run=888.0,
        ),
        "trans_acct": AccountSlot(
            account=acct_trans, credentials=Credentials("ak", "sk"), configured=True,
            source=QuotaSource("bailian", "cn-beijing", account_fingerprint("a2")), items=[], history=(),
            unassigned_history=0, slot_revision=1, last_attempt_at=last_dt, next_run=777.0,
            consecutive_transient_failures=2,
        ),
        "auth_acct": AccountSlot(
            account=acct_auth, credentials=Credentials("ak", "sk"), configured=True,
            source=QuotaSource("bailian", "cn-beijing", account_fingerprint("a3")), items=[], history=(),
            unassigned_history=0, slot_revision=1, last_attempt_at=last_dt, next_run=666.0,
            consecutive_auth_failures=1,
        ),
    }
    woke = apply_preferences_to_slots(
        slots,
        Settings(provider="bailian", region="cn-beijing", refresh_minutes=10),
        interval_changed=True,
        now_dt=now_dt,
        now_mono=500.0,
    )
    assert woke is True
    assert slots["ok_acct"].next_run == pytest.approx(500.0 + 300.0)
    assert slots["unconf_acct"].next_run == 888.0
    assert slots["trans_acct"].next_run == 777.0
    assert slots["auth_acct"].next_run == 666.0


# ---------------------------------------------------------------------------
# P1-6: persist_account_snapshots returns None on total history CacheError
# ---------------------------------------------------------------------------


def test_persist_account_snapshots_returns_none_on_history_cache_error_and_retains_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = Storage(tmp_path, _FakeKeyring())
    source = QuotaSource("bailian", "cn-beijing", account_fingerprint("ak"))
    now_dt = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    snap = _snap("coding_plan", 20.0, ts=now_dt)

    def _boom(*_a, **_kw):
        raise CacheError("io fail")

    monkeypatch.setattr(storage, "append_history", _boom)
    monkeypatch.setattr(storage, "load_history", _boom)

    cache_warn, trends_map, history_rows = persist_account_snapshots(
        storage, [snap], source, lambda tmp, dst: tmp.replace(dst), trends_fn=lambda _h, _s: ()
    )
    assert cache_warn is None
    assert trends_map == {}
    assert history_rows is None

    prior_entry = HistoryEntry(
        queried_at=now_dt - timedelta(hours=1),
        account=source.account,
        plan_type="coding_plan",
        windows=(QuotaWindow(kind="five_hour", used_percent=10.0),),
    )
    acct = _account()
    slot = AccountSlot(
        account=acct,
        credentials=Credentials("ak", "sk"),
        configured=True,
        source=source,
        items=[],
        history=(prior_entry,),
        unassigned_history=0,
        slot_revision=1,
    )
    job = PollJob(
        account=acct,
        credentials=slot.credentials,
        source=source,
        slot_revision=1,
        previous_by_plan={},
        client_key=account_client_key(acct, slot.credentials, 1),
        reuse_client=None,
        settings=Settings(provider="bailian", region="cn-beijing"),
    )
    apply_slot_outcomes(
        {"acct1": slot},
        [(job, [snap], None, None, {}, None)],
        settings=Settings(provider="bailian", region="cn-beijing"),
        revision=2,
        now_dt=now_dt,
        now_mono=50.0,
        source_alerts={},
    )
    assert slot.history == (prior_entry,)
    assert slot.items[0].history == (prior_entry,)


# ---------------------------------------------------------------------------
# P1-7, P2-12, P2-21: codex_cli fixes
# ---------------------------------------------------------------------------


def test_codex_cli_toml_edge_cases(tmp_path: Path) -> None:
    # P1-7: dotted keys must not be treated as bare keys
    assert codex_cli._parse_assignment_key('env_key.custom = "x"') is None
    assert codex_cli._parse_assignment_key('env_key = "MY_KEY"') == "env_key"

    # P2-12: 4 and 5 trailing quotes close triple-quoted strings cleanly
    for line in ('desc = """hello""""', 'desc = """hello"""""', "desc = '''hello'''''"):
        tq, depth = codex_cli._advance_toml_scan_state(line, triple_quote=None, bracket_depth=0)
        assert tq is None
        assert depth == 0

    # P2-21: restore_codex_openai_default returns "" model when removing managed provider
    cfg = tmp_path / "config.toml"
    cfg.write_text('model_provider = "bailian"\nmodel = "qwen3"\n', encoding="utf-8")
    res_managed = codex_cli.restore_codex_openai_default(cfg)
    assert res_managed.model == ""

    cfg.write_text('model_provider = "custom_proxy"\nmodel = "gpt-5"\n', encoding="utf-8")
    res_custom = codex_cli.restore_codex_openai_default(cfg)
    assert res_custom.model == "gpt-5"


# ---------------------------------------------------------------------------
# P1-8: export.filter_metered_events handles unsorted sequences
# ---------------------------------------------------------------------------


def test_filter_metered_events_handles_unsorted_sequences() -> None:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    in_1 = SimpleNamespace(account_id="a1", timestamp=now - timedelta(hours=1))
    out_mid = SimpleNamespace(account_id="a1", timestamp=now - timedelta(hours=30))
    in_2 = SimpleNamespace(account_id="a1", timestamp=now - timedelta(minutes=10))
    # Endpoints look non-decreasing (in_1 <= out_mid is false, try [out_old, in_1, in_2] vs [in_1, in_2, out_mid])
    unsorted = [in_1, in_2, out_mid]
    assert export.filter_metered_events(unsorted, range_key="24h", now=now) == [in_1, in_2]
    # Also case where first <= mid <= last holds but another element in between is out-of-order:
    in_early = SimpleNamespace(account_id="a1", timestamp=now - timedelta(hours=20))
    in_mid = SimpleNamespace(account_id="a1", timestamp=now - timedelta(hours=10))
    in_late = SimpleNamespace(account_id="a1", timestamp=now - timedelta(minutes=5))
    tricky = [out_mid, in_late, in_mid, in_early, in_1]
    res = export.filter_metered_events(tricky, range_key="24h", now=now)
    assert res == [in_late, in_mid, in_early, in_1]


# ---------------------------------------------------------------------------
# P1-9: _scan_candidates_for_rate_limits uses live EOF
# ---------------------------------------------------------------------------


def test_scan_candidates_uses_live_eof_not_stale_stat_size(tmp_path: Path) -> None:
    session_file = tmp_path / "rollout.jsonl"
    session_file.write_text("", encoding="utf-8")
    stale_stat = session_file.stat()
    assert stale_stat.st_size == 0

    session_file.write_text(
        '{"timestamp":"2026-12-01T10:00:00Z","type":"event_msg","payload":{"type":"token_count","rate_limits":{"primary":{"used_percent":42,"window_minutes":300,"resets_at":1796136000}}}}\n',
        encoding="utf-8",
    )
    hit = _scan_candidates_for_rate_limits(
        [(session_file, stale_stat)], seen_paths=set(), max_files=5
    )
    assert hit is not None
    assert hit[0]["primary"]["used_percent"] == 42


# ---------------------------------------------------------------------------
# P1-10: antigravity loopback-only warning filter without _WARNINGS_LOCK
# ---------------------------------------------------------------------------


def test_antigravity_has_no_global_warnings_lock_and_filters_only_loopback_urllib3() -> None:
    import importlib

    from urllib3.exceptions import InsecureRequestWarning

    import token_plan_monitor.providers.antigravity as agy

    assert not hasattr(agy, "_WARNINGS_LOCK")
    with warnings.catch_warnings():
        importlib.reload(agy)
        matching = [
            f
            for f in warnings.filters
            if f[0] == "ignore" and f[2] is InsecureRequestWarning and f[3] is not None
        ]
        assert matching, "Expected module-level InsecureRequestWarning filter for loopback urllib3"
        msg_pat = matching[0][1]
        mod_pat = matching[0][3]
        assert msg_pat is not None
        assert msg_pat.search("Unverified HTTPS request is being made to host '127.0.0.1'.")
        assert msg_pat.search("Unverified HTTPS request is being made to host 'localhost'.")
        assert msg_pat.search("Unverified HTTPS request is being made to host '::1'.")
        assert not msg_pat.search("Unverified HTTPS request is being made to host 'evil.example.com'.")
        assert mod_pat.match("urllib3.connectionpool")
        assert not mod_pat.match("requests.sessions")


# ---------------------------------------------------------------------------
# P1-11: Storage & controller scope separation for model catalogs
# ---------------------------------------------------------------------------


def test_storage_and_controllers_scope_model_catalog(tmp_path: Path) -> None:
    storage = Storage(tmp_path, _FakeKeyring())
    storage.save_model_catalog("bailian", ("claude-a",), scope="claude")
    storage.save_model_catalog("bailian", ("codex-b",), scope="codex")
    assert storage.load_model_catalog("bailian", scope="claude") == ("claude-a",)
    assert storage.load_model_catalog("bailian", scope="codex") == ("codex-b",)

    # Codex never bleeds Claude's cached models when codex_providers lacks an entry
    storage.save_model_catalog("volcengine", ("claude-only",), scope="claude")
    assert storage.load_model_catalog("volcengine", scope="codex") == ()

    # CodexHookupState uses scope="codex" on Storage and tolerates legacy 1-arg mocks
    codex_ctrl = CodexHookupState(storage)
    assert any(opt.id == "codex-b" for opt in codex_ctrl.effective_codex_options("bailian"))
    claude_ctrl = ClaudeHookupState(storage)
    assert any(opt.id == "claude-a" for opt in claude_ctrl.effective_claude_options("bailian"))

    legacy_storage = SimpleNamespace(load_model_catalog=lambda _p, **_kw: ("legacy-m",))
    legacy_codex = CodexHookupState(legacy_storage)
    assert any(opt.id == "legacy-m" for opt in legacy_codex.effective_codex_options("bailian"))


# ---------------------------------------------------------------------------
# P2-13..P2-21
# ---------------------------------------------------------------------------


def test_p2_13_base_url_rejects_empty_host_control_chars_whitespace_and_bad_port() -> None:
    bad_urls = [
        "https://:443/anthropic",
        "https://example.com/\x00anthropic",
        "https://example.com/a\x7fb/anthropic",
        "https://example.com/anth ropic",
        "https://example.com:99999/anthropic",
    ]
    for url in bad_urls:
        with pytest.raises(ConfigurationError):
            claude_code.normalize_base_url(url, "bailian")
        with pytest.raises(ConfigurationError):
            codex_cli.normalize_codex_base_url(url, "bailian")


def test_p2_14_resolve_settings_path_expands_tilde_against_explicit_home(tmp_path: Path) -> None:
    custom_home = tmp_path / "explicit-home"
    assert claude_code.resolve_settings_path({"CLAUDE_CONFIG_DIR": "~/my-claude"}, custom_home) == (
        custom_home / "my-claude" / "settings.json"
    )
    assert claude_code.resolve_settings_path({"CLAUDE_CONFIG_DIR": "~"}, custom_home) == (
        custom_home / "settings.json"
    )


def test_p2_15_settings_rules_and_unicode_encode_guards() -> None:
    with pytest.raises(FieldValidationError) as exc_info:
        validate_claude_configuration(
            "antigravity", "global", "m1", "", "https://example.com/anthropic", "sk-ok", None
        )
    assert exc_info.value.field == "provider"

    with pytest.raises(FieldValidationError):
        validate_configuration("bailian", "ak中文", "sk-ok", "cn-beijing", "10", None)
    with pytest.raises(FieldValidationError):
        validate_configuration("bailian", "ak-ok", "sk中文", "cn-beijing", "10", None)
    with pytest.raises(FieldValidationError):
        validate_claude_configuration(
            "bailian", "cn-beijing", "qwen3-max", "", "", "sk\x7fbad", None
        )
    with pytest.raises(FieldValidationError):
        validate_codex_configuration(
            "bailian", "cn-beijing", "qwen3-max", "", "", "responses", "bearer", "sk中文", None
        )

    class _UnicodeHeaderSession:
        def get(self, *_a, **_kw):
            raise UnicodeEncodeError("latin-1", "中文", 0, 2, "ordinal not in range(256)")

        def request(self, *_a, **_kw):
            raise UnicodeEncodeError("latin-1", "中文", 0, 2, "ordinal not in range(256)")

        def close(self) -> None:
            pass

    with pytest.raises(ModelCatalogError):
        _fetch_model_ids_at_url("https://example.com/models", "sk-中文", session=_UnicodeHeaderSession())

    with pytest.raises(ConfigurationError):
        request_with_keepalive_retry(
            _UnicodeHeaderSession(),
            method="GET",
            url="https://example.com",
            headers={"Authorization": "Bearer 中文"},
            error_message="net err",
        )


def test_p2_16_prepare_saved_accounts_unknown_prior_skips_destructive_delete(tmp_path: Path) -> None:
    keyring = _FakeKeyring()
    storage = Storage(tmp_path, keyring)
    acct = _account("acct1")
    old_settings = Settings(provider="bailian", region="cn-beijing", accounts=(acct,))

    orig_load = storage.load_credentials
    orig_save_settings = storage.save_settings
    deleted_calls: list[tuple[str, str | None]] = []

    def _failing_load(provider: str, account_id: str | None = None):
        raise RuntimeError("vault temporarily locked")

    def _recording_delete(provider: str, account_id: str | None = None, **_kw):
        deleted_calls.append((provider, account_id))

    storage.load_credentials = _failing_load  # type: ignore[method-assign]
    storage.delete_credentials = _recording_delete  # type: ignore[method-assign]
    storage.save_settings = lambda _s: (_ for _ in ()).throw(CacheError("disk full"))  # type: ignore[method-assign]

    try:
        with pytest.raises(CacheError):
            prepare_saved_accounts(
                storage,
                old_settings,
                {},
                (acct,),
                credentials_updates={"acct1": Credentials("new_ak", "new_sk")},
                deleted_account_ids=(),
                active_target_id=None,
                next_rev=2,
                trends_fn=lambda _h, _s: (),
            )
    finally:
        storage.load_credentials = orig_load  # type: ignore[method-assign]
        storage.save_settings = orig_save_settings  # type: ignore[method-assign]

    assert deleted_calls == []


def test_p2_17_mimo_ignores_blank_error_string_with_valid_quota() -> None:
    class _FakeResp:
        status_code = 200
        headers: dict[str, str] = {}

        def json(self):
            return {
                "error": "   ",
                "plan_code": "tp_standard",
                "quota": {"total_credits": 1000, "used_credits": 250},
                "period": {"end_at": "2027-01-01T00:00:00Z"},
            }

    class _FakeSession:
        def request(self, *_a, **_kw):
            return _FakeResp()

        def close(self) -> None:
            pass

    client = XiaomiMiMoTokenPlanClient(
        Settings(provider="xiaomi_mimo", region="cn"),
        Credentials("key:abc", "tp-valid"),
        session=_FakeSession(),
    )
    snap = client.query()
    assert snap.plan_type == "token_plan"
    assert snap.windows[0].used_percent == pytest.approx(25.0)


def test_p2_18_query_client_plans_preserves_partial_plan_snapshots() -> None:
    ts = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    snap = _snap("coding_plan", 20.0, ts=ts)
    wrapped = PartialPlanSnapshots([snap], partial_errors=(NetworkError("timeout"),))

    class _Client:
        def query_all(self, *, plan_scope: str = "all"):
            return wrapped

    result = query_client_plans(_Client(), plan_scope="all")
    assert isinstance(result, PartialPlanSnapshots)
    assert len(result.partial_errors) == 1


def test_p2_19_run_monitor_poll_loop_clears_refreshing_and_publishes_on_submit_error() -> None:
    acct = _account()
    creds = Credentials("ak", "sk")
    source = QuotaSource("bailian", "cn-beijing", account_fingerprint("ak"))
    snap = _snap("coding_plan", 10.0, ts=datetime(2026, 12, 1, 12, 0, tzinfo=UTC))
    slot = AccountSlot(
        account=acct,
        credentials=creds,
        configured=True,
        source=source,
        items=[],
        history=(),
        unassigned_history=0,
        slot_revision=1,
        pending=True,
    )
    from token_plan_monitor.core.models import MonitorViewState

    slot.items = [MonitorViewState(status="ok", snapshot=snap, account_id="acct1", target_id="acct1:coding_plan")]
    stop_ev = threading.Event()
    wake_ev = threading.Event()
    published: list[int] = []

    class _BoomPool:
        def submit(self, *_a, **_kw):
            raise RuntimeError("pool broken")

    def _on_publish() -> None:
        published.append(len(published) + 1)
        if len(published) >= 2:
            stop_ev.set()

    monitor = SimpleNamespace(
        _lock=threading.RLock(),
        _slots={"acct1": slot},
        _clients={},
        _settings=Settings(provider="bailian", region="cn-beijing"),
        _next_run=None,
        _retire_clients_locked=lambda _keys=None: [],
        _pop_drainable_retired_clients_locked=lambda: [],
        _sync_states_locked=lambda: None,
        _publish=_on_publish,
        _execute_job=lambda *_a: None,
        _ensure_pool=lambda _ev: _BoomPool(),
        _register_active_future=lambda *_a: None,
        _on_future_done=lambda *_a: None,
        _on_future_harvested=lambda *_a: None,
        _finish_outcomes=lambda *_a: None,
    )
    run_monitor_poll_loop(monitor, stop_ev, wake_ev)
    assert published == [1, 2]
    assert slot.in_flight is False
    assert slot.items[0].is_refreshing is False


def test_p2_20_advisory_lock_normalizes_darwin_private_prefixes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock_dir = tmp_path / "locks"
    monkeypatch.setattr("token_plan_monitor.core.atomic_io.sys.platform", "darwin")
    monkeypatch.setattr(os.path, "abspath", lambda p: os.fspath(p))

    with advisory_lock(Path("/var/tmp/demo.toml"), lock_dir=lock_dir):
        locks_1 = [p.name for p in lock_dir.iterdir()]
    with advisory_lock(Path("/private/var/tmp/demo.toml"), lock_dir=lock_dir):
        locks_2 = [p.name for p in lock_dir.iterdir()]
    assert locks_1 == locks_2 and len(locks_1) == 1


def test_p2_21_release_previous_fatal_handle_restores_orig_fd_and_win32_std_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dup_calls: list[int] = []
    dup2_calls: list[tuple[int, int]] = []
    set_std_calls: list[tuple[int, int]] = []

    fake_handle = (tmp_path / "fatal.log").open("a+", encoding="utf-8")
    monkeypatch.setattr(main_mod.sys, "platform", "win32")
    monkeypatch.setattr(main_mod, "_ORIG_STDERR_FD", None)
    monkeypatch.setattr(os, "dup", lambda fd: (dup_calls.append(fd), 77)[1])
    monkeypatch.setattr(os, "dup2", lambda src, dst: dup2_calls.append((src, dst)))

    fake_kernel32 = MagicMock()
    fake_kernel32.SetStdHandle.side_effect = lambda which, h: (set_std_calls.append((int(which.value), int(h))), True)[1]
    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(get_osfhandle=lambda fd: 555 + fd))
    import ctypes

    monkeypatch.setattr(ctypes, "WinDLL", lambda *_a, **_kw: fake_kernel32, raising=False)

    try:
        main_mod._redirect_native_stderr(fake_handle)
        assert dup_calls == [2]
        assert main_mod._ORIG_STDERR_FD == 77
        assert dup2_calls[-1] == (fake_handle.fileno(), 2)
        assert set_std_calls[-1] == ((-12 & 0xFFFFFFFF), 557)

        main_mod._release_previous_fatal_handle(fake_handle)
        assert dup2_calls[-1] == (77, 2)
        assert set_std_calls[-1] == ((-12 & 0xFFFFFFFF), 557)
        assert fake_handle.closed
    finally:
        if not fake_handle.closed:
            fake_handle.close()
