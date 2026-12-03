from __future__ import annotations

import threading
from datetime import UTC, datetime
from decimal import Decimal

from token_plan_monitor.core.models import AuthenticationError
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredBalance,
    MeteredPreferences,
    OfficialDailyBill,
    PointsBalance,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.monitor import MeteredMonitor


class _MemoryKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.store[(service, username)] = value


def test_metered_monitor_isolated_errors_and_alerts(tmp_path):
    kr = _MemoryKeyring()
    storage = Storage(data_dir=tmp_path, keyring_backend=kr)
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

    ok_cfg = MeteredAccountConfig(
        account_id="mimo-ok",
        provider="xiaomi_mimo",
        label="MiMo",
        balance_alert_threshold=Decimal("50"),
    )
    bad_cfg = MeteredAccountConfig(
        account_id="ds-bad",
        provider="deepseek",
        label="DeepSeek",
    )
    storage.save_metered_preferences(MeteredPreferences(accounts=(ok_cfg, bad_cfg)))
    storage.save_metered_secret("mimo-ok", "api_key", "sk-ok")
    storage.save_metered_secret("ds-bad", "api_key", "sk-bad")

    class _StubClient:
        def __init__(self, cfg: MeteredAccountConfig):
            self.cfg = cfg

        def fetch_balance(self):
            if self.cfg.account_id == "ds-bad":
                raise AuthenticationError("Bad Key")
            return MeteredBalance(
                currency="CNY",
                total_available=Decimal("12.00"),
                points=(PointsBalance("赠金", Decimal("2.00"), unit="CNY"),),
                queried_at=now,
            )

        def fetch_daily_bills(self, start_d, end_d):
            return (
                OfficialDailyBill(
                    date=now.astimezone().strftime("%Y-%m-%d"),
                    account_id="mimo-ok",
                    model="mimo-v2.6-pro",
                    usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
                    actual_cost=Decimal("1.50"),
                    currency="CNY",
                ),
            )

        def test_connection(self):
            return "OK"

        def close(self):
            pass

    states = []
    alerts = []
    ready = threading.Event()

    def on_state(st):
        states.append(st)
        by_id = {a.config.account_id: a for a in st.accounts}
        if (
            by_id.get("mimo-ok") and by_id["mimo-ok"].status == "ok"
            and by_id.get("ds-bad") and by_id["ds-bad"].status == "error"
        ):
            ready.set()

    mon = MeteredMonitor(
        storage,
        on_state=on_state,
        on_alert=alerts.append,
        client_factory=lambda cfg, **kw: _StubClient(cfg),
        clock=lambda: now,
    )
    mon.start()
    try:
        assert ready.wait(timeout=3.0)
        st = mon.get_state()
        by_id = {a.config.account_id: a for a in st.accounts}
        assert by_id["mimo-ok"].status == "ok"
        assert by_id["mimo-ok"].today_cost == Decimal("1.50")
        assert by_id["ds-bad"].status == "error"
        assert "Bad Key" in (by_id["ds-bad"].error or "")
        assert any(a.category == "low_balance" and a.account_id == "mimo-ok" for a in alerts)
    finally:
        mon.stop()


def test_metered_monitor_preserves_prior_month_bills_and_polls_openrouter_and_proxy_token(tmp_path):
    kr = _MemoryKeyring()
    storage = Storage(data_dir=tmp_path, keyring_backend=kr)
    # Dec 5: early-month backfill not active, prior month bills cached in November
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

    mimo_cfg = MeteredAccountConfig(
        account_id="mm-1",
        provider="xiaomi_mimo",
        label="MiMo",
        proxy_inject_key=True,
    )
    or_cfg = MeteredAccountConfig(
        account_id="or-1",
        provider="openai_compatible",
        label="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        currency="USD",
    )
    storage.save_metered_preferences(MeteredPreferences(accounts=(mimo_cfg, or_cfg)))
    storage.save_metered_secret("mm-1", "api_key", "sk-mm")
    storage.save_official_bills(
        "mm-1",
        [
            OfficialDailyBill(
                date="2026-11-28",
                account_id="mm-1",
                model="mimo-v2.6-pro",
                usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
                actual_cost=Decimal("9.99"),
                currency="CNY",
            )
        ],
    )

    class _StubClient:
        def __init__(self, cfg: MeteredAccountConfig):
            self.cfg = cfg

        def fetch_balance(self):
            if self.cfg.account_id == "or-1":
                return MeteredBalance(currency="USD", total_available=Decimal("42.00"), queried_at=now)
            return MeteredBalance(currency="CNY", total_available=Decimal("100.00"), queried_at=now)

        def fetch_daily_bills(self, start_d, end_d):
            if self.cfg.account_id == "mm-1":
                return (
                    OfficialDailyBill(
                        date="2026-12-05",
                        account_id="mm-1",
                        model="mimo-v2.6-pro",
                        usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
                        actual_cost=Decimal("2.50"),
                        currency="CNY",
                    ),
                )
            return ()

        def close(self):
            pass

    ready = threading.Event()

    def on_state(st):
        by_id = {a.config.account_id: a for a in st.accounts}
        if (
            by_id.get("mm-1") and by_id["mm-1"].status == "ok"
            and by_id.get("or-1") and by_id["or-1"].balance is not None
        ):
            ready.set()

    mon = MeteredMonitor(
        storage,
        on_state=on_state,
        client_factory=lambda cfg, **kw: _StubClient(cfg),
        clock=lambda: now,
    )
    mon.start()
    try:
        assert ready.wait(timeout=3.0)
        st = mon.get_state()
        by_id = {a.config.account_id: a for a in st.accounts}
        # OpenRouter balance was polled despite openai_compatible provider
        assert by_id["or-1"].balance.total_available == Decimal("42.00")
        # November official bill was preserved alongside December bill
        mm_dates = {b.date for b in by_id["mm-1"].daily_buckets}
        assert "2026-11-28" in mm_dates
        assert "2026-12-05" in mm_dates
        # Proxy token auto-generation works
        tok = mon.get_proxy_token()
        assert tok is not None and tok.startswith("tpm_local_")
        assert mon.get_proxy_token() == tok
    finally:
        mon.stop()
