"""Regression tests for Wave 1A core P0 fixes."""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from token_plan_monitor.agent.activity import AgentPreferences
from token_plan_monitor.core import atomic_io, paths
from token_plan_monitor.core.alerts import evaluate
from token_plan_monitor.core.history import QuotaSource, entry_from_snapshot
from token_plan_monitor.core.history_chart import MAX_RESET_MARKS, build_chart, history_kpi_summary, split_cycles
from token_plan_monitor.core.models import (
    AlertSettings,
    AuthenticationError,
    ConfigurationError,
    Credentials,
    NetworkError,
    QuotaWindow,
    Settings,
    UsageSnapshot,
    WidgetPreferences,
)
from token_plan_monitor.core.monitor import UsageMonitor
from token_plan_monitor.core.plan_account_sync import apply_slot_outcomes, mark_due_slots_for_wake
from token_plan_monitor.core.plan_monitor_helper import PollJob, build_slot_for_account
from token_plan_monitor.core.plan_profiles import PlanAccountConfig, target_id_for
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.core.trends import compute_trend, is_reset_boundary


class FakeKeyring:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}
        self.deleted: list[str] = []

    def get_password(self, service: str, username: str) -> str | None:
        return self.items.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.items[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.deleted.append(username)
        self.items.pop((service, username), None)


def _snap(
    used: float = 20.0,
    *,
    plan_type: str = "agent_plan",
    queried_at: datetime | None = None,
    reset_at: datetime | None = None,
) -> UsageSnapshot:
    now = queried_at or datetime.now(UTC)
    return UsageSnapshot(
        plan_type=plan_type,
        plan_name=plan_type,
        windows=(QuotaWindow("five_hour", used, reset_at=reset_at),),
        queried_at=now,
    )


def _wait_for(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Timed out waiting for condition")


# ---------------------------------------------------------------------------
# 1. core/monitor.py
# ---------------------------------------------------------------------------


def test_update_preferences_merges_and_respects_persist(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    accounts = (
        PlanAccountConfig(account_id="acct_a", provider="volcengine", region="cn-beijing"),
        PlanAccountConfig(account_id="acct_b", provider="bailian", region="cn-beijing"),
    )
    initial = Settings(
        provider="volcengine",
        region="cn-beijing",
        refresh_minutes=5,
        accounts=accounts,
        active_target_id=target_id_for("acct_b", None),
        overview_mode="single",
    )
    storage.save_settings(initial)

    mon = UsageMonitor(storage)
    with mon._lock:
        mon._settings = initial

    # persist=False updates in-memory settings without writing disk
    mon.update_preferences(refresh_minutes=15, persist=False)
    assert mon._settings.refresh_minutes == 15
    assert mon._settings.accounts == accounts
    assert mon._settings.active_target_id == target_id_for("acct_b", None)
    assert mon._settings.overview_mode == "single"
    assert storage.load_settings().refresh_minutes == 5

    # persist=True writes merged settings while preserving accounts/view
    new_alert = AlertSettings(enabled=True, threshold_percent=25)
    mon.update_preferences(alert=new_alert, persist=True)
    saved = storage.load_settings()
    assert saved.refresh_minutes == 15
    assert saved.alert == new_alert
    assert saved.accounts == accounts
    assert saved.active_target_id == target_id_for("acct_b", None)
    assert saved.overview_mode == "single"


def test_update_configuration_query_false_skips_poll_and_preserves_view(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    calls: list[str] = []

    class RecordingClient:
        def __init__(self, settings, creds):
            calls.append(settings.region)

        def query(self):
            return _snap()

    mon = UsageMonitor(storage, client_factory=RecordingClient)
    mon.start()
    try:
        mon.update_configuration(Settings(region="cn-beijing"), Credentials("ak1", "sk1"), query=False)
        time.sleep(0.1)
        assert calls == []
        assert mon.get_state().is_refreshing is False
    finally:
        mon.stop()


def test_save_accounts_cancels_debounced_saver_under_lock(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    mon = UsageMonitor(storage)
    mon._settings_saver.schedule(lambda: None)
    assert mon._settings_saver._has_pending is True
    acct = PlanAccountConfig(account_id="acct_1", provider="volcengine", region="cn-beijing")
    mon.save_accounts([acct], credentials_updates={"acct_1": Credentials("ak", "sk")})
    assert mon._settings_saver._has_pending is False


def test_run_loop_nonblocking_and_retires_clients_after_inflight_finishes(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    a1 = PlanAccountConfig(account_id="acct_a", provider="volcengine", region="cn-beijing")
    a2 = PlanAccountConfig(account_id="acct_b", provider="volcengine", region="cn-shanghai")
    storage.save_settings(Settings(accounts=(a1, a2)))
    storage.save_credentials(Credentials("ak_a", "sk_a"), "volcengine", account_id="acct_a")
    storage.save_credentials(Credentials("ak_b", "sk_b"), "volcengine", account_id="acct_b")

    a_entered = threading.Event()
    a_release = threading.Event()
    closed_clients: list[str] = []

    class Client:
        def __init__(self, settings, creds):
            self.region = settings.region
            self.closed = False

        def query(self):
            if self.region == "cn-beijing":
                a_entered.set()
                a_release.wait(timeout=3.0)
            return _snap()

        def close(self):
            self.closed = True
            closed_clients.append(self.region)

    mon = UsageMonitor(storage, client_factory=Client)
    try:
        mon.start()
        assert a_entered.wait(timeout=2.0)
        # While acct_a is blocked, acct_b must complete without waiting for acct_a
        _wait_for(
            lambda: any(
                item.account_id == "acct_b" and item.status == "ok"
                for item in mon.get_multi_state().items
            )
        )
        # Stopping while acct_a's future is still running must NOT close acct_a's client yet
        mon.stop(timeout=0.5)
        assert "cn-beijing" not in closed_clients
    finally:
        a_release.set()
        mon.stop()
    _wait_for(lambda: "cn-beijing" in closed_clients)


def test_start_guards_against_duplicate_live_thread(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    mon = UsageMonitor(storage)
    release_thread = threading.Event()
    alive_thread = threading.Thread(target=lambda: release_thread.wait(timeout=2.0), daemon=True)
    alive_thread.start()
    try:
        with mon._lock:
            mon._thread = alive_thread
            mon._stop.set()
        mon.start()
        assert mon._thread is alive_thread
    finally:
        release_thread.set()
        alive_thread.join(timeout=1.0)


def test_source_alerts_pruned_when_slots_change(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    mon = UsageMonitor(storage)
    stale_src = QuotaSource("volcengine", "cn-beijing", "0123456789ab")
    mon._source_alerts[(stale_src, "agent_plan")] = {"five_hour": False}
    acct = PlanAccountConfig(account_id="new_acct", provider="volcengine", region="cn-beijing")
    mon.save_accounts([acct], credentials_updates={"new_acct": Credentials("ak", "sk")})
    assert (stale_src, "agent_plan") not in mon._source_alerts


# ---------------------------------------------------------------------------
# 2. core/plan_account_sync.py
# ---------------------------------------------------------------------------


def test_network_and_auth_error_backoff_and_wake_respects_backoff(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    acct = PlanAccountConfig(account_id="acct_1", provider="volcengine", region="cn-beijing")
    settings = Settings(refresh_minutes=10, accounts=(acct,))
    slot = build_slot_for_account(
        storage,
        acct,
        settings,
        revision=1,
        slot_revision=1,
        trends_fn=lambda *_: (),
        credentials=Credentials("ak", "sk"),
        load_credentials=False,
    )
    job = PollJob(
        account=acct,
        credentials=slot.credentials,
        source=slot.source,
        slot_revision=1,
        previous_by_plan={},
        client_key=("acct_1", "volcengine", "cn-beijing", slot.credentials),
        reuse_client=None,
        settings=settings,
    )
    slots = {"acct_1": slot}
    now_dt = datetime.now(UTC)

    # NetworkError gets ~30s backoff instead of 600s
    apply_slot_outcomes(
        slots,
        [(job, None, NetworkError("offline"), None, {}, ())],
        settings=settings,
        revision=1,
        now_dt=now_dt,
        now_mono=100.0,
        source_alerts={},
    )
    assert slot.consecutive_transient_failures == 1
    assert slot.next_run == pytest.approx(130.0)

    # mark_due_slots_for_wake must NOT override backoff when failures > 0
    slot.pending = False
    slot.last_attempt_at = now_dt - timedelta(hours=1)
    assert mark_due_slots_for_wake(slots, now_dt, 600.0) is False
    assert slot.pending is False

    # AuthenticationError applies progressive backoff
    apply_slot_outcomes(
        slots,
        [(job, None, AuthenticationError("bad key"), None, {}, ())],
        settings=settings,
        revision=1,
        now_dt=now_dt,
        now_mono=200.0,
        source_alerts={},
    )
    assert slot.consecutive_auth_failures == 1
    first_delay = slot.next_run - 200.0
    apply_slot_outcomes(
        slots,
        [(job, None, AuthenticationError("bad key"), None, {}, ())],
        settings=settings,
        revision=1,
        now_dt=now_dt,
        now_mono=1000.0,
        source_alerts={},
    )
    assert slot.consecutive_auth_failures == 2
    second_delay = slot.next_run - 1000.0
    assert second_delay > first_delay


# ---------------------------------------------------------------------------
# 3. core/atomic_io.py
# ---------------------------------------------------------------------------


def test_advisory_lock_with_lock_dir_and_fail_closed(tmp_path):
    untrusted_dir = tmp_path / "nonexistent_parent"
    target = untrusted_dir / "settings.json"
    lock_dir = tmp_path / "locks"

    with atomic_io.advisory_lock(target, lock_dir=lock_dir, timeout=1.0, fail_closed=True):
        assert lock_dir.is_dir()
        assert not untrusted_dir.exists()

    # Contended thread lock with fail_closed=True raises OSError on timeout
    entered = threading.Event()
    release = threading.Event()

    def hold():
        with atomic_io.advisory_lock(target, lock_dir=lock_dir, timeout=2.0):
            entered.set()
            release.wait(timeout=2.0)

    t = threading.Thread(target=hold, daemon=True)
    t.start()
    try:
        assert entered.wait(timeout=1.0)
        with pytest.raises(OSError):
            with atomic_io.advisory_lock(target, lock_dir=lock_dir, timeout=0.05, fail_closed=True):
                pass
    finally:
        release.set()
        t.join(timeout=1.0)


# ---------------------------------------------------------------------------
# 4. core/storage.py & core/paths.py
# ---------------------------------------------------------------------------


def test_corrupt_config_agent_widget_backed_up_to_bak(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    storage.config_path.write_text("{corrupt", encoding="utf-8")
    storage.agents_path.write_text("{corrupt", encoding="utf-8")
    storage.widget_path.write_text("{corrupt", encoding="utf-8")

    assert storage.load_settings() == Settings()
    assert storage.load_agent_preferences() == AgentPreferences()
    assert storage.load_widget_preferences() == WidgetPreferences()
    assert (tmp_path / "config.json.bak").exists()
    assert (tmp_path / "agents.json.bak").exists()
    assert (tmp_path / "widget.json.bak").exists()


def test_save_snapshot_writes_unified_snapshots_envelope_and_no_fsync(tmp_path, monkeypatch):
    storage = Storage(tmp_path, FakeKeyring())
    source = QuotaSource("volcengine", "cn-beijing", "0123456789ab")
    snap = _snap(33.0, plan_type="coding_plan")
    fsync_calls: list[bool] = []
    orig_write = atomic_io.atomic_write_json

    def spy_write(path, value, **kwargs):
        fsync_calls.append(kwargs.get("fsync", True))
        return orig_write(path, value, **kwargs)

    monkeypatch.setattr("token_plan_monitor.core.storage.atomic_write_json", spy_write)
    storage.save_snapshot(snap, source)
    assert fsync_calls == [False]
    raw = json.loads(storage.snapshot_path(source).read_text(encoding="utf-8"))
    assert "snapshots" in raw and "coding_plan" in raw["snapshots"]


def test_inference_key_rejected_when_unsupported_and_delete_credentials_platform_scoped(tmp_path):
    ring = FakeKeyring()
    storage = Storage(tmp_path, ring)
    with pytest.raises(ConfigurationError):
        storage.load_inference_key("antigravity")
    with pytest.raises(ConfigurationError):
        storage.save_inference_key("secret", "antigravity")

    storage.delete_credentials("volcengine", account_id="acct_1")
    if sys.platform == "darwin":
        assert ring.deleted == ["plan:acct_1:credentials"]
    else:
        assert ring.deleted == ["plan:acct_1:credentials", "plan:acct_1:ak", "plan:acct_1:sk"]


def test_paths_env_var_and_dynamic_storage_dir(tmp_path, monkeypatch):
    custom = tmp_path / "env_data"
    monkeypatch.setenv("TOKEN_PLAN_MONITOR_DATA_DIR", str(custom))
    assert paths.data_directory() == custom
    storage = Storage()
    assert storage.data_dir == custom


def test_paths_site_packages_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("TOKEN_PLAN_MONITOR_DATA_DIR", raising=False)
    monkeypatch.setattr(paths, "PROJECT_ROOT", Path("/usr/lib/python3.12/site-packages/pkg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    result = paths.data_directory(platform="win32", home=tmp_path)
    assert result == tmp_path / "LocalAppData" / "TokenPlanMonitor"


# ---------------------------------------------------------------------------
# 5. core/storage_history.py
# ---------------------------------------------------------------------------


def test_history_prune_hysteresis_avoids_rewrite_every_poll(tmp_path, monkeypatch):
    storage = Storage(tmp_path, FakeKeyring())
    base = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    monkeypatch.setattr("token_plan_monitor.core.storage.HISTORY_MAX_ROWS", 250)

    write_calls = 0
    orig_write = storage._write_history

    def spy_write(path, entries):
        nonlocal write_calls
        write_calls += 1
        return orig_write(path, entries)

    monkeypatch.setattr(storage, "_write_history", spy_write)

    # Seed 250 entries (cold_cache=True -> 0 dropped)
    seed = [entry_from_snapshot(_snap(i % 100, queried_at=base + timedelta(minutes=i)), "0123456789ab") for i in range(250)]
    storage.append_history_batch(seed, "volcengine")
    assert write_calls == 0

    # Append 10 more entries one by one: hysteresis must prevent rewriting every poll!
    for idx in range(250, 260):
        returned = storage.append_history(
            entry_from_snapshot(_snap(idx % 100, queried_at=base + timedelta(minutes=idx)), "0123456789ab"),
            "volcengine",
        )
        assert len(returned) <= 250
    assert write_calls == 0


# ---------------------------------------------------------------------------
# 6. core/history_chart.py, trends.py, alerts.py
# ---------------------------------------------------------------------------


def test_chart_geometry_preserves_true_reset_count_above_max_marks():
    base = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    entries = []
    for i in range(MAX_RESET_MARKS + 5):
        t = base + timedelta(minutes=i * 10)
        entries.append(
            entry_from_snapshot(
                _snap(50.0, queried_at=t, reset_at=t + timedelta(hours=5)),
                "0123456789ab",
            )
        )
    now = base + timedelta(hours=12)
    geom = build_chart(entries, "five_hour", now=now, range_key="24h", plot_width=600.0)
    assert geom.reset_marks == ()
    assert geom.reset_count == MAX_RESET_MARKS + 4
    summary = history_kpi_summary(geom)
    assert summary is not None
    assert summary.reset_count == MAX_RESET_MARKS + 4


def test_is_reset_boundary_tolerates_clock_jitter():
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    t1_jitter = t0 + timedelta(seconds=15)
    t2_reset = t0 + timedelta(hours=5)

    assert is_reset_boundary(t0, t1_jitter) is False
    assert is_reset_boundary(t0, t2_reset) is True

    # alerts.evaluate ignores 15s reset_at jitter
    prev = _snap(30.0, queried_at=t0, reset_at=t0 + timedelta(hours=5))
    curr = _snap(31.0, queried_at=t0 + timedelta(minutes=1), reset_at=t0 + timedelta(hours=5, seconds=15))
    events, _ = evaluate(prev, curr, AlertSettings(enabled=True, notify_on_reset=True), {}, "volcengine")
    assert events == []

    # trends._cycle_samples & history_chart.split_cycles keep jittered samples in one cycle
    e1 = entry_from_snapshot(prev, "0123456789ab")
    e2 = entry_from_snapshot(curr, "0123456789ab")
    trend = compute_trend([e1, e2], "five_hour", curr.queried_at, curr.windows[0].reset_at)
    assert trend.sample_count == 2
    geom = build_chart([e1, e2], "five_hour", now=curr.queried_at, range_key="24h", plot_width=400.0)
    assert len(split_cycles(geom.samples)) == 1


# ---------------------------------------------------------------------------
# 7. core/plan_profiles.py
# ---------------------------------------------------------------------------


def test_plan_account_config_from_dict_invalid_region_falls_back(caplog):
    with caplog.at_level("WARNING"):
        cfg = PlanAccountConfig.from_dict(
            {
                "account_id": "acct_1",
                "provider": "volcengine",
                "region": "invalid-region-99",
                "label": "Work",
            }
        )
    assert cfg.region == "cn-beijing"
    assert any("invalid-region-99" in rec.message for rec in caplog.records)
