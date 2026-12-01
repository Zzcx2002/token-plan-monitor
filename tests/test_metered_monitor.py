from __future__ import annotations

import threading
from datetime import UTC, datetime
from decimal import Decimal

from token_plan_monitor.metered_models import (
    MeteredAccountConfig,
    MeteredBalance,
    MeteredPreferences,
    OfficialDailyBill,
    PointsBalance,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered_monitor import MeteredMonitor
from token_plan_monitor.models import AuthenticationError
from token_plan_monitor.storage import Storage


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
