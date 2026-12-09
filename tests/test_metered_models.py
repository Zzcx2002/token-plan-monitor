from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from token_plan_monitor.core.models import ConfigurationError
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredProxyConfig,
    OfficialDailyBill,
    PointsBalance,
    TokenUsageBreakdown,
)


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
    for file_path in tmp_path.rglob("*"):
        if file_path.is_file():
            assert "sk-secret-123" not in file_path.read_text(encoding="utf-8", errors="ignore")
    storage.delete_metered_secrets("mimo-main")
    assert storage.load_metered_secret("mimo-main", "api_key") is None


def test_token_usage_cache_hit_ratio_disjoint_reasoning_and_fx_usd():
    from token_plan_monitor.metered.models import FxConversionConfig, OfficialDailyBill, TokenUsageBreakdown

    usage = TokenUsageBreakdown(
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=200,
        cache_write_tokens=100,
        reasoning_tokens=120,
    )
    assert usage.cache_hit_ratio == pytest.approx(200 / 400)
    # Disjoint reasoning_tokens > output_tokens are added to total_tokens
    assert usage.total_tokens == 100 + 50 + 200 + 100 + 120

    with pytest.raises(ValueError):
        OfficialDailyBill(
            date="2026-99-99",
            account_id="acct",
            model="m",
            usage=TokenUsageBreakdown(),
            actual_cost=Decimal("1"),
        )

    fx = FxConversionConfig.from_dict({"enabled": True, "target_currency": "USD"})
    assert fx.target_currency == "USD"
    assert fx.rate_map().get("CNY") == Decimal("0.14")


def test_storage_rollup_pruning_since_prefilter_and_corrupt_backup(tmp_path, monkeypatch):
    import token_plan_monitor.metered.storage as m_storage
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.metered.models import MeteredLedgerEvent, TokenUsageBreakdown

    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    storage.metered_path.parent.mkdir(parents=True, exist_ok=True)
    storage.metered_path.write_text("{corrupt json", encoding="utf-8")
    prefs = storage.load_metered_preferences()
    assert prefs.accounts == ()
    assert storage.metered_path.with_suffix(".json.bak").is_file()

    monkeypatch.setattr(m_storage, "METERED_MAX_EVENTS_PER_MONTH_FILE", 3)
    base_ts = datetime.now(UTC) - timedelta(hours=2)
    for idx in range(5):
        storage.append_metered_event(
            MeteredLedgerEvent(
                event_id=f"ev-{idx}",
                timestamp=base_ts + timedelta(minutes=idx),
                account_id="acct1",
                provider="deepseek",
                model="deepseek-chat",
                usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50, requests=1),
                estimated_cost=Decimal("0.10"),
                cache_saved_cost=None,
                currency="CNY",
            )
        )
    path = storage._metered_events_dir() / f"acct1.{base_ts.astimezone(UTC).strftime('%Y-%m')}.jsonl"
    storage._prune_metered_events_if_needed(path, datetime.now(UTC))
    loaded = storage.load_metered_events("acct1")
    assert sum((e.estimated_cost or Decimal("0")) for e in loaded) == Decimal("0.50")
    assert sum(e.usage.total_tokens for e in loaded) == 750

    # since month pre-filter skips older month files without reading them
    old_file = storage._metered_events_dir() / "acct1.2020-01.jsonl"
    old_file.write_text("{bad-json-that-would-fail-if-parsed\n", encoding="utf-8")
    recent = storage.load_metered_events("acct1", since=base_ts - timedelta(days=1))
    assert len(recent) == len(loaded)
