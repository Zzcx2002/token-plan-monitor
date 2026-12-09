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


def test_metered_reuse_plan_credentials_prefers_active_configured_account_over_legacy(tmp_path):
    from token_plan_monitor.core.models import Credentials, Settings
    from token_plan_monitor.core.plan_profiles import PlanAccountConfig
    from token_plan_monitor.metered.models import METERED_PROVIDER_VOLCENGINE

    kr = _MemoryKeyring()
    storage = Storage(data_dir=tmp_path, keyring_backend=kr)
    stale_legacy = Credentials("AKLT-stale-legacy", "stale-sk")
    acct_a_creds = Credentials("AKLT-acct-a", "sk-a")
    acct_b_creds = Credentials("AKLT-acct-b", "sk-b")

    # Populate stale legacy slot + two configured multi-plan accounts (with acct_b active)
    storage.save_credentials(stale_legacy, "volcengine")
    acct_a = PlanAccountConfig("volc_a", "volcengine", "cn-beijing", "账号A", True, "all")
    acct_b = PlanAccountConfig("volc_b", "volcengine", "cn-beijing", "账号B", True, "all")
    storage.save_credentials(acct_a_creds, "volcengine", account_id="volc_a")
    storage.save_credentials(acct_b_creds, "volcengine", account_id="volc_b")
    storage.save_settings(Settings(accounts=(acct_a, acct_b), active_target_id="volc_b:coding_plan"))

    mm = MeteredMonitor(storage)
    cfg = MeteredAccountConfig(
        account_id="m_volc",
        provider=METERED_PROVIDER_VOLCENGINE,
        label="按量方舟",
        reuse_plan_credentials=True,
    )
    key, creds = mm._resolve_secrets(cfg)
    assert key is None and creds == acct_b_creds

    # When active_target_id points to another provider, picks first enabled matching account (NOT stale legacy!)
    storage.save_settings(Settings(accounts=(acct_a, acct_b), active_target_id="bailian_1:token_plan"))
    key, creds = mm._resolve_secrets(cfg)
    assert key is None and creds == acct_a_creds

    # When settings.accounts is empty, falls back to bare legacy credentials.
    storage.save_settings(Settings(accounts=()))
    key, creds = mm._resolve_secrets(cfg)
    assert key is None and creds == stale_legacy


def test_metered_storage_rollup_dedup_rewrite_and_vault_lock(tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta
    from decimal import Decimal

    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.metered import storage as m_storage
    from token_plan_monitor.metered.models import MeteredLedgerEvent, TokenUsageBreakdown

    monkeypatch.setattr(m_storage, "METERED_MAX_EVENTS_PER_MONTH_FILE", 3)
    storage = Storage(tmp_path)
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    # 1. Expired + corrupt lines trigger rewrite even when valid <= cap (3)
    acct_file = tmp_path / "metered" / "events" / "a1.2026-12.jsonl"
    acct_file.parent.mkdir(parents=True, exist_ok=True)
    ev_old = MeteredLedgerEvent(
        event_id="old-1",
        timestamp=now - timedelta(days=400),
        account_id="a1",
        provider="deepseek",
        model="m1",
        usage=TokenUsageBreakdown(input_tokens=10),
        estimated_cost=Decimal("1"),
        cache_saved_cost=None,
        currency="CNY",
    )
    ev_ok = MeteredLedgerEvent(
        event_id="ok-1",
        timestamp=now - timedelta(minutes=5),
        account_id="a1",
        provider="deepseek",
        model="m1",
        usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5),
        estimated_cost=Decimal("1"),
        cache_saved_cost=None,
        currency="CNY",
    )
    acct_file.write_text(
        ev_old.to_line() + "\n{bad json\n" + ev_ok.to_line() + "\n" + ev_ok.to_line() + "\n",
        encoding="utf-8",
    )
    # 4 lines > cap 3 -> triggers prune, valid deduped == 1 <= cap 3 -> still rewrites!
    storage._prune_metered_events_if_needed(acct_file, now)
    rewritten = acct_file.read_text(encoding="utf-8").splitlines()
    assert len(rewritten) == 1

    # 2. Existing rollups are merged with newly evicted events without losing prior spend
    lines = [
        MeteredLedgerEvent(
            event_id=f"ev-{i}",
            timestamp=now - timedelta(minutes=10 - i),
            account_id="a1",
            provider="deepseek",
            model="m1",
            usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5),
            estimated_cost=Decimal("1.0"),
            cache_saved_cost=None,
            currency="CNY",
        ).to_line()
        for i in range(5)
    ]
    acct_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    storage._prune_metered_events_if_needed(acct_file, now)
    after_1 = storage.load_metered_events("a1")
    total_cost_1 = sum(e.estimated_cost for e in after_1 if e.estimated_cost is not None)
    assert total_cost_1 == Decimal("5.0")

    # Append 2 more events -> triggers another rollup that must include existing rollup
    for j in range(5, 7):
        ev = MeteredLedgerEvent(
            event_id=f"ev-{j}",
            timestamp=now - timedelta(minutes=10 - j),
            account_id="a1",
            provider="deepseek",
            model="m1",
            usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5),
            estimated_cost=Decimal("1.0"),
            cache_saved_cost=None,
            currency="CNY",
        )
        with acct_file.open("a", encoding="utf-8") as fh:
            fh.write(ev.to_line() + "\n")
    storage._prune_metered_events_if_needed(acct_file, now)
    after_2 = storage.load_metered_events("a1")
    total_cost_2 = sum(e.estimated_cost for e in after_2 if e.estimated_cost is not None)
    assert total_cost_2 == Decimal("7.0")

    # 3. Vault lock is acquired for all 5 metered keyring methods
    locks_seen: list[str] = []
    orig_lock_for = storage._lock_for

    def spy_lock_for(name: str):
        locks_seen.append(name)
        return orig_lock_for(name)

    monkeypatch.setattr(storage, "_lock_for", spy_lock_for)
    storage.save_metered_secret("a1", "api_key", "sk-1")
    storage.load_metered_secret("a1", "api_key")
    storage.delete_metered_secrets("a1")
    storage.save_metered_proxy_token("tok-1")
    storage.load_metered_proxy_token()
    assert locks_seen == ["vault"] * 5


def test_metered_monitor_default_passthrough_generates_proxy_token(tmp_path, monkeypatch):
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.metered.models import (
        METERED_PROVIDER_OPENAI_COMPAT,
        MeteredAccountConfig,
        MeteredPreferences,
        MeteredProxyConfig,
    )
    from token_plan_monitor.metered.monitor import MeteredMonitor

    storage = Storage(tmp_path)
    mon = MeteredMonitor(storage)
    prefs = MeteredPreferences(
        proxy=MeteredProxyConfig(enabled=True, port=18080),
        accounts=(
            MeteredAccountConfig(
                account_id="pass-default",
                provider=METERED_PROVIDER_OPENAI_COMPAT,
                label="OpenAI",
                base_url="https://api.example.com/v1",
                enabled=True,
                proxy_inject_key=False,
                allow_unauthenticated_passthrough=False,
            ),
        ),
    )
    mon._prefs = prefs
    monkeypatch.setattr(mon._proxy, "start", lambda *_a, **_kw: 0)
    mon._sync_proxy()
    assert mon._proxy.proxy_token is not None
