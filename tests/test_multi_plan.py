"""Comprehensive tests for multi-plan models, providers, storage, monitor & presentation."""

from __future__ import annotations

import sys
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote

import pytest

from token_plan_monitor.core.alerts import AlertEvent
from token_plan_monitor.core.appearance import (
    CARD_PLAN_MODES,
    AppearancePreferences,
)
from token_plan_monitor.core.history import HistoryEntry, QuotaSource
from token_plan_monitor.core.history_chart import build_chart
from token_plan_monitor.core.models import (
    AlertSettings,
    AuthenticationError,
    CacheError,
    ConfigurationError,
    Credentials,
    MonitorViewState,
    NetworkError,
    NoActivePlanError,
    QuotaWindow,
    Settings,
    UsageSnapshot,
)
from token_plan_monitor.core.monitor import UsageMonitor
from token_plan_monitor.core.plan_presentation import (
    aggregate_tray_tone,
    multi_plan_hover_summary,
    multi_plan_menu_lines,
    multi_plan_summary_rows,
    plan_display_title,
    plan_short_label,
)
from token_plan_monitor.core.plan_profiles import (
    MultiPlanViewState,
    PlanAccountConfig,
    default_account_id,
    make_unique_account_id,
    provider_plan_scopes,
    resolve_active_target,
    split_target_id,
    target_id_for,
)
from token_plan_monitor.core.presentation import (
    alert_notification,
    card_title,
    history_context_line,
)
from token_plan_monitor.core.settings_rules import (
    FieldValidationError,
    validate_plan_account_form,
)
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.core.trends import trends_for_snapshot
from token_plan_monitor.metered.models import (
    METERED_PROVIDER_VOLCENGINE,
    MeteredAccountConfig,
)
from token_plan_monitor.metered.monitor import MeteredMonitor
from token_plan_monitor.providers.antigravity import AntigravityClient
from token_plan_monitor.providers.bailian import (
    CODING_PLAN_USAGE_API,
    TOKEN_PLAN_SUBSCRIPTION_API,
    TOKEN_PLAN_USAGE_API,
    BailianClient,
)
from token_plan_monitor.providers.registry import query_client_plans
from token_plan_monitor.providers.volcengine import VolcengineClient
from token_plan_monitor.runtime import AppRuntime

BASE_TIME = datetime(2026, 11, 16, 8, 0, tzinfo=UTC)


class FakeKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.values[(service, username)] = value

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


class FakeResponse:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        return self._payload


def make_snapshot(
    plan_type: str = "agent_plan",
    plan_name: str | None = "Agent Plan Large",
    used: float = 25.0,
    *,
    queried_at: datetime = BASE_TIME,
    reset_at: datetime | None = None,
    label: str | None = None,
) -> UsageSnapshot:
    return UsageSnapshot(
        plan_type=plan_type,
        plan_name=plan_name,
        queried_at=queried_at,
        windows=(QuotaWindow("five_hour", used, reset_at, label=label),),
    )


def wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    waiter = threading.Event()
    while time.monotonic() < deadline:
        if predicate():
            return
        waiter.wait(0.01)
    assert predicate()


def wait_for(predicate, timeout: float = 3.0) -> None:
    wait_until(predicate, timeout=timeout)


# ---------------------------------------------------------------------------
# 1. Domain models, plan profiles, appearance & form validation
# ---------------------------------------------------------------------------


def test_plan_account_config_and_helpers():
    assert default_account_id("volcengine") == "default_volcengine"
    assert provider_plan_scopes("volcengine") == ("all", "agent_plan", "coding_plan")
    assert provider_plan_scopes("bailian") == ("all", "token_plan", "coding_plan")
    assert provider_plan_scopes("antigravity") == ("all", "antigravity_plan")

    aid1 = make_unique_account_id("volcengine", "Work Main")
    aid2 = make_unique_account_id("volcengine", "Work Main", {aid1})
    assert aid1 == "volcengine_work_main"
    assert aid2 == "volcengine_work_main_2"
    assert make_unique_account_id("bailian", "中文主号") == "bailian"
    assert make_unique_account_id("bailian", "中文主号", {"bailian"}) == "bailian_2"

    assert target_id_for("acct_1", "agent_plan") == "acct_1:agent_plan"
    assert target_id_for("acct_1") == "acct_1"
    assert split_target_id("acct_1:agent_plan") == ("acct_1", "agent_plan")
    assert split_target_id("acct_1") == ("acct_1", None)

    acct = PlanAccountConfig(
        account_id="volc_work",
        provider="volcengine",
        region="cn-beijing",
        label="工作\n账号" + "x" * 40,
        enabled=True,
        plan_scope="coding_plan",
    )
    assert len(acct.label) == 32 and "\n" not in acct.label
    assert PlanAccountConfig.from_dict(acct.to_dict()) == acct

    with pytest.raises(ValueError):
        PlanAccountConfig("bad id!", "volcengine")
    with pytest.raises(ValueError):
        PlanAccountConfig("volc_1", "volcengine", plan_scope="token_plan")
    with pytest.raises(ValueError):
        PlanAccountConfig("bailian_1", "bailian", region="cn-shanghai")


def test_settings_backward_compatibility_and_multi_account_roundtrip(tmp_path):
    legacy = Settings()
    assert legacy.to_dict() == {
        "provider": "volcengine",
        "region": "cn-beijing",
        "refresh_minutes": 15,
        "alert": {"enabled": True, "threshold_percent": 10, "notify_on_reset": False},
    }
    eff = legacy.effective_accounts()
    assert len(eff) == 1 and eff[0].account_id == "default_volcengine"

    a1 = PlanAccountConfig("volc_1", "volcengine", "cn-beijing", "工作号", True, "all")
    a2 = PlanAccountConfig("bailian_1", "bailian", "cn-beijing", "个人号", True, "token_plan")
    multi = Settings(
        provider="volcengine",
        region="cn-beijing",
        accounts=(a1, a2),
        active_target_id="bailian_1:token_plan",
        overview_mode="single",
    )
    storage = Storage(tmp_path, FakeKeyring())
    storage.save_settings(multi)
    assert storage.load_settings() == multi

    # Malformed & duplicate accounts are skipped leniently by from_dict
    parsed = Settings.from_dict({
        "provider": "volcengine",
        "region": "cn-beijing",
        "accounts": [
            a1.to_dict(),
            a1.to_dict(),  # duplicate
            {"account_id": "bad!", "provider": "volcengine"},  # malformed
            a2.to_dict(),
        ],
        "overview_mode": "invalid_mode",
    })
    assert parsed.accounts == (a1, a2)
    assert parsed.overview_mode == "all"

    with pytest.raises(ConfigurationError):
        Settings(accounts=(a1, a1))


def test_resolve_active_target_and_multi_view_state():
    s1 = MonitorViewState(account_id="a1", target_id="a1:agent_plan", provider="volcengine")
    s2 = MonitorViewState(account_id="a1", target_id="a1:coding_plan", provider="volcengine")
    s3 = MonitorViewState(account_id="a2", target_id="a2:token_plan", provider="bailian")
    assert resolve_active_target((s1, s2, s3), "a1:coding_plan") is s2
    assert resolve_active_target((s1, s2, s3), "a1") is s1
    assert resolve_active_target((s1, s2, s3), "missing") is s1
    assert resolve_active_target((), "a1") is None

    acct1 = PlanAccountConfig("a1", "volcengine", enabled=True)
    acct2 = PlanAccountConfig("a2", "bailian", enabled=False)
    multi = MultiPlanViewState(items=(s1, s2), accounts=(acct1, acct2), active_target_id="a1:coding_plan")
    assert multi.active_state is s2
    assert multi.has_multiple is True
    assert multi.item_count == 2
    assert multi.enabled_count == 1
    assert multi.find_item("a1:agent_plan") is s1
    assert multi.find_item("nope") is None


def test_appearance_card_plan_mode_roundtrip(tmp_path):
    assert CARD_PLAN_MODES == ("single", "stacked")
    prefs = AppearancePreferences("dark", "ring", "stacked")
    storage = Storage(tmp_path, FakeKeyring())
    storage.save_appearance(prefs)
    assert storage.load_appearance() == prefs
    assert AppearancePreferences.from_dict({"card_plan_mode": "bogus"}).card_plan_mode == "single"
    with pytest.raises(ValueError):
        AppearancePreferences(card_plan_mode="bogus")


def test_validate_plan_account_form():
    existing = Credentials("AKLT-old", "old-secret")
    cfg, creds = validate_plan_account_form(
        "volcengine",
        "AKLT-old",
        "",
        "",
        label="工作号",
        plan_scope="coding_plan",
        existing_credentials=existing,
        existing_account_ids=("volcengine",),
    )
    assert cfg.account_id == "volcengine_2"
    assert cfg.region == "cn-beijing"
    assert cfg.plan_scope == "coding_plan"
    assert creds == existing

    with pytest.raises(FieldValidationError) as exc_info:
        validate_plan_account_form("volcengine", "AKLT-new", "", "cn-beijing", existing_credentials=existing)
    assert exc_info.value.field == "sk"

    ag_cfg, ag_creds = validate_plan_account_form("antigravity", "", "", "", label="本地")
    assert ag_cfg.region == "local" and ag_creds is None


# ---------------------------------------------------------------------------
# 2. Providers dual-plan query_all & registry helper
# ---------------------------------------------------------------------------


def test_volcengine_query_all_dual_and_scoped():
    actions_called: list[str] = []

    class FakeSession:
        def __init__(self, responses: dict[str, FakeResponse]) -> None:
            self.responses = responses

        def request(self, method, url, **kwargs):
            action = "GetAFPUsage" if "Action=GetAFPUsage" in url else "GetCodingPlanUsage"
            actions_called.append(action)
            return self.responses[action]

    agent_resp = FakeResponse(200, {
        "Result": {
            "PlanType": "Large",
            "AFPFiveHour": {"Quota": 100, "Used": 20, "ResetTime": 1800000000},
        }
    })
    coding_resp = FakeResponse(200, {
        "Result": {"QuotaUsage": [{"Level": "5h", "Percent": 45.0, "ResetTimestamp": 1800000000}]}
    })
    empty_resp = FakeResponse(200, {"Result": {}})

    creds = Credentials("AKLT-test", "secret")
    client = VolcengineClient(
        Settings(), creds, session=FakeSession({"GetAFPUsage": agent_resp, "GetCodingPlanUsage": coding_resp}),
        clock=lambda: BASE_TIME,
    )
    both = client.query_all(plan_scope="all")
    assert [s.plan_type for s in both] == ["agent_plan", "coding_plan"]
    assert actions_called == ["GetAFPUsage", "GetCodingPlanUsage"]

    # Scoped queries call only their target endpoint
    actions_called.clear()
    only_coding = client.query_all(plan_scope="coding_plan")
    assert [s.plan_type for s in only_coding] == ["coding_plan"]
    assert actions_called == ["GetCodingPlanUsage"]

    # Partial success: Agent succeeds, Coding returns empty or 404
    client_partial = VolcengineClient(
        Settings(), creds,
        session=FakeSession({"GetAFPUsage": agent_resp, "GetCodingPlanUsage": FakeResponse(404, {"Error": {"Code": "NotFound", "Message": "none"}})}),
        clock=lambda: BASE_TIME,
    )
    assert [s.plan_type for s in client_partial.query_all()] == ["agent_plan"]

    # Both empty -> NoActivePlanError
    client_empty = VolcengineClient(
        Settings(), creds,
        session=FakeSession({"GetAFPUsage": empty_resp, "GetCodingPlanUsage": empty_resp}),
        clock=lambda: BASE_TIME,
    )
    with pytest.raises(NoActivePlanError):
        client_empty.query_all()

    # Auth error propagates immediately
    client_auth = VolcengineClient(
        Settings(), creds,
        session=FakeSession({"GetAFPUsage": FakeResponse(403, {"Error": {"Code": "SignatureDoesNotMatch", "Message": "bad"}}), "GetCodingPlanUsage": coding_resp}),
        clock=lambda: BASE_TIME,
    )
    with pytest.raises(AuthenticationError):
        client_auth.query_all()


def test_bailian_query_all_shares_token_and_returns_dual_plans():
    token_calls = 0
    gateway_apis: list[str] = []

    class FakeSession:
        def request(self, method, url, **kwargs):
            nonlocal token_calls
            decoded_url = unquote(url)
            if "generateAccessToken" in decoded_url:
                token_calls += 1
                return FakeResponse(200, {"cliAccessToken": "tok-123"})
            if TOKEN_PLAN_USAGE_API in decoded_url:
                gateway_apis.append("token_usage")
                return FakeResponse(200, {"data": {"DataV2": {"data": {"data": {"per5HourPercentage": 0.2}}}}})
            if TOKEN_PLAN_SUBSCRIPTION_API in decoded_url:
                gateway_apis.append("token_sub")
                return FakeResponse(200, {"data": {"DataV2": {"data": {"data": {"specCode": "pro"}}}}})
            if CODING_PLAN_USAGE_API in decoded_url:
                gateway_apis.append("coding")
                return FakeResponse(200, {"data": {"DataV2": {"data": {"data": {
                    "codingPlanInstanceInfos": [{
                        "status": "VALID",
                        "instanceType": "Lite",
                        "codingPlanQuotaInfo": {"per5HourUsedQuota": 30, "per5HourTotalQuota": 100},
                    }]
                }}}}})
            raise AssertionError(f"Unexpected URL: {url}")

    client = BailianClient(
        Settings(provider="bailian", region="cn-beijing"),
        Credentials("LTAI-test", "secret"),
        session=FakeSession(),
        clock=lambda: BASE_TIME,
    )
    snaps = client.query_all(plan_scope="all")
    assert [s.plan_type for s in snaps] == ["token_plan", "coding_plan"]
    assert snaps[0].plan_name == "Token Plan 个人版 Pro"
    assert snaps[1].plan_name == "Coding Plan Lite"
    assert token_calls == 1
    assert gateway_apis == ["token_usage", "token_sub", "coding"]

    # Scoped query_all reuses the same cached bearer token without re-minting
    gateway_apis.clear()
    only_coding = client.query_all(plan_scope="coding_plan")
    assert [s.plan_type for s in only_coding] == ["coding_plan"]
    assert token_calls == 1
    assert gateway_apis == ["coding"]

    # Empty responses raise NoActivePlanError
    class EmptyBailianSession:
        def request(self, method, url, **kwargs):
            if "generateAccessToken" in url:
                return FakeResponse(200, {"cliAccessToken": "tok-empty"})
            return FakeResponse(200, {"data": {"DataV2": {"data": {"data": {}}}}})

    empty_client = BailianClient(
        Settings(provider="bailian", region="cn-beijing"),
        Credentials("LTAI-test", "secret"),
        session=EmptyBailianSession(),
        clock=lambda: BASE_TIME,
    )
    with pytest.raises(NoActivePlanError):
        empty_client.query_all(plan_scope="all")


def test_antigravity_and_registry_query_client_plans():
    snap = make_snapshot("antigravity_plan", "Antigravity Pro")

    class LegacyStub:
        def query(self):
            return snap

    assert query_client_plans(LegacyStub()) == [snap]

    ag = AntigravityClient(Settings(provider="antigravity", region="local"))
    ag.query = lambda: snap  # type: ignore[method-assign]
    assert ag.query_all() == [snap]
    assert ag.query_all(plan_scope="antigravity_plan") == [snap]
    assert query_client_plans(ag, plan_scope="all") == [snap]
    with pytest.raises(ConfigurationError):
        ag.query_all(plan_scope="coding_plan")


# ---------------------------------------------------------------------------
# 3. Storage multi-account credentials, multi-snapshot cache, history & trends
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("platform_name", ["win32", "darwin"])
def test_storage_scoped_credentials_and_legacy_fallback(tmp_path, monkeypatch, platform_name):
    monkeypatch.setattr(sys, "platform", platform_name)
    kr = FakeKeyring()
    storage = Storage(tmp_path, kr)

    legacy_creds = Credentials("AKLT-legacy", "legacy-sk")
    storage.save_credentials(legacy_creds, "volcengine")
    # Default account falls back to legacy slot
    assert storage.load_credentials("volcengine", account_id=default_account_id("volcengine")) == legacy_creds
    # Secondary account does NOT read legacy slot
    assert storage.load_credentials("volcengine", account_id="volc_work") is None

    work_creds = Credentials("AKLT-work", "work-sk")
    storage.save_credentials(work_creds, "volcengine", account_id="volc_work")
    assert storage.load_credentials("volcengine", account_id="volc_work") == work_creds
    assert storage.load_credentials("volcengine") == legacy_creds

    # Deleting secondary never deletes legacy
    storage.delete_credentials("volcengine", account_id="volc_work")
    assert storage.load_credentials("volcengine", account_id="volc_work") is None
    assert storage.load_credentials("volcengine") == legacy_creds

    # Saving default account updates both scoped and legacy slots
    new_default = Credentials("AKLT-default2", "default2-sk")
    storage.save_credentials(new_default, "volcengine", account_id=default_account_id("volcengine"))
    assert storage.load_credentials("volcengine") == new_default
    assert storage.load_credentials("volcengine", account_id=default_account_id("volcengine")) == new_default


def test_storage_multi_plan_snapshots_and_dual_plan_history_dedupe(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    creds = Credentials("AKLT-dual", "secret")
    source = QuotaSource.for_credentials(Settings(), creds)
    s_agent = make_snapshot("agent_plan", "Agent Plan", 20.0, queried_at=BASE_TIME)
    s_coding = make_snapshot("coding_plan", "Coding Plan", 40.0, queried_at=BASE_TIME)

    storage.save_plan_snapshots([s_agent, s_coding], source)
    loaded_map = storage.load_plan_snapshots(source)
    assert set(loaded_map) == {"agent_plan", "coding_plan"}
    assert storage.load_snapshot(source) == s_agent

    # Dual-plan history dedupe: unchanged observations within 15m do not multiply
    e_agent_0 = HistoryEntry(BASE_TIME, source.account, "agent_plan", s_agent.windows)
    e_coding_0 = HistoryEntry(BASE_TIME + timedelta(seconds=1), source.account, "coding_plan", s_coding.windows)
    e_agent_5 = HistoryEntry(BASE_TIME + timedelta(minutes=5), source.account, "agent_plan", s_agent.windows)
    e_coding_5 = HistoryEntry(BASE_TIME + timedelta(minutes=5, seconds=1), source.account, "coding_plan", s_coding.windows)
    storage.append_history(e_agent_0, "volcengine")
    storage.append_history(e_coding_0, "volcengine")
    storage.append_history(e_agent_5, "volcengine")
    rows = storage.append_history(e_coding_5, "volcengine")
    assert len(rows) == 2

    # Interleaved dual-plan history still yields trends and continuous charts per plan
    e_agent_30 = HistoryEntry(BASE_TIME + timedelta(minutes=30), source.account, "agent_plan", (QuotaWindow("five_hour", 30.0),))
    e_coding_30 = HistoryEntry(BASE_TIME + timedelta(minutes=30, seconds=1), source.account, "coding_plan", (QuotaWindow("five_hour", 50.0),))
    storage.append_history(e_agent_30, "volcengine")
    rows = storage.append_history(e_coding_30, "volcengine")
    assert len(rows) == 4

    snap_now = make_snapshot("agent_plan", "Agent Plan", 30.0, queried_at=BASE_TIME + timedelta(minutes=30))
    (trend,) = trends_for_snapshot(rows, snap_now)
    assert trend.sample_count == 2
    assert trend.percent_per_hour == pytest.approx(20.0)

    chart = build_chart(rows, "five_hour", now=BASE_TIME + timedelta(hours=1), range_key="24h", plot_width=240.0, plan_type="agent_plan")
    assert len(chart.samples) == 2
    assert len(chart.cycles) == 1


def test_metered_monitor_reuses_multi_plan_account_credentials(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    acct = PlanAccountConfig("volc_work", "volcengine", "cn-beijing", "工作号", True, "all")
    work_creds = Credentials("AKLT-work", "work-sk")
    storage.save_settings(Settings(accounts=(acct,)))
    storage.save_credentials(work_creds, "volcengine", account_id="volc_work")
    # Legacy slot is intentionally empty
    assert storage.load_credentials("volcengine") is None

    mm = MeteredMonitor(storage)
    cfg = MeteredAccountConfig(
        account_id="m_volc",
        provider=METERED_PROVIDER_VOLCENGINE,
        label="按量方舟",
        reuse_plan_credentials=True,
    )
    key, creds = mm._resolve_secrets(cfg)
    assert key is None and creds == work_creds


# ---------------------------------------------------------------------------
# 4. Multi-Plan UsageMonitor & AppRuntime
# ---------------------------------------------------------------------------


def test_monitor_dual_plan_single_account_alerts_and_cache_restart(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    storage.save_settings(Settings(alert=AlertSettings(enabled=True, threshold_percent=15)))
    storage.save_credentials(Credentials("AKLT-dual", "secret"), "volcengine")

    snaps = [
        make_snapshot("agent_plan", "Agent Plan Large", 90.0),  # 10% remaining < 15%
        make_snapshot("coding_plan", "Coding Plan", 30.0),      # 70% remaining
    ]

    class DualClient:
        def query_all(self, *, plan_scope="all"):
            return list(snaps)

    alerts: list[AlertEvent] = []
    multi_updates: list[MultiPlanViewState] = []
    monitor = UsageMonitor(
        storage,
        client_factory=lambda *_: DualClient(),
        notifier=alerts.append,
        on_multi_state=multi_updates.append,
        clock=lambda: BASE_TIME,
    )
    try:
        monitor.start()
        wait_for(lambda: monitor.get_multi_state().item_count == 2 and not monitor.get_multi_state().is_refreshing)
        multi = monitor.get_multi_state()
        assert [item.target_id for item in multi.items] == [
            "default_volcengine:agent_plan",
            "default_volcengine:coding_plan",
        ]
        assert monitor.get_state().target_id == "default_volcengine:agent_plan"
        assert len(alerts) == 1
        assert alerts[0].plan_type == "agent_plan"
        assert alerts[0].target_id == "default_volcengine:agent_plan"

        # Switch active target to Coding Plan and persist
        updated = monitor.set_active_target("default_volcengine:coding_plan")
        assert updated.active_target_id == "default_volcengine:coding_plan"
        assert monitor.get_state().target_id == "default_volcengine:coding_plan"
        assert storage.load_settings().active_target_id == "default_volcengine:coding_plan"

        # Second refresh: Coding Plan dips below threshold; Agent stays low -> ONLY Coding alerts!
        snaps[:] = [
            make_snapshot("agent_plan", "Agent Plan Large", 92.0, queried_at=BASE_TIME + timedelta(minutes=20)),
            make_snapshot("coding_plan", "Coding Plan", 91.0, queried_at=BASE_TIME + timedelta(minutes=20)),
        ]
        monitor.request_refresh()
        wait_for(lambda: len(alerts) == 2)
        assert alerts[1].plan_type == "coding_plan"
    finally:
        monitor.stop()

    # Restart offline: both cached plans seed immediately and active target is preserved
    class FailingClient:
        def query_all(self, *, plan_scope="all"):
            raise NetworkError("offline")

    restarted = UsageMonitor(storage, client_factory=lambda *_: FailingClient())
    try:
        restarted.start()
        wait_for(lambda: restarted.get_state().status == "stale")
        multi = restarted.get_multi_state()
        assert multi.item_count == 2
        assert multi.active_target_id == "default_volcengine:coding_plan"
        assert all(item.status == "stale" for item in multi.items)
    finally:
        restarted.stop()


def test_monitor_multi_account_crud_targeted_refresh_and_runtime(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    a_volc = PlanAccountConfig("volc_main", "volcengine", "cn-beijing", "方舟主号", True, "all")
    a_bailian = PlanAccountConfig("bailian_1", "bailian", "cn-beijing", "百炼号", True, "token_plan")
    a_ag = PlanAccountConfig("ag_local", "antigravity", "local", "本机 AG", True, "all")
    storage.save_settings(Settings(accounts=(a_volc, a_bailian, a_ag)))
    storage.save_credentials(Credentials("AKLT-v", "sk-v"), "volcengine", account_id="volc_main")
    storage.save_credentials(Credentials("LTAI-b", "sk-b"), "bailian", account_id="bailian_1")

    call_counts: dict[str, int] = {"volcengine": 0, "bailian": 0, "antigravity": 0}
    lock = threading.Lock()

    class PerProviderClient:
        def __init__(self, settings: Settings, creds: Credentials | None) -> None:
            self.provider = settings.provider
            self.closed = False

        def close(self) -> None:
            self.closed = True

        def query_all(self, *, plan_scope: str = "all"):
            with lock:
                call_counts[self.provider] += 1
            if self.provider == "volcengine":
                return [
                    make_snapshot("agent_plan", "Agent Plan", 20.0),
                    make_snapshot("coding_plan", "Coding Plan", 50.0),
                ]
            if self.provider == "bailian":
                return [make_snapshot("token_plan", "Token Plan Pro", 35.0)]
            raise NetworkError("ag not running")

    multi_seen: list[MultiPlanViewState] = []
    monitor = UsageMonitor(storage, client_factory=PerProviderClient, clock=lambda: BASE_TIME)
    runtime = AppRuntime(
        storage,
        monitor=monitor,
        agent_monitor=None,
        metered_monitor=None,
        on_multi_state=multi_seen.append,
    )
    try:
        runtime.start_all()
        wait_for(lambda: monitor.get_multi_state().item_count == 4 and not monitor.get_multi_state().is_refreshing)
        multi = monitor.get_multi_state()
        by_id = {item.target_id: item for item in multi.items}
        assert by_id["volc_main:agent_plan"].status == "ok"
        assert by_id["volc_main:coding_plan"].status == "ok"
        assert by_id["bailian_1:token_plan"].status == "ok"
        assert by_id["ag_local"].status == "error"

        # Targeted refresh refreshes ONLY bailian
        before_volc = call_counts["volcengine"]
        before_bailian = call_counts["bailian"]
        runtime.request_refresh(target_id="bailian_1:token_plan")
        wait_for(lambda: call_counts["bailian"] == before_bailian + 1 and not monitor.get_multi_state().is_refreshing)
        assert call_counts["volcengine"] == before_volc

        # test_plan_account runs one-off query without mutating monitor state
        tested = monitor.test_plan_account(a_bailian, None)
        assert len(tested) == 1 and tested[0].plan_type == "token_plan"

        # Overview mode toggle persists
        updated_settings = monitor.set_overview_mode("single")
        assert updated_settings.overview_mode == "single"
        assert monitor.get_multi_state().overview_mode == "single"

        # save_accounts: remove ag_local, rename volc_main, keep bailian_1 unchanged
        a_volc_renamed = replace(a_volc, label="方舟新名")
        volc_calls_before = call_counts["volcengine"]
        monitor.save_accounts(
            [a_volc_renamed, a_bailian],
            deleted_account_ids=["ag_local"],
            active_target_id="bailian_1:token_plan",
        )
        multi_after = monitor.get_multi_state()
        assert multi_after.item_count == 3
        assert multi_after.active_target_id == "bailian_1:token_plan"
        assert multi_after.find_item("volc_main:agent_plan").account_label == "方舟新名"
        # Unchanged slots were not unnecessarily re-queried
        runtime.stop_all()
        assert call_counts["volcengine"] == volc_calls_before
    finally:
        runtime.stop_all()
        assert monitor.on_multi_state is None


# ---------------------------------------------------------------------------
# 5. Multi-plan presentation helpers
# ---------------------------------------------------------------------------


def test_presentation_and_multi_plan_summaries():
    s1 = MonitorViewState(
        status="ok",
        provider="volcengine",
        region="cn-beijing",
        account_id="volc_1",
        account_label="工作号",
        target_id="volc_1:agent_plan",
        plan_type_filter="agent_plan",
        snapshot=make_snapshot("agent_plan", "Agent Plan Large", 25.0),
    )
    s2 = MonitorViewState(
        status="ok",
        provider="bailian",
        region="cn-beijing",
        account_id="bailian_1",
        account_label="",
        target_id="bailian_1:token_plan",
        plan_type_filter="token_plan",
        snapshot=make_snapshot("token_plan", "Token Plan 个人版 Pro", 92.0),
        alert_threshold_percent=10,
    )
    s3 = MonitorViewState(
        status="error",
        provider="antigravity",
        region="local",
        account_id="ag_1",
        account_label="",
        target_id="ag_1",
        error="offline",
    )

    assert card_title(s1) == "工作号 · Agent Plan Large"
    assert plan_display_title(s1, compact=True) == "工作号 · Agent Plan"
    assert plan_short_label(s2) == "百炼 Token Plan"
    assert "工作号" in history_context_line(s1)

    ev = AlertEvent(
        category="low_quota",
        kind="five_hour",
        provider="antigravity",
        remaining_percent=5.0,
        threshold_percent=10,
        plan_name="Antigravity Pro",
        account_label="本机 AG",
        plan_type="antigravity_plan",
        window_label="Claude",
        target_id="ag_1:antigravity_plan",
    )
    title, body = alert_notification(ev, "Antigravity（本地）")
    assert "本机 AG" in title and "Claude" in title
    assert "剩余 5.0%" in body

    multi = MultiPlanViewState(items=(s1, s2, s3), active_target_id="volc_1:agent_plan")
    rows = multi_plan_summary_rows(multi, now=BASE_TIME)
    assert len(rows) == 3
    assert rows[0].is_active is True and rows[0].lowest_remaining == pytest.approx(75.0)
    assert rows[1].tone == "warning"
    assert rows[2].tone == "error"

    assert aggregate_tray_tone(multi, now=BASE_TIME) == "error"
    assert aggregate_tray_tone(MultiPlanViewState(items=(s1, s2)), now=BASE_TIME) == "warning"
    assert aggregate_tray_tone(MultiPlanViewState(items=(s1,)), now=BASE_TIME) == "ok"
    assert aggregate_tray_tone(MultiPlanViewState(items=()), now=BASE_TIME) == "unconfigured"

    # When account_label already includes the plan name, avoid duplication
    s_dup = replace(s1, account_label="Agent Plan Large 主号")
    assert card_title(s_dup) == "Agent Plan Large 主号"
    assert card_title(replace(s3, account_label="本机 AG")) == "本机 AG"

    hover = multi_plan_hover_summary(multi, now=BASE_TIME)
    assert "已监控 3 个套餐" in hover and "工作号 · Agent Plan" in hover
    # >4 items truncates cleanly
    many = MultiPlanViewState(items=(s1, s2, s3, replace(s1, target_id="x4"), replace(s2, target_id="x5")))
    hover_many = multi_plan_hover_summary(many, now=BASE_TIME)
    assert "已监控 5 个套餐" in hover_many and "另 1 个套餐" in hover_many
    lines = multi_plan_menu_lines(multi, now=BASE_TIME)
    assert lines[0].startswith("● 工作号 · Agent Plan Large")
    assert len(lines) == 3


def test_monitor_all_accounts_disabled_and_targeted_legacy_history(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    disabled = PlanAccountConfig("volc_off", "volcengine", "cn-beijing", "已停用", False, "all")
    storage.save_settings(Settings(accounts=(disabled,)))
    monitor = UsageMonitor(storage, client_factory=lambda *_: None)
    try:
        monitor.start()
        wait_for(lambda: monitor.get_state().status == "unconfigured")
        assert monitor.get_multi_state().enabled_count == 0
    finally:
        monitor.stop()

    # Targeted legacy history assignment on multi-account monitor
    a1 = PlanAccountConfig("volc_1", "volcengine", "cn-shanghai", "上海号", True, "all")
    creds = Credentials("AKLT-sh", "secret")
    storage2 = Storage(tmp_path / "s2", FakeKeyring())
    storage2.save_settings(Settings(provider="volcengine", region="cn-shanghai", accounts=(a1,)))
    storage2.save_credentials(creds, "volcengine", account_id="volc_1")
    src = QuotaSource.for_credentials(Settings(provider="volcengine", region="cn-shanghai"), creds)
    legacy_path = storage2.data_dir / "history" / "volcengine.jsonl"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_entry = HistoryEntry(BASE_TIME, src.account, "agent_plan", (QuotaWindow("five_hour", 15.0),))
    legacy_path.write_text(legacy_entry.to_line() + "\n", encoding="utf-8")

    class FailingClient:
        def query_all(self, *, plan_scope="all"):
            raise NetworkError("offline")

    mon2 = UsageMonitor(storage2, client_factory=lambda *_: FailingClient())
    try:
        mon2.start()
        wait_for(lambda: mon2.get_state().status == "error")
        st = mon2.get_state()
        assert st.unassigned_history == 1
        mon2.assign_legacy_history("cn-shanghai", st.revision, target_id="volc_1")
        assert mon2.get_state().history == (legacy_entry,)
        assert mon2.get_state().unassigned_history == 0
    finally:
        mon2.stop()


def test_assign_legacy_history_non_active_target_monotonic_rev_and_inflight_guard(tmp_path):
    ring = FakeKeyring()
    storage = Storage(tmp_path, ring)
    a1 = PlanAccountConfig("volc_1", "volcengine", "cn-shanghai", "主号", True, "agent_plan")
    a2 = PlanAccountConfig("volc_2", "volcengine", "cn-shanghai", "副号", True, "agent_plan")
    c1, c2 = Credentials("AKLT-one", "sk-1"), Credentials("AKLT-two", "sk-2")
    storage.save_settings(Settings(provider="volcengine", region="cn-shanghai", accounts=(a1, a2)))
    storage.save_credentials(c1, "volcengine", account_id="volc_1")
    storage.save_credentials(c2, "volcengine", account_id="volc_2")

    s1 = QuotaSource.for_credentials(Settings(provider="volcengine", region="cn-shanghai"), c1)
    s2 = QuotaSource.for_credentials(Settings(provider="volcengine", region="cn-shanghai"), c2)
    e1 = HistoryEntry(BASE_TIME, s1.account, "agent_plan", (QuotaWindow("five_hour", 11.0),))
    e2 = HistoryEntry(BASE_TIME, s2.account, "agent_plan", (QuotaWindow("five_hour", 22.0),))
    legacy_path = storage.data_dir / "history" / "volcengine.jsonl"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_text(e1.to_line() + "\n" + e2.to_line() + "\n", encoding="utf-8")

    in_flight_started = threading.Event()
    allow_finish = threading.Event()
    poll_count = {"volc_2": 0}

    class ControlledClient:
        def __init__(self, creds):
            self.creds = creds

        def query_all(self, *, plan_scope="all"):
            if self.creds == c2:
                poll_count["volc_2"] += 1
                if poll_count["volc_2"] == 2:
                    in_flight_started.set()
                    allow_finish.wait(timeout=3.0)
                return [make_snapshot("agent_plan", "Agent Two", 30.0)]
            return [make_snapshot("agent_plan", "Agent One", 20.0)]

    mon = UsageMonitor(storage, client_factory=lambda _s, creds: ControlledClient(creds))
    try:
        mon.start()
        wait_for(lambda: all(i.status == "ok" for i in mon.get_multi_state().items))

        # Assign legacy history on active target volc_1 -> bumps monitor revision (0 -> 1), while volc_2 stays at rev 0.
        item1 = mon.get_multi_state().find_item("volc_1:agent_plan")
        item2 = mon.get_multi_state().find_item("volc_2:agent_plan")
        assert item1 is not None and item2 is not None
        mon.assign_legacy_history("cn-shanghai", item1.revision, target_id="volc_1:agent_plan")
        rev_after_1 = mon.get_multi_state().revision
        assert rev_after_1 > item1.revision

        # Trigger an in-flight poll on non-active target volc_2, then assign legacy history using item2's older revision!
        mon.request_refresh("volc_2")
        assert in_flight_started.wait(timeout=3.0)
        mon.assign_legacy_history("cn-shanghai", item2.revision, target_id="volc_2:agent_plan")
        rev_after_2 = mon.get_multi_state().revision
        assert rev_after_2 > rev_after_1  # strictly monotonic, never backwards!
        assert mon._slots["volc_2"].slot_revision == rev_after_2

        # Release stale pre-assignment poll: must NOT overwrite assigned history, and re-poll completes cleanly.
        allow_finish.set()
        wait_for(lambda: poll_count["volc_2"] >= 3 and not mon.get_multi_state().is_refreshing)
        final_item2 = mon.get_multi_state().find_item("volc_2:agent_plan")
        assert final_item2 is not None
        assert final_item2.unassigned_history == 0
        assert any(row.account == s2.account for row in final_item2.history)
    finally:
        allow_finish.set()
        mon.stop()


def test_save_accounts_atomic_order_provider_switch_and_client_retirement_wake(tmp_path, monkeypatch):
    ring = FakeKeyring()
    storage = Storage(tmp_path, ring)
    volc_def_id = default_account_id("volcengine")
    a_def = PlanAccountConfig(volc_def_id, "volcengine", "cn-beijing", "默认方舟", True, "all")
    a_work = PlanAccountConfig("work_1", "volcengine", "cn-beijing", "工作号", True, "all")
    a_drop = PlanAccountConfig("drop_1", "volcengine", "cn-beijing", "待删号", True, "all")
    storage.save_settings(Settings(accounts=(a_def, a_work, a_drop)))
    storage.save_credentials(Credentials("AKLT-def", "sk-def"), "volcengine", account_id=volc_def_id)
    storage.save_credentials(Credentials("AKLT-work", "sk-work"), "volcengine", account_id="work_1")
    storage.save_credentials(Credentials("AKLT-drop", "sk-drop"), "volcengine", account_id="drop_1")

    closed_ak: list[str] = []

    class TrackingClient:
        def __init__(self, creds):
            self.ak = creds.access_key_id if creds else "local"

        def query_all(self, *, plan_scope="all"):
            return [make_snapshot("agent_plan", "Agent Plan", 25.0)]

        def close(self):
            closed_ak.append(self.ak)

    mon = UsageMonitor(storage, client_factory=lambda _s, creds: TrackingClient(creds))
    try:
        mon.start()
        wait_for(lambda: len(mon.get_multi_state().items) == 3 and all(i.status == "ok" for i in mon.get_multi_state().items))

        # 1. If save_settings fails, delete_credentials must NOT have run yet (credentials preserved).
        real_save_settings = storage.save_settings
        monkeypatch.setattr(storage, "save_settings", lambda _s: (_ for _ in ()).throw(CacheError("disk full")))
        with pytest.raises(CacheError):
            mon.save_accounts([a_def, a_work], deleted_account_ids=["drop_1"])
        assert storage.load_credentials("volcengine", account_id="drop_1") == Credentials("AKLT-drop", "sk-drop")
        monkeypatch.setattr(storage, "save_settings", real_save_settings)

        # 2. Switch default_volcengine -> bailian WITH new creds (must keep new scoped creds, clear old legacy volcengine!),
        #    switch work_1 -> bailian WITHOUT new creds (must clear old volcengine scoped creds!),
        #    delete drop_1 (must delete creds AND wake monitor to close its HTTP client promptly!).
        new_def = PlanAccountConfig(volc_def_id, "bailian", "cn-beijing", "改百炼", True, "all")
        new_work = PlanAccountConfig("work_1", "bailian", "cn-beijing", "工作改百炼", True, "all")
        bailian_creds = Credentials("LTAI-new", "sk-bailian")
        mon.save_accounts(
            [new_def, new_work],
            credentials_updates={volc_def_id: bailian_creds},
            deleted_account_ids=["drop_1"],
        )

        # Credentials state verified:
        assert storage.load_credentials("volcengine", account_id="drop_1") is None
        assert storage.load_credentials("bailian", account_id=volc_def_id) == bailian_creds
        assert storage.load_credentials("volcengine") is None  # old legacy volcengine slot cleaned!
        assert storage.load_credentials("bailian", account_id="work_1") is None  # old volcengine creds scrubbed!

        # Retired clients (AKLT-drop, AKLT-def, AKLT-work) are closed promptly via wake!
        wait_for(lambda: "AKLT-drop" in closed_ak and "AKLT-work" in closed_ak and "AKLT-def" in closed_ak)
    finally:
        mon.stop()


def test_split_scope_shared_aksk_cache_merge_and_cold_start_active_target(tmp_path):
    ring = FakeKeyring()
    storage = Storage(tmp_path, ring)
    shared = Credentials("AKLT-shared", "sk-shared")
    a_agent = PlanAccountConfig("acct_agent", "volcengine", "cn-beijing", "Agent", True, "agent_plan")
    a_coding = PlanAccountConfig("acct_coding", "volcengine", "cn-beijing", "Coding", True, "coding_plan")
    storage.save_settings(Settings(accounts=(a_agent, a_coding)))
    storage.save_credentials(shared, "volcengine", account_id="acct_agent")
    storage.save_credentials(shared, "volcengine", account_id="acct_coding")

    class SplitClient:
        def query_all(self, *, plan_scope="all"):
            if plan_scope == "agent_plan":
                return [make_snapshot("agent_plan", "Agent Plan", 15.0)]
            if plan_scope == "coding_plan":
                return [make_snapshot("coding_plan", "Coding Plan", 55.0)]
            return [
                make_snapshot("agent_plan", "Agent Plan", 15.0),
                make_snapshot("coding_plan", "Coding Plan", 55.0),
            ]

    mon = UsageMonitor(storage, client_factory=lambda *_: SplitClient())
    try:
        mon.start()
        wait_for(lambda: all(i.status == "ok" for i in mon.get_multi_state().items))
    finally:
        mon.stop()

    # Both split-scope plans must survive in the shared snapshot cache file without overwriting each other!
    source = QuotaSource.for_credentials(Settings(), shared)
    cached = storage.load_plan_snapshots(source)
    assert set(cached) == {"agent_plan", "coding_plan"}

    # Cold-start active_target_id preservation: persisted "<acct>:coding_plan" survives empty placeholder state
    # and resolves to "<acct>:coding_plan" once first live poll populates both plans.
    storage2 = Storage(tmp_path / "cold", FakeKeyring())
    a_dual = PlanAccountConfig("dual_1", "volcengine", "cn-beijing", "双套餐", True, "all")
    storage2.save_settings(Settings(accounts=(a_dual,), active_target_id="dual_1:coding_plan"))
    storage2.save_credentials(shared, "volcengine", account_id="dual_1")

    gate = threading.Event()

    class GatedDualClient:
        def query_all(self, *, plan_scope="all"):
            gate.wait(timeout=3.0)
            return [
                make_snapshot("agent_plan", "Agent Plan", 10.0),
                make_snapshot("coding_plan", "Coding Plan", 60.0),
            ]

    mon2 = UsageMonitor(storage2, client_factory=lambda *_: GatedDualClient())
    try:
        mon2.start()
        # Placeholder state during cold start before first poll finishes
        wait_for(lambda: mon2.get_multi_state().active_target_id == "dual_1")
        gate.set()
        wait_for(lambda: len(mon2.get_multi_state().items) == 2)
        assert mon2.get_multi_state().active_target_id == "dual_1:coding_plan"
        assert mon2.get_state().target_id == "dual_1:coding_plan"
    finally:
        gate.set()
        mon2.stop()


def test_update_preferences_uses_config_lock(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    mon = UsageMonitor(storage)
    entered = threading.Event()
    finished = threading.Event()

    def run_update():
        entered.set()
        mon.update_preferences(Settings(refresh_minutes=15, alert=AlertSettings(enabled=True, threshold_percent=25)))
        finished.set()

    with mon._config_lock:
        t = threading.Thread(target=run_update)
        t.start()
        assert entered.wait(timeout=1.0)
        assert not finished.wait(timeout=0.05)
    t.join(timeout=2.0)
    assert finished.is_set()
    assert mon._settings.refresh_minutes == 15
    assert mon._settings.alert.threshold_percent == 25


def test_settings_from_dict_antigravity_missing_or_invalid_region_preserves_accounts(tmp_path):
    saved_accounts = [
        {"account_id": "ag_local", "provider": "antigravity", "region": "local", "label": "AG"},
        {"account_id": "volc_work", "provider": "volcengine", "region": "cn-beijing", "label": "Volc"},
    ]
    missing_region = Settings.from_dict({"provider": "antigravity", "accounts": saved_accounts})
    assert missing_region.provider == "antigravity"
    assert missing_region.region == "local"
    assert [a.account_id for a in missing_region.accounts] == ["ag_local", "volc_work"]

    invalid_region = Settings.from_dict(
        {"provider": "antigravity", "region": "cn-beijing", "accounts": saved_accounts}
    )
    assert invalid_region.provider == "antigravity"
    assert invalid_region.region == "local"
    assert [a.account_id for a in invalid_region.accounts] == ["ag_local", "volc_work"]

    # Round-trip through Storage.load_settings preserves saved accounts instead of resetting Settings.
    import json

    storage = Storage(tmp_path, FakeKeyring())
    storage.save_settings(missing_region)
    raw = json.loads(storage.config_path.read_text(encoding="utf-8"))
    raw["settings"]["region"] = "cn-beijing"
    storage.config_path.write_text(json.dumps(raw), encoding="utf-8")
    loaded = storage.load_settings()
    assert loaded.provider == "antigravity"
    assert loaded.region == "local"
    assert [a.account_id for a in loaded.accounts] == ["ag_local", "volc_work"]


def test_prepare_saved_accounts_prunes_dangling_active_target_and_ignores_local_ls_creds(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    volc_a = PlanAccountConfig(account_id="volc_a", provider="volcengine", region="cn-beijing", label="A")
    volc_b = PlanAccountConfig(account_id="volc_b", provider="volcengine", region="cn-beijing", label="B")
    ag = PlanAccountConfig(account_id="ag_local", provider="antigravity", region="local", label="AG")

    mon = UsageMonitor(storage)
    mon.save_accounts(
        [volc_a, volc_b],
        credentials_updates={"volc_a": Credentials("AK_A", "SK_A"), "volc_b": Credentials("AK_B", "SK_B")},
        active_target_id="volc_a:coding_plan",
    )
    assert storage.load_settings().active_target_id == "volc_a:coding_plan"

    # Deleting the active account with active_target_id=None must clear dangling active_target_id.
    mon.save_accounts([volc_b], deleted_account_ids=["volc_a"])
    assert storage.load_settings().active_target_id == ""
    assert mon._settings.active_target_id == ""
    assert mon._requested_active_target_id == ""

    # Disabling the active account with active_target_id=None must also clear dangling active_target_id.
    mon.save_accounts([volc_b, ag], active_target_id="volc_b:agent_plan")
    assert storage.load_settings().active_target_id == "volc_b:agent_plan"
    mon.save_accounts([replace(volc_b, enabled=False), ag])
    assert storage.load_settings().active_target_id == ""
    assert mon._settings.active_target_id == ""

    # Saving a local_ls (antigravity) account ignores any stale credentials_updates entry.
    mon.save_accounts(
        [ag],
        credentials_updates={"ag_local": Credentials("STALE_AK", "STALE_SK")},
        deleted_account_ids=["volc_b"],
    )
    ag_slot = mon._slots["ag_local"]
    expected_local_source = QuotaSource.for_credentials(
        Settings(provider="antigravity", region="local"), None
    )
    assert ag_slot.credentials is None
    assert ag_slot.configured is True
    assert ag_slot.source == expected_local_source
    assert storage.load_credentials("antigravity", account_id="ag_local") is None



def test_prepare_saved_accounts_rollback_restores_prior_and_deletes_new(tmp_path):
    from token_plan_monitor.core.plan_account_sync import prepare_saved_accounts
    from token_plan_monitor.core.trends import trends_for_snapshot

    ring = FakeKeyring()
    storage = Storage(tmp_path, ring)
    volc_def_id = default_account_id("volcengine")
    prior = Credentials("AKLT-prior", "sk-prior")
    storage.save_credentials(prior, "volcengine", account_id=volc_def_id)

    a_def = PlanAccountConfig(volc_def_id, "volcengine", "cn-beijing", "默认", True, "all")
    a_new = PlanAccountConfig("acct_new", "bailian", "cn-beijing", "新百炼", True, "all")
    old_settings = Settings(provider="volcengine", accounts=(a_def,))
    storage.save_settings(old_settings)

    # Simulate save_settings failure after writing credentials for both accounts.
    real_save_settings = storage.save_settings
    storage.save_settings = lambda _s: (_ for _ in ()).throw(CacheError("disk full"))
    try:
        with pytest.raises(CacheError):
            prepare_saved_accounts(
                storage,
                old_settings,
                {},
                (a_def, a_new),
                credentials_updates={
                    volc_def_id: Credentials("AKLT-new", "sk-new"),
                    "acct_new": Credentials("LTAI-new", "sk-new"),
                },
                deleted_account_ids=(),
                active_target_id=None,
                next_rev=1,
                trends_fn=trends_for_snapshot,
            )
    finally:
        storage.save_settings = real_save_settings

    # Prior credentials restored for a_def; newly created credentials deleted for acct_new.
    assert storage.load_credentials("volcengine", account_id=volc_def_id) == prior
    assert storage.load_credentials("bailian", account_id="acct_new") is None


def test_switch_plan_view_coalesces_async_save_and_flushes_on_stop(tmp_path):
    ring = FakeKeyring()
    storage = Storage(tmp_path, ring)
    volc_id = default_account_id("volcengine")
    acct_v = PlanAccountConfig(volc_id, "volcengine", "cn-beijing", "火山", True, "all")
    acct_b = PlanAccountConfig("bailian_work", "bailian", "cn-beijing", "百炼", True, "all")
    storage.save_credentials(Credentials("AKLT-1", "sk-1"), "volcengine", account_id=volc_id)
    storage.save_credentials(Credentials("LTAI-2", "sk-2"), "bailian", account_id="bailian_work")
    storage.save_settings(Settings(provider="volcengine", accounts=(acct_v, acct_b), overview_mode="all"))

    published: list[MultiPlanViewState] = []
    mon = UsageMonitor(storage, on_multi_state=published.append)
    mon.save_accounts(
        [acct_v, acct_b],
        credentials_updates={
            volc_id: Credentials("AKLT-1", "sk-1"),
            "bailian_work": Credentials("LTAI-2", "sk-2"),
        },
    )
    mon.set_overview_mode("all")

    save_calls: list[Settings] = []
    orig_save = storage.save_settings
    storage.save_settings = lambda s: (save_calls.append(s), orig_save(s))[1]
    try:
        published.clear()
        multi = mon.switch_plan_view("bailian_work", overview_mode="single", persist_async=True)
        assert multi.active_target_id == "bailian_work"
        assert multi.overview_mode == "single"
        # Single _publish() and zero synchronous disk writes on the caller thread
        assert len(published) == 1
        assert save_calls == []
        # No-op switch does not publish or schedule extra writes
        mon.switch_plan_view("bailian_work", overview_mode="single", persist_async=True)
        assert len(published) == 1
        # stop() flushes pending settings immediately
        mon.stop()
        assert len(save_calls) == 1
        reloaded = storage.load_settings()
        assert reloaded.active_target_id == "bailian_work"
        assert reloaded.overview_mode == "single"

        # persist=False after an async switch must not leak the non-persisted target to disk
        mon.switch_plan_view(volc_id, overview_mode="all", persist_async=True)
        mon.set_active_target("bailian_work", persist=False)
        reloaded2 = storage.load_settings()
        assert reloaded2.active_target_id == volc_id
        assert reloaded2.overview_mode == "all"

        # save_accounts cancels pending async save and persists all accounts cleanly
        mon.switch_plan_view("bailian_work", overview_mode="single", persist_async=True)
        acct_extra = PlanAccountConfig("volc_2", "volcengine", "cn-beijing", "火山2", True, "all")
        mon.save_accounts(
            [acct_v, acct_b, acct_extra],
            credentials_updates={"volc_2": Credentials("AKLT-3", "sk-3")},
        )
        mon.stop()
        reloaded3 = storage.load_settings()
        assert len(reloaded3.accounts) == 3
    finally:
        storage.save_settings = orig_save


class _FakeTimer:
    """Deterministic stand-in for ``threading.Timer`` that never spawns threads."""

    def __init__(self, delay: float, function: Any, *args: Any, **kwargs: Any) -> None:
        self.delay = delay
        self.function = function
        self.args = args
        self.kwargs = kwargs
        self.daemon = False
        self.cancelled = False
        self.started = False

    def cancel(self) -> None:
        self.cancelled = True

    def start(self) -> None:
        self.started = True

    def fire(self) -> None:
        self.function(*self.args, **self.kwargs)


def _install_fake_timer(monkeypatch: pytest.MonkeyPatch):
    from token_plan_monitor.core import settings_saver

    monkeypatch.setattr(settings_saver.threading, "Timer", _FakeTimer)
    return settings_saver


def test_debounced_settings_saver_retries_failure_then_clears(monkeypatch):
    settings_saver = _install_fake_timer(monkeypatch)
    saver = settings_saver.DebouncedSettingsSaver(0.05)
    saver._has_pending = True
    attempts: list[Any] = []
    saved: list[Any] = []

    def save_fn(settings: Any) -> None:
        attempts.append(settings)
        if len(attempts) == 1:
            raise RuntimeError("disk full")
        saved.append(settings)

    saver.flush(threading.Lock(), threading.RLock(), Settings, save_fn)
    assert len(attempts) == 1
    # Failed flush restores pending and arms a bounded-backoff daemon timer.
    assert saver._has_pending is True
    retry = saver._retry_timer
    assert isinstance(retry, _FakeTimer)
    assert retry.delay == settings_saver._RETRY_BASE_DELAY_SECONDS
    assert retry.daemon is True
    assert retry.started is True

    retry.fire()
    assert len(attempts) == 2
    assert len(saved) == 1
    assert saver._has_pending is False
    assert saver._retry_timer is None
    assert saver._failure_count == 0


def test_debounced_settings_saver_cancel_stops_pending_retry(monkeypatch):
    settings_saver = _install_fake_timer(monkeypatch)
    saver = settings_saver.DebouncedSettingsSaver(0.05)
    saver._has_pending = True
    calls: list[Any] = []

    def save_fn(settings: Any) -> None:
        calls.append(settings)
        raise RuntimeError("disk full")

    saver.flush(threading.Lock(), threading.RLock(), Settings, save_fn)
    retry = saver._retry_timer
    assert isinstance(retry, _FakeTimer)
    assert retry.started is True

    saver.cancel()
    assert retry.cancelled is True
    assert saver._retry_timer is None
    assert saver._has_pending is False
    # A cancelled saver must not write, even if flush is invoked again.
    saver.flush(threading.Lock(), threading.RLock(), Settings, save_fn)
    assert len(calls) == 1


def test_debounced_settings_saver_schedule_supersedes_pending_retry(monkeypatch):
    settings_saver = _install_fake_timer(monkeypatch)
    saver = settings_saver.DebouncedSettingsSaver(0.05)
    saver._has_pending = True

    def save_fn(settings: Any) -> None:
        raise RuntimeError("disk full")

    saver.flush(threading.Lock(), threading.RLock(), Settings, save_fn)
    retry = saver._retry_timer
    assert isinstance(retry, _FakeTimer)

    scheduled: list[bool] = []
    saver.schedule(lambda: scheduled.append(True))
    assert retry.cancelled is True
    assert saver._retry_timer is None
    assert saver._has_pending is True
    saver.cancel()
    assert scheduled == []


def test_debounced_settings_saver_throttles_failure_logs_and_caps_backoff(monkeypatch, caplog):
    import logging

    settings_saver = _install_fake_timer(monkeypatch)
    saver = settings_saver.DebouncedSettingsSaver(0.05)
    saver._has_pending = True
    # Simulate a very high consecutive-failure count: the shift must be capped
    # instead of computing an enormous 2**failure.
    saver._failure_count = 1000

    def save_fn(settings: Any) -> None:
        raise RuntimeError("disk full")

    with caplog.at_level(logging.DEBUG, logger="token_plan_monitor.core.settings_saver"):
        saver.flush(threading.Lock(), threading.RLock(), Settings, save_fn)
        retry = saver._retry_timer
        assert isinstance(retry, _FakeTimer)
        assert retry.delay == settings_saver._RETRY_MAX_DELAY_SECONDS
        retry.fire()
        retry2 = saver._retry_timer
        assert isinstance(retry2, _FakeTimer)
        assert retry2.delay == settings_saver._RETRY_MAX_DELAY_SECONDS

    errors = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1
    debug_messages = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.DEBUG and "Failed to flush" in record.getMessage()
    ]
    assert debug_messages

    saver.cancel()
    assert retry2.cancelled is True


def test_debounced_settings_saver_cancel_during_flush_does_not_rearm(monkeypatch):
    settings_saver = _install_fake_timer(monkeypatch)
    saver = settings_saver.DebouncedSettingsSaver(0.05)
    saver._has_pending = True

    def save_fn(settings: Any) -> None:
        # Simulates the narrow race: cancel() lands after flush claimed the
        # pending state but while save_fn is still executing.
        saver.cancel()
        raise RuntimeError("disk full")

    saver.flush(threading.Lock(), threading.RLock(), Settings, save_fn)
    assert saver._retry_timer is None
    assert saver._has_pending is False
    assert saver._failure_count == 0


def test_debounced_settings_saver_schedule_during_flush_supersedes_retry(monkeypatch):
    settings_saver = _install_fake_timer(monkeypatch)
    saver = settings_saver.DebouncedSettingsSaver(0.05)
    saver._has_pending = True

    def save_fn(settings: Any) -> None:
        # A newer edit schedules another debounced save mid-flush.
        saver.schedule(lambda: None)
        raise RuntimeError("disk full")

    saver.flush(threading.Lock(), threading.RLock(), Settings, save_fn)
    # The newer schedule owns persistence now: no retry chain is re-armed.
    assert saver._retry_timer is None
    assert saver._has_pending is True
    assert isinstance(saver._timer, _FakeTimer)
    saver.cancel()


def test_monitor_stop_cancels_retry_when_final_flush_keeps_failing(tmp_path, monkeypatch):
    _install_fake_timer(monkeypatch)
    ring = FakeKeyring()
    storage = Storage(tmp_path, ring)
    storage.save_settings(Settings())
    mon = UsageMonitor(storage)
    mon._settings_saver.schedule(mon._flush_pending_settings_save)
    assert isinstance(mon._settings_saver._timer, _FakeTimer)

    attempts: list[int] = []

    def failing_save(_settings: Any) -> None:
        attempts.append(1)
        raise CacheError("disk full")

    monkeypatch.setattr(storage, "save_settings", failing_save)
    mon.stop()

    saver = mon._settings_saver
    assert attempts  # the final flush was actually attempted
    assert saver._has_pending is False
    assert saver._retry_timer is None
    assert saver._timer is None
