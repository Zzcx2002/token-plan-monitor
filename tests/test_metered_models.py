from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from token_plan_monitor.metered_models import (
    FxConversionConfig,
    MeteredAccountConfig,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    MeteredProxyConfig,
    OfficialDailyBill,
    PointsBalance,
    TokenUsageBreakdown,
)
from token_plan_monitor.models import ConfigurationError
from token_plan_monitor.storage import Storage


class _MemoryKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.store[(service, username)] = value

    def delete_password(self, service: str, username: str) -> None:
        self.store.pop((service, username), None)


def test_decimal_and_points_roundtrip():
    now = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    pb = PointsBalance("平台积分", Decimal("12500.5"), Decimal("20000"), unit="积分", expires_at=now)
    bal = MeteredBalance(
        currency="RMB",
        total_available=Decimal("100.25"),
        cash_balance=Decimal("80.25"),
        granted_balance=Decimal("20.00"),
        points=(pb,),
        queried_at=now,
        is_available=True,
    )
    assert bal.currency == "CNY"
    restored = MeteredBalance.from_dict(bal.to_dict())
    assert restored == bal
    assert restored.points[0].remaining == Decimal("12500.5")


def test_preferences_validation_and_tolerant_load(tmp_path):
    with pytest.raises(ConfigurationError):
        MeteredProxyConfig(port=80)
    with pytest.raises(ConfigurationError):
        MeteredAccountConfig(account_id="BAD ID", provider="deepseek", label="test")

    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    # Malformed account entry shouldn't wipe valid entries
    raw = {
        "schema_version": 1,
        "accounts": [
            {"account_id": "ds-main", "provider": "deepseek", "label": "DeepSeek"},
            {"account_id": "BAD", "provider": "deepseek", "label": "Broken"},
        ],
        "proxy": {"enabled": True, "port": 19000},
        "fx": {"enabled": True, "target_currency": "CNY", "rates": {"USD": "7.20"}},
    }
    storage._write_json(storage.metered_path, raw)
    loaded = storage.load_metered_preferences()
    assert len(loaded.accounts) == 1
    assert loaded.accounts[0].account_id == "ds-main"
    assert loaded.proxy.enabled is True
    assert loaded.proxy.port == 19000
    assert loaded.fx.rate_map()["USD"] == Decimal("7.20")


def test_storage_events_bills_and_secrets_isolation(tmp_path):
    kr = _MemoryKeyring()
    storage = Storage(data_dir=tmp_path, keyring_backend=kr)
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

    ev = MeteredLedgerEvent(
        event_id="px-abc",
        timestamp=now,
        account_id="mimo-main",
        provider="xiaomi_mimo",
        model="mimo-v2.6-pro",
        usage=TokenUsageBreakdown(1000, 500, 200, 0, 0, 1),
        estimated_cost=Decimal("0.012"),
        cache_saved_cost=Decimal("0.0006"),
        currency="CNY",
    )
    storage.append_metered_event(ev)
    loaded_events = storage.load_metered_events("mimo-main", since=now - timedelta(hours=1))
    assert loaded_events == [ev]

    bill = OfficialDailyBill(
        date="2026-12-01",
        account_id="mimo-main",
        model="mimo-v2.6-pro",
        usage=TokenUsageBreakdown(1000, 500, 200, 0, 0, 1),
        actual_cost=Decimal("0.011"),
        currency="CNY",
    )
    storage.save_official_bills("mimo-main", [bill])
    bills, _ = storage.load_official_bills("mimo-main")
    assert bills == [bill]

    storage.save_metered_secret("mimo-main", "api_key", "sk-secret-123")
    assert storage.load_metered_secret("mimo-main", "api_key") == "sk-secret-123"
    # Secrets never hit disk JSON
    assert "sk-secret-123" not in str(list(tmp_path.rglob("*")))
    storage.delete_metered_secrets("mimo-main")
    assert storage.load_metered_secret("mimo-main", "api_key") is None
