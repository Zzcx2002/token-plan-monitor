"""Backoff for consecutive transient metered failures and config-change cache invalidation."""
from __future__ import annotations

import time
from datetime import UTC, datetime
from decimal import Decimal

from token_plan_monitor.core.models import AuthenticationError, TransientProviderError
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredBalance,
    MeteredPreferences,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.monitor import MeteredMonitor
from token_plan_monitor.metered.polling import transient_poll_delay

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


class _MemoryKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.store[(service, username)] = value


class _ScriptedClient:
    """Client whose ``fetch_balance`` pops the next scripted item (Exception raises, else success)."""

    last_bills_truncated = False

    def __init__(self, script: list[Exception | None]) -> None:
        self._script = script

    def fetch_balance(self) -> MeteredBalance:
        item = self._script.pop(0) if self._script else None
        if item is not None:
            raise item
        return MeteredBalance(currency="CNY", total_available=Decimal("10.00"), queried_at=NOW)

    def fetch_daily_bills(self, _start_d, _end_d):
        return ()

    def close(self) -> None:
        return None


def _make_monitor(
    tmp_path, acct: MeteredAccountConfig, script: list[Exception | None]
) -> MeteredMonitor:
    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    storage.save_metered_secret(acct.account_id, "api_key", "sk-test")
    storage.save_metered_preferences(MeteredPreferences(accounts=(acct,)))
    mon = MeteredMonitor(
        storage,
        client_factory=lambda *_a, **_kw: _ScriptedClient(script),
        clock=lambda: NOW,
    )
    mon._prefs = MeteredPreferences(accounts=(acct,))
    return mon


def _poll_delay(mon: MeteredMonitor, acct: MeteredAccountConfig) -> float:
    mon._poll_one_account(acct)
    return mon._next_poll[acct.account_id] - time.monotonic()


def _assert_delay(actual: float, expected: float) -> None:
    # next_poll was stamped inside the poll; allow for elapsed wall-clock time.
    assert abs(actual - expected) < 1.0, (actual, expected)


def test_transient_backoff_never_faster_than_refresh_and_capped_at_one_hour():
    # Healthy-cadence floor: 1-minute refresh outranks the first 15s backoff step.
    assert transient_poll_delay(60.0, 1, None) == 60.0
    # Exponential ladder: failure #4 -> 15 * 2^3 = 120s, above the 60s cadence.
    assert transient_poll_delay(60.0, 4, None) == 120.0
    # Cap at one hour, and a huge failure count must not overflow the exponent.
    assert transient_poll_delay(60.0, 9, None) == 3600.0
    assert transient_poll_delay(60.0, 10_000, None) == 3600.0
    # Server hint wins over both cadence and cap.
    assert transient_poll_delay(60.0, 1, 90.0) == 90.0
    assert transient_poll_delay(60.0, 1, 7200.0) == 7200.0
    # A slow cadence still outranks a short backoff.
    assert transient_poll_delay(7200.0, 1, None) == 7200.0


def test_poll_one_account_transient_failure_uses_backoff(tmp_path):
    acct = MeteredAccountConfig(
        account_id="ds-backoff", provider="deepseek", label="DS", refresh_minutes=1
    )
    mon = _make_monitor(
        tmp_path, acct, [TransientProviderError("busy")] + [TransientProviderError("busy")] * 3
    )

    _assert_delay(_poll_delay(mon, acct), 60.0)
    assert mon._consecutive_errors["ds-backoff"] == 1
    assert mon._errors["ds-backoff"] == ("busy", "transient_provider")

    for _ in range(2):
        _poll_delay(mon, acct)
    assert mon._consecutive_errors["ds-backoff"] == 3
    # failure #4 -> 120s backoff, i.e. slower than the 60s refresh cadence.
    _assert_delay(_poll_delay(mon, acct), 120.0)
    assert mon._consecutive_errors["ds-backoff"] == 4


def test_poll_one_account_honours_retry_after_hint(tmp_path):
    acct = MeteredAccountConfig(
        account_id="ds-ra", provider="deepseek", label="DS", refresh_minutes=1
    )
    mon = _make_monitor(
        tmp_path, acct, [TransientProviderError("slow down", retry_after=90.0)]
    )
    _assert_delay(_poll_delay(mon, acct), 90.0)
    assert mon._consecutive_errors["ds-ra"] == 1


def test_poll_one_account_retry_after_beyond_backoff_cap_is_honoured(tmp_path):
    acct = MeteredAccountConfig(
        account_id="ds-ra-long", provider="deepseek", label="DS", refresh_minutes=1
    )
    mon = _make_monitor(
        tmp_path, acct, [TransientProviderError("maintenance", retry_after=7200.0)]
    )
    # Documented choice: the server hint is not clamped by the 1h backoff cap.
    _assert_delay(_poll_delay(mon, acct), 7200.0)


def test_poll_one_account_success_resets_backoff_counter(tmp_path):
    acct = MeteredAccountConfig(
        account_id="ds-reset", provider="deepseek", label="DS", refresh_minutes=1
    )
    mon = _make_monitor(
        tmp_path,
        acct,
        [
            TransientProviderError("busy"),
            None,
            TransientProviderError("busy"),
        ],
    )

    _assert_delay(_poll_delay(mon, acct), 60.0)
    assert mon._consecutive_errors["ds-reset"] == 1

    _assert_delay(_poll_delay(mon, acct), 60.0)  # success -> normal cadence
    assert "ds-reset" not in mon._consecutive_errors
    assert "ds-reset" not in mon._errors

    # Next failure restarts the ladder at step #1 (15s component, 60s cadence floor).
    _assert_delay(_poll_delay(mon, acct), 60.0)
    assert mon._consecutive_errors["ds-reset"] == 1


def test_poll_one_account_non_transient_error_keeps_normal_cadence(tmp_path):
    acct = MeteredAccountConfig(
        account_id="ds-auth", provider="deepseek", label="DS", refresh_minutes=1
    )
    mon = _make_monitor(tmp_path, acct, [AuthenticationError("bad key")])

    _assert_delay(_poll_delay(mon, acct), 60.0)
    assert "ds-auth" not in mon._consecutive_errors
    assert mon._errors["ds-auth"] == ("bad key", "authentication")


def test_update_preferences_drops_cached_bills_and_balance_on_config_change(tmp_path):
    now = NOW
    old = MeteredAccountConfig(
        account_id="acct", provider="deepseek", label="DS", base_url="https://old.example"
    )
    same = MeteredAccountConfig(
        account_id="acct", provider="deepseek", label="DS", base_url="https://old.example"
    )
    changed = MeteredAccountConfig(
        account_id="acct", provider="deepseek", label="DS", base_url="https://new.example"
    )

    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    mon = MeteredMonitor(storage, clock=lambda: now)
    mon._prefs = MeteredPreferences(accounts=(old,))
    mon._bills["acct"] = [
        OfficialDailyBill(
            date="2026-12-01",
            account_id="acct",
            model="deepseek-chat",
            usage=TokenUsageBreakdown(10, 5, 0, 0, 0, 1),
            actual_cost=Decimal("5.00"),
            currency="CNY",
        )
    ]
    mon._bills_truncated["acct"] = True
    mon._balances["acct"] = MeteredBalance(
        currency="CNY", total_available=Decimal("99.00"), queried_at=now
    )
    mon._consecutive_errors["acct"] = 3
    mon._last_sync["acct"] = now
    mon._rebuild_state(evaluate_alerts=False)

    # Unchanged config keeps the in-memory caches (and does not force a poll).
    mon.update_preferences(MeteredPreferences(accounts=(same,)))
    assert mon._bills["acct"]
    assert mon._balances["acct"].total_available == Decimal("99.00")
    assert "acct" not in mon._pending_accounts

    # A base_url flip under the same account_id must drop every stale cache.
    mon.update_preferences(MeteredPreferences(accounts=(changed,)))
    assert "acct" not in mon._bills
    assert "acct" not in mon._bills_truncated
    assert "acct" not in mon._balances
    assert "acct" not in mon._consecutive_errors
    assert "acct" not in mon._last_sync
    # The forced re-poll is staged, bypassing the old next_poll deadline.
    assert "acct" in mon._pending_accounts
    assert "acct" not in mon._next_poll

    state = mon.get_state()
    acct_state = next(a for a in state.accounts if a.config.account_id == "acct")
    assert acct_state.balance is None
    assert acct_state.daily_buckets == ()
    assert acct_state.status == "empty"
