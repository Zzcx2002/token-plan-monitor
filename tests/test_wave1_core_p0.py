"""Wave 1A regression tests: concurrency, locks, credentials, warnings, and startup logging."""
from __future__ import annotations

import json
import sys
import threading
import time
import warnings
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from token_plan_monitor.core.history import QuotaSource
from token_plan_monitor.core.models import (
    DEFAULT_REGION,
    PROVIDER_BAILIAN,
    PROVIDER_VOLCENGINE,
    Credentials,
    PlanAccountConfig,
    Settings,
)
from token_plan_monitor.core.plan_profiles import default_account_id
from token_plan_monitor.core.storage import KEYRING_SERVICE, Storage


class _FakeKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.values[(service, username)] = value

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


def test_hydrate_monitor_startup_skips_config_lock_when_stopped() -> None:
    from token_plan_monitor.core.plan_poll_runner import hydrate_monitor_startup

    stop_event = threading.Event()
    wake_event = threading.Event()
    config_lock = threading.Lock()
    config_lock.acquire()

    monitor = SimpleNamespace(
        storage=object(),
        _config_lock=config_lock,
        _lock=threading.Lock(),
        _hydrated=threading.Event(),
        _publish=MagicMock(),
    )

    def fake_hydrate(_storage, _trends_fn, *, settings):
        stop_event.set()
        return settings, {}

    done = threading.Event()

    def worker() -> None:
        hydrate_monitor_startup(
            monitor,
            stop_event,
            wake_event,
            Settings(),
            hydrate_fn=fake_hydrate,
            merge_fn=lambda *a, **k: (Settings(), {}),
            trends_fn=lambda *a, **k: (),
        )
        done.set()

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    try:
        assert done.wait(timeout=1.5), "hydrate_monitor_startup deadlocked on _config_lock after stop"
        monitor._publish.assert_not_called()
    finally:
        config_lock.release()


def test_monitor_stop_releases_config_lock_before_join(tmp_path: Path) -> None:
    from token_plan_monitor.core.monitor import UsageMonitor

    storage = Storage(data_dir=tmp_path, keyring_backend=_FakeKeyring())
    monitor = UsageMonitor(storage=storage, client_factory=MagicMock())
    entered_lock = threading.Event()
    proceed = threading.Event()

    def worker() -> None:
        proceed.wait(timeout=2.0)
        with monitor._config_lock:
            entered_lock.set()

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    with monitor._lock:
        monitor._thread = t
    proceed.set()
    monitor.stop(timeout=1.5)
    assert entered_lock.is_set()
    assert monitor._thread is None


def test_monitor_stop_keeps_thread_ref_on_join_timeout(tmp_path: Path) -> None:
    from token_plan_monitor.core.monitor import UsageMonitor

    storage = Storage(data_dir=tmp_path, keyring_backend=_FakeKeyring())
    monitor = UsageMonitor(storage=storage, client_factory=MagicMock())
    release = threading.Event()
    t = threading.Thread(target=lambda: release.wait(timeout=2.0), daemon=True)
    t.start()
    try:
        with monitor._lock:
            monitor._thread = t
        monitor.stop(timeout=0.02)
        assert monitor._thread is t
    finally:
        release.set()
        t.join(timeout=1.0)


def test_apply_slot_outcomes_does_not_clear_in_flight_on_stale_job() -> None:
    from token_plan_monitor.core.plan_account_sync import apply_slot_outcomes

    acct = PlanAccountConfig(
        account_id="acct_1",
        label="Acct 1",
        provider=PROVIDER_VOLCENGINE,
        region=DEFAULT_REGION,
    )
    src_volc = QuotaSource(provider=PROVIDER_VOLCENGINE, region=DEFAULT_REGION, account="0123456789ab")
    src_bail = QuotaSource(provider=PROVIDER_BAILIAN, region=DEFAULT_REGION, account="0123456789ab")
    slot = SimpleNamespace(
        account=acct,
        source=src_volc,
        slot_revision=2,
        in_flight=True,
        attempt_id=0,
    )
    stale_rev_job = SimpleNamespace(
        account=acct,
        source=src_volc,
        slot_revision=1,
        previous_by_plan={},
    )
    stale_src_job = SimpleNamespace(
        account=acct,
        source=src_bail,
        slot_revision=2,
        previous_by_plan={},
    )
    apply_slot_outcomes(
        {"acct_1": slot},
        [
            (stale_rev_job, None, RuntimeError("old"), None, {}, ()),
            (stale_src_job, None, RuntimeError("wrong src"), None, {}, ()),
        ],
        settings=Settings(),
        revision=2,
        now_dt=datetime.now(UTC),
        now_mono=time.monotonic(),
        source_alerts={},
    )
    assert slot.in_flight is True
    assert slot.attempt_id == 0


def test_commit_monitor_snapshot_holds_revision_lock_during_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from token_plan_monitor.core import plan_poll_runner

    seen_locked: list[bool] = []
    rev_lock = threading.Lock()
    monitor = SimpleNamespace(_revision_lock=rev_lock, _slot_revisions={"a": 3}, _committed_revision=3)

    def fake_replace(src: Path, dst: Path, *, retries: int = 6) -> None:
        seen_locked.append(rev_lock.locked())

    monkeypatch.setattr(plan_poll_runner, "atomic_replace", fake_replace)
    assert plan_poll_runner.commit_monitor_snapshot(
        monitor, 3, tmp_path / "tmp", tmp_path / "dst", account_id="a"
    )
    assert seen_locked == [True]
    assert not plan_poll_runner.commit_monitor_snapshot(
        monitor, 2, tmp_path / "tmp", tmp_path / "dst", account_id="a"
    )
    assert len(seen_locked) == 1


def test_unified_settings_lock_and_symlink_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from token_plan_monitor.agent.hook_install import _config_lock
    from token_plan_monitor.core import claude_code as cc
    from token_plan_monitor.core.claude_code import ClaudeApplyRequest, ClaudeConfigError

    data_dir = tmp_path / "data"
    monkeypatch.setattr("token_plan_monitor.core.paths.data_directory", lambda: data_dir)

    settings_path = tmp_path / "claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    req = ClaudeApplyRequest(
        provider=PROVIDER_BAILIAN,
        api_key="test-key",
        base_url="https://coding.dashscope.aliyuncs.com/apps/anthropic",
        model="qwen3-coder-plus",
    )
    cc.apply_request(req, settings_path, clock=lambda: 1000.0)
    locks = list((data_dir / "locks").glob("*.lock"))
    assert len(locks) == 1

    with _config_lock(settings_path):
        assert list((data_dir / "locks").glob("*.lock")) == locks

    if hasattr(os_sym := __import__("os"), "symlink"):
        real_target = tmp_path / "real.json"
        real_target.write_text("{}", encoding="utf-8")
        sym = tmp_path / "sym_settings.json"
        try:
            os_sym.symlink(real_target, sym)
        except OSError:
            return
        with pytest.raises(ClaudeConfigError):
            cc.apply_request(req, sym, clock=lambda: 1001.0)
        assert cc.mark_onboarding_completed(sym, clock=lambda: 1001.0) is False


def test_windows_scoped_credentials_atomic_json_and_legacy_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    ring = _FakeKeyring()
    storage = Storage(data_dir=tmp_path, keyring_backend=ring)
    creds = Credentials("ak_win", "sk_win")

    storage.save_credentials(creds, PROVIDER_BAILIAN, account_id="acct_win")
    raw = ring.values.get((KEYRING_SERVICE, "plan:acct_win:credentials"))
    assert raw is not None
    assert json.loads(raw) == {"ak": "ak_win", "sk": "sk_win"}
    assert (KEYRING_SERVICE, "plan:acct_win:ak") not in ring.values
    assert (KEYRING_SERVICE, "plan:acct_win:sk") not in ring.values
    assert storage.load_credentials(PROVIDER_BAILIAN, account_id="acct_win") == creds

    ring.values.clear()
    ring.values[(KEYRING_SERVICE, "plan:acct_win:ak")] = "legacy_ak"
    ring.values[(KEYRING_SERVICE, "plan:acct_win:sk")] = "legacy_sk"
    assert storage.load_credentials(PROVIDER_BAILIAN, account_id="acct_win") == Credentials(
        "legacy_ak", "legacy_sk"
    )

    ring.values[(KEYRING_SERVICE, "plan:acct_win:credentials")] = raw
    storage.delete_credentials(PROVIDER_BAILIAN, account_id="acct_win")
    assert (KEYRING_SERVICE, "plan:acct_win:credentials") not in ring.values
    assert (KEYRING_SERVICE, "plan:acct_win:ak") not in ring.values
    assert (KEYRING_SERVICE, "plan:acct_win:sk") not in ring.values


def test_prepare_saved_accounts_rollback_uses_old_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from token_plan_monitor.core.plan_account_sync import prepare_saved_accounts

    monkeypatch.setattr(sys, "platform", "win32")
    ring = _FakeKeyring()
    storage = Storage(data_dir=tmp_path, keyring_backend=ring)
    old_id = default_account_id(PROVIDER_VOLCENGINE)
    old_creds = Credentials("old_ak", "old_sk")
    storage.save_credentials(old_creds, PROVIDER_VOLCENGINE, account_id=old_id)

    old_acct = PlanAccountConfig(
        account_id=old_id, label="Old", provider=PROVIDER_VOLCENGINE, region=DEFAULT_REGION
    )
    new_acct = PlanAccountConfig(
        account_id=old_id, label="New", provider=PROVIDER_BAILIAN, region=DEFAULT_REGION
    )
    old_settings = Settings(provider=PROVIDER_VOLCENGINE, accounts=(old_acct,), active_target_id=old_id)
    monkeypatch.setattr(storage, "save_settings", lambda _s: (_ for _ in ()).throw(OSError("disk full")))

    with pytest.raises(OSError, match="disk full"):
        prepare_saved_accounts(
            storage,
            old_settings,
            {},
            (new_acct,),
            credentials_updates={old_id: Credentials("new_ak", "new_sk")},
            deleted_account_ids=(),
            active_target_id=old_id,
            next_rev=2,
            trends_fn=lambda *a, **k: (),
        )
    assert storage.load_credentials(PROVIDER_VOLCENGINE, account_id=old_id) == old_creds


def test_storage_default_data_dir_is_lazy(monkeypatch: pytest.MonkeyPatch) -> None:
    import token_plan_monitor.core.storage as storage_mod

    called = {"count": 0}
    monkeypatch.setattr(
        storage_mod,
        "data_directory",
        lambda: (called.__setitem__("count", called["count"] + 1) or Path("dummy")),
    )
    assert called["count"] == 0
    assert storage_mod.DEFAULT_DATA_DIR == Path("dummy")
    assert called["count"] == 1


def test_antigravity_suppresses_loopback_insecure_request_warning() -> None:
    from urllib3.exceptions import InsecureRequestWarning

    from token_plan_monitor.providers.antigravity import (
        _call_connect_rpc_via_session,
        _create_loopback_session,
    )
    from token_plan_monitor.providers.antigravity_discovery import LocalServerEndpoint

    class _FakeConn:
        is_closed = False
        is_verified = False
        proxy_is_verified = False
        host = "127.0.0.1"

    session = _create_loopback_session()
    pool = session.get_adapter("https://127.0.0.1:12345").poolmanager.connection_from_url(
        "https://127.0.0.1:12345"
    )
    # Must NOT mutate urllib3's global pool_classes_by_scheme for other Sessions.
    import requests as req_mod
    from urllib3.connectionpool import HTTPSConnectionPool

    normal_pool = req_mod.Session().get_adapter("https://example.com").poolmanager.connection_from_url(
        "https://example.com"
    )
    assert type(normal_pool) is HTTPSConnectionPool
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        pool._validate_conn(_FakeConn())
        assert not [w for w in caught if issubclass(w.category, InsecureRequestWarning)]

    # Verify _call_connect_rpc_via_session does not mutate global warnings.filters during I/O.
    filters_snapshot = list(warnings.filters)

    class _FakeResp:
        status_code = 200
        content = b"{}"

        def close(self) -> None:
            pass

    class _FakeSession:
        def post(self, *args, **kwargs):
            assert list(warnings.filters) == filters_snapshot
            return _FakeResp()

    endpoint = LocalServerEndpoint(
        host="127.0.0.1", scheme="https", port=12345, csrf_token="tok", pid=1
    )
    status, raw = _call_connect_rpc_via_session(
        _FakeSession(), endpoint, "https://127.0.0.1:12345/rpc", b"{}", {}, timeout=1.0
    )
    assert status == 200 and raw == b"{}"


def test_main_logs_single_instance_acquire_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    import token_plan_monitor.__main__ as entry
    import token_plan_monitor.core.instance as inst_mod

    configured: list[bool] = []
    shown: list[Exception] = []

    class _BrokenInstance:
        def acquire(self) -> bool:
            raise RuntimeError("lock probe failed")

        def release(self) -> None:
            pass

    monkeypatch.setattr(sys, "argv", ["token-plan-monitor"])
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(inst_mod, "SingleInstance", _BrokenInstance)
    monkeypatch.setattr(entry, "configure_logging", lambda: configured.append(True))
    monkeypatch.setattr(entry, "_show_startup_error", lambda exc: shown.append(exc))

    with pytest.raises(RuntimeError, match="lock probe failed"):
        entry.main()
    assert configured == [True]
    assert len(shown) == 1
