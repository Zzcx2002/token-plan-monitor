from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
import requests

from token_plan_monitor.core.history import QuotaSource
from token_plan_monitor.core.models import (
    PROVIDER_XIAOMI_MIMO,
    AuthenticationError,
    ConfigurationError,
    NetworkError,
    NoActivePlanError,
    ParseError,
    ProviderError,
    Settings,
    TransientProviderError,
    api_key_credentials,
)
from token_plan_monitor.core.plan_poll_runner import run_test_plan_account
from token_plan_monitor.core.plan_profiles import PlanAccountConfig
from token_plan_monitor.core.settings_rules import (
    FieldValidationError,
    validate_configuration,
    validate_plan_account_form,
)
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.providers.mimo import (
    XiaomiMiMoTokenPlanClient,
    parse_token_plan_snapshot,
)


class _FakeResponse:
    def __init__(self, status_code: int, payload: Any, headers: dict[str, str] | None = None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self) -> Any:
        return self._payload


class _FakeSession:
    def __init__(self, handler):
        self._handler = handler
        self.calls: list[dict[str, Any]] = []
        self.closed = False

    def request(self, **kwargs):
        self.calls.append(kwargs)
        return self._handler(kwargs)

    def close(self) -> None:
        self.closed = True


def test_parse_token_plan_snapshot_monthly_and_long_cycle():
    now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    snap = parse_token_plan_snapshot(
        {
            "object": "token_plan",
            "plan_code": "lite",
            "period": {
                "start_at": "2026-06-01 00:00:00",
                "end_at": "2026-07-01 00:00:00",
            },
            "quota": {
                "total_credits": 4100000000,
                "used_credits": 150000000,
                "remaining_credits": 3950000000,
            },
        },
        now,
    )
    assert snap.plan_type == "token_plan"
    assert snap.plan_name == "Token Plan Lite"
    assert len(snap.windows) == 1
    w = snap.windows[0]
    assert w.kind == "monthly"
    assert w.label is None
    assert w.quota == 4100000000.0
    assert w.used == 150000000.0
    assert w.used_percent == pytest.approx(150000000 / 4100000000 * 100.0)
    assert w.reset_at == datetime(2026, 7, 1, 0, 0, tzinfo=UTC)

    long_snap = parse_token_plan_snapshot(
        {
            "object": "token_plan",
            "plan_code": "pro",
            "period": {
                "start_at": "2026-09-21 23:59:59",
                "end_at": "2027-09-21 23:59:59",
            },
            "quota": {
                "total_credits": 10000000,
                "remaining_credits": 8500000,
            },
        },
        now,
    )
    assert long_snap.plan_name == "Token Plan Pro"
    assert long_snap.windows[0].label == "当前周期"
    assert long_snap.windows[0].used == 1500000.0
    assert long_snap.windows[0].used_percent == pytest.approx(15.0)


def test_parse_token_plan_snapshot_keeps_raw_over_quota_percent():
    # Model invariant (see core/presentation.display_remaining): the model keeps
    # the reported value raw; only drawing/text surfaces clamp. Over-quota usage
    # must NOT be clamped here — history_chart.split_cycles reads raw values and
    # would see a fake reset cycle at the first clamped sample after upgrade.
    now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    over_quota = parse_token_plan_snapshot(
        {
            "object": "token_plan",
            "plan_code": "lite",
            "quota": {
                "total_credits": 1000,
                "used_credits": 1500,
                "remaining_credits": 0,
            },
        },
        now,
    )
    assert over_quota.windows[0].used_percent == pytest.approx(150.0)
    # Display-side clamping is what the UI consumes.
    from token_plan_monitor.core.presentation import remaining_percent

    assert remaining_percent(over_quota.windows[0].used_percent) == 0.0


@pytest.mark.parametrize(
    ("region", "expected_host"),
    [
        ("cn", "token-plan-cn.xiaomimimo.com"),
        ("sgp", "token-plan-sgp.xiaomimimo.com"),
        ("ams", "token-plan-ams.xiaomimimo.com"),
    ],
)
def test_mimo_token_plan_client_regional_urls_and_headers(region: str, expected_host: str):
    sess = _FakeSession(
        lambda _kw: _FakeResponse(
            200,
            {
                "object": "token_plan",
                "plan_code": "pro",
                "quota": {"total_credits": 1000, "used_credits": 250},
            },
        )
    )
    client = XiaomiMiMoTokenPlanClient(
        Settings(provider=PROVIDER_XIAOMI_MIMO, region=region),
        api_key_credentials("tp-secret-token"),
        session=sess,
        clock=lambda: datetime(2026, 12, 1, tzinfo=UTC),
    )
    snaps = client.query_all(plan_scope="token_plan")
    assert len(snaps) == 1
    assert snaps[0].windows[0].used_percent == pytest.approx(25.0)
    assert sess.calls[0]["url"] == f"https://{expected_host}/v1/platform/token_plan"
    assert sess.calls[0]["headers"]["Authorization"] == "Bearer tp-secret-token"
    assert sess.calls[0]["allow_redirects"] is False


def test_mimo_token_plan_client_error_classification():
    settings = Settings(provider=PROVIDER_XIAOMI_MIMO, region="cn")
    creds = api_key_credentials("tp-secret-token")

    with pytest.raises(ConfigurationError):
        XiaomiMiMoTokenPlanClient(settings, None, session=_FakeSession(lambda _kw: None)).query()

    with pytest.raises(AuthenticationError):
        XiaomiMiMoTokenPlanClient(
            settings,
            creds,
            session=_FakeSession(lambda _kw: _FakeResponse(401, {"error": {"code": "invalid_api_key", "message": "bad key"}})),
        ).query()

    with pytest.raises(NoActivePlanError):
        XiaomiMiMoTokenPlanClient(
            settings,
            creds,
            session=_FakeSession(lambda _kw: _FakeResponse(404, {"error": {"code": "not_found", "message": "no plan"}})),
        ).query()

    with pytest.raises(TransientProviderError) as exc_info:
        XiaomiMiMoTokenPlanClient(
            settings,
            creds,
            session=_FakeSession(lambda _kw: _FakeResponse(429, {"error": {"code": "rate_limit", "message": "slow down"}}, {"Retry-After": "12"})),
        ).query()
    assert exc_info.value.retry_after == 12.0

    with pytest.raises(ProviderError):
        XiaomiMiMoTokenPlanClient(
            settings,
            creds,
            session=_FakeSession(lambda _kw: _FakeResponse(302, {})),
        ).query()

    with pytest.raises(ParseError):
        XiaomiMiMoTokenPlanClient(
            settings,
            creds,
            session=_FakeSession(lambda _kw: _FakeResponse(200, {"plan_code": "pro", "quota": {}})),
        ).query()

    def raise_conn(_kw):
        raise requests.exceptions.ConnectTimeout("timed out")

    with pytest.raises(NetworkError):
        XiaomiMiMoTokenPlanClient(settings, creds, session=_FakeSession(raise_conn)).query()


def test_api_key_credentials_validation_and_storage_roundtrip(tmp_path):
    creds1 = api_key_credentials("tp-alpha-123")
    creds2 = api_key_credentials("tp-beta-456")
    assert "tp-alpha-123" not in repr(creds1)
    assert creds1.access_key_id.startswith("key:")
    assert creds1.secret_access_key == "tp-alpha-123"
    assert QuotaSource.for_credentials(Settings(provider=PROVIDER_XIAOMI_MIMO, region="cn"), creds1) != (
        QuotaSource.for_credentials(Settings(provider=PROVIDER_XIAOMI_MIMO, region="cn"), creds2)
    )

    with pytest.raises(FieldValidationError) as exc_sk:
        validate_plan_account_form(PROVIDER_XIAOMI_MIMO, "", "sk-payg", "cn")
    assert exc_sk.value.field == "sk"

    with pytest.raises(FieldValidationError) as exc_empty:
        validate_configuration(PROVIDER_XIAOMI_MIMO, "", "", "cn", "15", None)
    assert exc_empty.value.field == "sk"

    acct, saved = validate_plan_account_form(PROVIDER_XIAOMI_MIMO, "", "tp-my-key", "", "MiMo 个人")
    assert acct.region == "cn"
    assert saved is not None and saved.secret_access_key == "tp-my-key"

    reused_cfg, reused_creds = validate_configuration(PROVIDER_XIAOMI_MIMO, "", "", "sgp", "15", saved)
    assert reused_cfg.region == "sgp"
    assert reused_creds == saved

    loaded_settings = Settings.from_dict({"provider": PROVIDER_XIAOMI_MIMO})
    assert loaded_settings.provider == PROVIDER_XIAOMI_MIMO
    assert loaded_settings.region == "cn"

    class _MemKeyring:
        def __init__(self):
            self.data: dict[tuple[str, str], str] = {}

        def get_password(self, service: str, username: str):
            return self.data.get((service, username))

        def set_password(self, service: str, username: str, value: str):
            self.data[(service, username)] = value

    storage = Storage(data_dir=tmp_path, keyring_backend=_MemKeyring())
    storage.save_credentials(saved, PROVIDER_XIAOMI_MIMO, account_id=acct.account_id)
    loaded = storage.load_credentials(PROVIDER_XIAOMI_MIMO, account_id=acct.account_id)
    assert loaded == saved

    snaps = run_test_plan_account(
        storage,
        lambda s, c: XiaomiMiMoTokenPlanClient(
            s,
            c,
            session=_FakeSession(
                lambda _kw: _FakeResponse(
                    200,
                    {"object": "token_plan", "plan_code": "pro", "quota": {"total_credits": 100, "used_credits": 10}},
                )
            ),
        ),
        loaded_settings,
        PlanAccountConfig(account_id=acct.account_id, provider=PROVIDER_XIAOMI_MIMO, region="cn"),
        None,
    )
    assert len(snaps) == 1
    assert snaps[0].plan_name == "Token Plan Pro"


def test_mimo_401_not_found_and_500_token_error_classification_and_catalog():
    from token_plan_monitor.core.model_catalog import catalog_origin, models_url_for, official_catalog

    settings = Settings(provider=PROVIDER_XIAOMI_MIMO, region="cn")
    creds = api_key_credentials("tp-secret-token")

    with pytest.raises(AuthenticationError):
        XiaomiMiMoTokenPlanClient(
            settings,
            creds,
            session=_FakeSession(lambda _kw: _FakeResponse(401, {"error": {"code": "api_key_not_found", "message": "not found"}})),
        ).query()

    with pytest.raises(TransientProviderError):
        XiaomiMiMoTokenPlanClient(
            settings,
            creds,
            session=_FakeSession(lambda _kw: _FakeResponse(500, {"error": {"code": "token_plan_internal_error", "message": "boom"}})),
        ).query()

    assert models_url_for("https://token-plan-cn.xiaomimimo.com/anthropic") == "https://token-plan-cn.xiaomimimo.com/v1/models"
    origin = catalog_origin("https://token-plan-cn.xiaomimimo.com/anthropic")
    assert origin == "https://token-plan-cn.xiaomimimo.com"
    assert official_catalog(PROVIDER_XIAOMI_MIMO, "https://token-plan-cn.xiaomimimo.com/anthropic", origin) is True
