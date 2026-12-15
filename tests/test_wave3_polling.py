"""Wave 3: parallel metered account polling (B7) and adaptive idle wait (C3)."""
from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from decimal import Decimal

from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredBalance,
    MeteredLogReaderConfig,
    MeteredPreferences,
)
from token_plan_monitor.metered.monitor import MeteredMonitor

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


class _MemoryKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.store[(service, username)] = value


class _RecordingFactory:
    """Fake client factory that records fetch order/thread and can block.

    ``barrier`` makes concurrent fetches rendezvous, so a sequential implementation
    fails loudly instead of silently passing. ``gates`` block individual accounts
    to exercise stop-mid-batch behavior.
    """

    def __init__(
        self,
        balances: dict[str, Decimal],
        *,
        barrier: threading.Barrier | None = None,
        gates: dict[str, threading.Event] | None = None,
    ) -> None:
        self.balances = balances
        self.barrier = barrier
        self.gates = gates or {}
        self.lock = threading.Lock()
        self.started: list[str] = []
        self.fetched: list[str] = []
        self.thread_idents: dict[str, int] = {}

    def __call__(self, cfg: MeteredAccountConfig, **_kwargs) -> _RecordingClient:
        return _RecordingClient(self, cfg)


class _RecordingClient:
    last_bills_truncated = False

    def __init__(self, owner: _RecordingFactory, cfg: MeteredAccountConfig) -> None:
        self.owner = owner
        self.cfg = cfg

    def fetch_balance(self) -> MeteredBalance:
        owner = self.owner
        with owner.lock:
            owner.started.append(self.cfg.account_id)
            owner.thread_idents[self.cfg.account_id] = threading.get_ident()
        if owner.barrier is not None:
            owner.barrier.wait(timeout=5.0)
        gate = owner.gates.get(self.cfg.account_id)
        if gate is not None:
            gate.wait(timeout=5.0)
        with owner.lock:
            owner.fetched.append(self.cfg.account_id)
        return MeteredBalance(
            currency="CNY",
            total_available=owner.balances[self.cfg.account_id],
            queried_at=NOW,
        )

    def fetch_daily_bills(self, _start_d, _end_d):
        return ()

    def close(self) -> None:
        return None


def _accounts(*ids: str) -> tuple[MeteredAccountConfig, ...]:
    return tuple(
        MeteredAccountConfig(account_id=acct_id, provider="deepseek", label=acct_id.upper())
        for acct_id in ids
    )


def _make_monitor(
    tmp_path, accounts: tuple[MeteredAccountConfig, ...], factory
) -> MeteredMonitor:
    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    for acct in accounts:
        storage.save_metered_secret(acct.account_id, "api_key", "sk-test")
    storage.save_metered_preferences(MeteredPreferences(accounts=accounts))
    mon = MeteredMonitor(storage, client_factory=factory, clock=lambda: NOW)
    mon._prefs = MeteredPreferences(accounts=accounts)
    return mon


def _spy_publish(mon: MeteredMonitor) -> list[object]:
    publishes: list[object] = []
    mon._publish = lambda: publishes.append(mon.get_state())  # type: ignore[method-assign]
    return publishes


def _state_by_id(mon: MeteredMonitor) -> dict[str, object]:
    return {acct.config.account_id: acct for acct in mon.get_state().accounts}


def test_parallel_two_due_accounts_poll_concurrently_and_publish_once(tmp_path):
    accounts = _accounts("para", "parb")
    factory = _RecordingFactory(
        {"para": Decimal("10.00"), "parb": Decimal("20.00")},
        barrier=threading.Barrier(2),
    )
    mon = _make_monitor(tmp_path, accounts, factory)
    publishes = _spy_publish(mon)
    main_ident = threading.get_ident()

    mon._poll_due_accounts()

    assert sorted(factory.fetched) == ["para", "parb"]
    # Both fetches reached the barrier, so they overlapped in time.
    assert set(factory.thread_idents) == {"para", "parb"}
    worker_idents = set(factory.thread_idents.values())
    assert len(worker_idents) == 2
    assert main_ident not in worker_idents

    by_id = _state_by_id(mon)
    assert by_id["para"].balance.total_available == Decimal("10.00")
    assert by_id["parb"].balance.total_available == Decimal("20.00")
    # No cross-account bleed in the bookkeeping dicts.
    assert mon._balances["para"].total_available == Decimal("10.00")
    assert mon._balances["parb"].total_available == Decimal("20.00")
    assert mon._errors == {}
    assert mon._refreshing_accounts == set()
    assert mon._next_poll["para"] > time.monotonic()
    assert mon._next_poll["parb"] > time.monotonic()

    # One batched rebuild/publish for the whole batch, not one per account.
    assert len(publishes) == 1


def test_single_due_account_keeps_the_sequential_direct_path(tmp_path):
    accounts = _accounts("solo")
    factory = _RecordingFactory({"solo": Decimal("7.50")})
    mon = _make_monitor(tmp_path, accounts, factory)
    publishes = _spy_publish(mon)
    caller_ident = threading.get_ident()

    mon._poll_due_accounts()

    assert factory.fetched == ["solo"]
    # The direct path runs in the caller (monitor) thread, not a worker.
    assert factory.thread_idents["solo"] == caller_ident
    assert _state_by_id(mon)["solo"].balance.total_available == Decimal("7.50")
    # poll_one_account still rebuilds and publishes immediately for this path.
    assert len(publishes) == 1


def test_stop_mid_batch_returns_promptly_and_skips_publish(tmp_path):
    accounts = _accounts("stopa", "stopb", "stopc")
    gates = {acct.account_id: threading.Event() for acct in accounts}
    factory = _RecordingFactory(
        {acct.account_id: Decimal("5.00") for acct in accounts}, gates=gates
    )
    mon = _make_monitor(tmp_path, accounts, factory)
    publishes = _spy_publish(mon)
    failures: list[BaseException] = []

    def run_poll() -> None:
        try:
            mon._poll_due_accounts()
        except BaseException as exc:  # pragma: no cover - asserted below
            failures.append(exc)

    runner = threading.Thread(target=run_poll, name="test-poll-runner", daemon=True)
    runner.start()
    deadline = time.monotonic() + 3.0
    while len(factory.started) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(factory.started) >= 2

    mon._stop.set()
    runner.join(timeout=3.0)
    assert not runner.is_alive()
    assert failures == []
    assert publishes == []

    # Let the blocked workers finish so their bookkeeping lands before teardown.
    for gate in gates.values():
        gate.set()
    deadline = time.monotonic() + 3.0
    while mon._refreshing_accounts and time.monotonic() < deadline:
        time.sleep(0.01)
    assert mon._refreshing_accounts == set()


def test_idle_wait_doubles_up_to_the_sixty_second_cap(tmp_path):
    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    mon = MeteredMonitor(storage, clock=lambda: NOW)
    mon._prefs = MeteredPreferences(
        accounts=(), log_reader=MeteredLogReaderConfig(enabled=False)
    )

    waits = [mon._next_wait_timeout() for _ in range(6)]

    assert waits == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0]
    assert mon._idle_streak == 4


def test_idle_streak_resets_on_pending_accounts_and_real_deadlines(tmp_path):
    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    mon = MeteredMonitor(storage, clock=lambda: NOW)
    mon._prefs = MeteredPreferences(
        accounts=(), log_reader=MeteredLogReaderConfig(enabled=False)
    )
    mon._next_wait_timeout()
    mon._next_wait_timeout()
    assert mon._idle_streak == 2

    # Pending accounts still force an immediate wake and clear the streak.
    mon._pending_accounts.add("queued")
    assert mon._next_wait_timeout() == 0.0
    assert mon._idle_streak == 0
    mon._pending_accounts.clear()
    assert mon._next_wait_timeout() == 5.0

    # The log-poll deadline stays exact and resets the streak.
    mon._next_wait_timeout()
    mon._idle_streak = 2
    mon._prefs = MeteredPreferences(
        accounts=(), log_reader=MeteredLogReaderConfig(enabled=True)
    )
    mon._next_log_poll = time.monotonic() + 3.0
    timeout = mon._next_wait_timeout()
    assert 2.8 <= timeout <= 3.0
    assert mon._idle_streak == 0

    # The dirty-reconcile coalescing deadline stays exact and resets the streak.
    mon._prefs = MeteredPreferences(
        accounts=(), log_reader=MeteredLogReaderConfig(enabled=False)
    )
    mon._dirty_reconcile = True
    mon._dirty_deadline = time.monotonic() + 2.5
    mon._idle_streak = 3
    timeout = mon._next_wait_timeout()
    assert 2.3 <= timeout <= 2.5
    assert mon._idle_streak == 0

    # An account poll deadline stays exact and resets the streak.
    acct = MeteredAccountConfig(account_id="idle-acct", provider="deepseek", label="Idle")
    mon._prefs = MeteredPreferences(
        accounts=(acct,), log_reader=MeteredLogReaderConfig(enabled=False)
    )
    mon._dirty_reconcile = False
    mon._dirty_deadline = None
    mon._next_poll[acct.account_id] = time.monotonic() + 7.0
    timeout = mon._next_wait_timeout()
    assert 6.8 <= timeout <= 7.0
    assert mon._idle_streak == 0
