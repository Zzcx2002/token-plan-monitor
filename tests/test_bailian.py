import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, parse_qsl, urlsplit

import pytest
import requests

from token_plan_monitor.core.models import (
    AuthenticationError,
    Credentials,
    NetworkError,
    NoActivePlanError,
    ParseError,
    ProviderError,
    QuotaWindow,
    Settings,
    TransientProviderError,
)
from token_plan_monitor.providers.aliyun_signer import EMPTY_BODY_SHA256
from token_plan_monitor.providers.bailian import (
    CODING_PLAN_USAGE_API,
    TOKEN_PLAN_SUBSCRIPTION_API,
    TOKEN_PLAN_USAGE_API,
    BailianClient,
    _reject_unofficial_host,
    parse_coding_plan_windows,
    parse_token_plan_windows,
    token_plan_spec_suffix,
    unwrap_console_payload,
    valid_coding_plan_instance,
)

NOW = datetime(2026, 11, 2, tzinfo=UTC)
RESET_MS = 1_785_868_560_000
RESET_AT = datetime.fromtimestamp(RESET_MS / 1000, UTC)


class FakeResponse:
    def __init__(self, body, status=200):
        self.body = body
        self.status_code = status

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


class FakeSession:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make_client(*outcomes):
    session = FakeSession(*outcomes)
    client = BailianClient(
        Settings(provider="bailian"),
        Credentials("LTAItest", "secret"),
        session=session,
        clock=lambda: NOW,
    )
    return client, session


def token_response(token="token-1"):
    return FakeResponse({"cliAccessToken": token, "Success": True})


def gateway(payload):
    """Success envelope: business payload nested under data.DataV2.data.data."""
    return FakeResponse({
        "code": "200",
        "data": {"success": True, "DataV2": {"data": {"data": payload}}},
        "httpStatusCode": "200",
    })


def gateway_failure(error_code, message="denied", status=200):
    return FakeResponse({
        "code": "200",
        "data": {"success": False, "errorCode": error_code, "errorMsg": message},
    }, status=status)


def subscription_payload(spec="standard"):
    return {"instanceCode": "sfm_tokenplansolo_public_cn-test", "specCode": spec,
            "status": "VALID"}


def coding_payload():
    return {
        "codingPlanInstanceInfos": [
            {"status": "EXPIRED", "instanceType": "Old"},
            {
                "status": "VALID",
                "instanceType": "Standard",
                "codingPlanQuotaInfo": {
                    "per5HourUsedQuota": 28,
                    "per5HourTotalQuota": 100,
                    "per5HourQuotaNextRefreshTime": RESET_MS,
                    "perWeekUsedQuota": 0,
                    "perWeekTotalQuota": 0,
                    "perBillMonthUsedQuota": 810,
                    "perBillMonthTotalQuota": 1000,
                },
            },
        ]
    }


# ----------------------------------------------------------------------
# Pure parsing
# ----------------------------------------------------------------------


def test_token_plan_ratios_become_percentages_with_epoch_reset():
    windows = parse_token_plan_windows({"per1MonthPercentage": 0.5, "per1MonthResetTime": RESET_MS})
    assert windows == (QuotaWindow(kind="monthly", used_percent=50.0, reset_at=RESET_AT),)


def test_token_plan_windows_are_discovered_and_ordered_by_duration():
    payload = {
        "per1MonthPercentage": 0.9,
        "per1WeekPercentage": 0.4,
        "per1WeekResetTime": RESET_MS,
        "per5HourPercentage": 0.1,
        "requestId": "ignored",
    }
    kinds = [window.kind for window in parse_token_plan_windows(payload)]
    assert kinds == ["five_hour", "weekly", "monthly"]


def test_token_plan_ignores_unknown_windows_and_non_numeric_fields():
    payload = {
        "per2DayPercentage": 0.2,
        "per1MonthPercentage": "not-a-number",
        "per1MonthResetTime": RESET_MS,
    }
    assert parse_token_plan_windows(payload) == ()


def test_token_plan_skips_window_without_percentage():
    assert parse_token_plan_windows({"per1MonthResetTime": RESET_MS}) == ()


def test_token_plan_rejects_non_object_payload():
    with pytest.raises(ParseError):
        parse_token_plan_windows(["nope"])


def test_coding_plan_picks_first_valid_instance_and_skips_zero_totals():
    instance = valid_coding_plan_instance(coding_payload())
    windows = parse_coding_plan_windows(instance)
    assert [window.kind for window in windows] == ["five_hour", "monthly"]
    five_hour, monthly = windows
    assert five_hour.used_percent == pytest.approx(28.0)
    assert (five_hour.quota, five_hour.used) == (100.0, 28.0)
    assert five_hour.reset_at == RESET_AT
    assert monthly.used_percent == pytest.approx(81.0)


def test_coding_plan_reports_no_instance_without_valid_status():
    assert valid_coding_plan_instance({"codingPlanInstanceInfos": [{"status": "EXPIRED"}]}) is None
    assert valid_coding_plan_instance({}) is None


def test_coding_plan_rejects_non_list_instances():
    with pytest.raises(ParseError):
        valid_coding_plan_instance({"codingPlanInstanceInfos": {"status": "VALID"}})


def test_unwrap_console_payload_follows_datav2_then_falls_back():
    payload = {"per1MonthPercentage": 0.25}
    assert unwrap_console_payload({"data": {"DataV2": {"data": {"data": payload}}}}) == payload
    assert unwrap_console_payload({"data": {"data": payload}}) == payload
    assert unwrap_console_payload({"data": {"DataV2": {}}}) == {}
    assert unwrap_console_payload({"data": {"flat": 1}}) == {"flat": 1}
    assert unwrap_console_payload([]) == {}


# ----------------------------------------------------------------------
# Client behaviour
# ----------------------------------------------------------------------


def test_query_uses_token_plan_windows_when_present():
    client, session = make_client(
        token_response(),
        gateway({"per5HourPercentage": 0.43, "per5HourResetTime": RESET_MS}),
        gateway(subscription_payload()),
    )
    snapshot = client.query()
    assert snapshot.plan_type == "token_plan"
    assert snapshot.plan_name == "Token Plan 个人版 Standard"
    assert snapshot.windows[0].kind == "five_hour"
    assert snapshot.windows[0].used_percent == 43.0
    assert snapshot.windows[0].quota is None
    assert len(session.calls) == 3
    assert TOKEN_PLAN_SUBSCRIPTION_API.replace("/", "%2F") in session.calls[2]["url"]


def test_token_plan_tier_is_decoration_and_survives_subscription_failure():
    client, _ = make_client(
        token_response(),
        gateway({"per1MonthPercentage": 0.43, "per1MonthResetTime": RESET_MS}),
        gateway_failure("InvalidParameter", "bad arg"),
    )
    snapshot = client.query()
    assert snapshot.plan_name == "Token Plan 个人版"
    assert snapshot.windows[0].used_percent == 43.0


def test_token_plan_spec_suffix_capitalises_and_tolerates_missing_shapes():
    assert token_plan_spec_suffix(subscription_payload("lite")) == " Lite"
    assert token_plan_spec_suffix(subscription_payload("essential")) == " Essential"
    assert token_plan_spec_suffix(subscription_payload("pro")) == " Pro"
    assert token_plan_spec_suffix(subscription_payload("  standard ")) == " Standard"
    assert token_plan_spec_suffix({}) == ""
    assert token_plan_spec_suffix({"specCode": "  "}) == ""
    assert token_plan_spec_suffix({"specCode": 3}) == ""
    # A 404 body wrapped in a success envelope carries no specCode.
    assert token_plan_spec_suffix({"path": "/x", "error": "Not Found", "status": 404}) == ""
    assert token_plan_spec_suffix([]) == ""


def test_second_query_reuses_the_cached_bearer_token():
    # Review P1-7: the token cache is per-instance. While the monitor rebuilt
    # the client every refresh this reuse was dead code and every refresh paid
    # an extra GenerateCLIAccessToken round-trip.
    client, session = make_client(
        token_response(),
        gateway({"per5HourPercentage": 0.43, "per5HourResetTime": RESET_MS}),
        gateway(subscription_payload()),
        gateway({"per5HourPercentage": 0.44, "per5HourResetTime": RESET_MS}),
    )
    client.query()
    second = client.query()
    assert second.windows[0].used_percent == 44.0
    # One token mint + usage/subscription on first query + usage only on second (specCode cached 1h).
    assert len(session.calls) == 4
    assert session.calls[1]["headers"]["Authorization"] == "Bearer token-1"
    assert session.calls[2]["headers"]["Authorization"] == "Bearer token-1"
    assert session.calls[3]["headers"]["Authorization"] == "Bearer token-1"


def test_close_releases_the_session_and_tolerates_fakes_without_close():
    client, session = make_client()
    client.close()  # FakeSession has no close(): the guard must not raise
    closed = []
    session.close = lambda: closed.append(1)
    client.close()
    assert closed == [1]


def test_token_request_is_signed_against_model_studio_with_empty_body():
    client, session = make_client(
        token_response(),
        gateway({"per1MonthPercentage": 0.1}),
        gateway(subscription_payload()),
    )
    client.query()
    token_call, gateway_call, _subscription_call = session.calls
    assert token_call["url"].startswith("https://modelstudio.cn-beijing.aliyuncs.com/")
    assert token_call["data"] == b""
    assert token_call["headers"]["x-acs-content-sha256"] == EMPTY_BODY_SHA256
    assert token_call["headers"]["x-acs-action"] == "GenerateCLIAccessToken"
    assert token_call["headers"]["authorization"].startswith("ACS3-HMAC-SHA256 Credential=LTAItest,")
    assert token_call["verify"] is True and token_call["allow_redirects"] is False


def test_gateway_call_is_form_encoded_with_bearer_token():
    client, session = make_client(
        token_response(),
        gateway({"per1MonthPercentage": 0.1}),
        gateway(subscription_payload()),
    )
    client.query()
    gateway_call = session.calls[1]
    parsed = urlsplit(gateway_call["url"])
    assert parsed.hostname == "bailian-cs.console.aliyun.com"
    query = dict(parse_qsl(parsed.query))
    assert query["api"] == TOKEN_PLAN_USAGE_API
    assert query["action"] == "BroadScopeAspnGateway"
    assert gateway_call["headers"]["Authorization"] == "Bearer token-1"
    form = parse_qs(gateway_call["data"].decode("utf-8"))
    params = json.loads(form["params"][0])
    assert params["Api"] == TOKEN_PLAN_USAGE_API
    assert params["Data"]["cornerstoneParam"]["consoleSite"] == "BAILIAN_ALIYUN"
    assert form["region"] == ["cn-beijing"]


def test_query_falls_back_to_coding_plan():
    client, session = make_client(
        token_response(),
        gateway({}),
        gateway(coding_payload()),
    )
    snapshot = client.query()
    assert snapshot.plan_type == "coding_plan"
    assert snapshot.plan_name == "Coding Plan Standard"
    assert len(snapshot.windows) == 2
    assert TOKEN_PLAN_USAGE_API.replace("/", "%2F") in session.calls[1]["url"]
    assert CODING_PLAN_USAGE_API in session.calls[2]["url"]


def test_query_requires_some_active_subscription():
    client, _ = make_client(
        token_response(),
        gateway({}),
        gateway({"codingPlanInstanceInfos": []}),
    )
    with pytest.raises(NoActivePlanError):
        client.query()


def test_expired_console_token_is_minted_once_and_retried():
    client, session = make_client(
        token_response("token-1"),
        gateway_failure("Console.NotLogined"),
        token_response("token-2"),
        gateway({"per1MonthPercentage": 0.2}),
        gateway(subscription_payload()),
    )
    snapshot = client.query()
    assert snapshot.windows[0].used_percent == 20.0
    bearer = [call["headers"].get("Authorization") for call in session.calls]
    assert bearer[1] == "Bearer token-1"
    assert bearer[3] == "Bearer token-2"


def test_repeated_not_logined_becomes_an_authentication_error():
    client, _ = make_client(
        token_response(),
        gateway_failure("Console.NotLogined"),
        token_response(),
        gateway_failure("Console.NotLogined"),
    )
    with pytest.raises(AuthenticationError):
        client.query()


def test_gateway_business_error_maps_to_provider_error():
    client, _ = make_client(token_response(), gateway_failure("InvalidParameter", "bad arg"))
    with pytest.raises(ProviderError):
        client.query()


def test_gateway_permission_error_maps_to_authentication_error():
    client, _ = make_client(token_response(), gateway_failure("NoPermission", "denied"))
    with pytest.raises(AuthenticationError):
        client.query()


def test_team_not_authorised_points_at_the_console_account_management_fix():
    client, _ = make_client(
        token_response(),
        gateway_failure("BailianGateway.Team.NotAuthorised", "team not authorised"),
    )
    with pytest.raises(AuthenticationError) as failure:
        client.query()
    message = failure.value.message
    # Actionable guidance plus the raw code, so the user can fix it in the console.
    assert "账号管理" in message
    assert "BailianGateway.Team.NotAuthorised" in message
    assert failure.value.category == "authentication"


def test_gateway_server_error_envelope_is_transient():
    client, _ = make_client(
        token_response(), gateway_failure("ServiceUnavailable", "busy", status=503)
    )
    with pytest.raises(TransientProviderError):
        client.query()


def test_token_pop_error_maps_to_authentication_error():
    client, _ = make_client(
        FakeResponse({"Code": "InvalidAccessKeyId.NotFound", "Message": "bad ak"}, status=403)
    )
    with pytest.raises(AuthenticationError):
        client.query()


def test_transient_http_statuses_map_to_transient_errors():
    for status in (429, 503):
        client, _ = make_client(FakeResponse(ValueError("not json"), status=status))
        with pytest.raises(TransientProviderError):
            client.query()


def test_network_failures_are_recoverable_errors():
    client, _ = make_client(requests.ConnectionError("boom"))
    with pytest.raises(NetworkError):
        client.query()


def test_unofficial_hosts_are_refused():
    for url in (
        "http://modelstudio.cn-beijing.aliyuncs.com/x",
        "https://evil.example.com/cli/api.json",
        "https://modelstudio.cn-beijing.aliyuncs.com.evil.example.com/",
    ):
        with pytest.raises(ProviderError):
            _reject_unofficial_host(url)


def test_official_hosts_are_allowed():
    _reject_unofficial_host("https://bailian-cs.console.aliyun.com/cli/api.json")
    _reject_unofficial_host("https://modelstudio.cn-beijing.aliyuncs.com/modelstudio/cli/generateAccessToken")


@pytest.mark.parametrize("body", [{}, ValueError("not JSON")])
def test_gateway_401_refreshes_cached_token_once(body):
    client, session = make_client(
        token_response("old"), gateway({"x": 1}), FakeResponse(body, 401),
        token_response("new"), gateway({"x": 2}))
    client._console_call("test", {})
    client._console_call("test", {})
    bearer = [call["headers"].get("Authorization", "") for call in session.calls]
    assert [value for value in bearer if value.startswith("Bearer")] == ["Bearer old", "Bearer old", "Bearer new"]


def test_repeated_401_invalidates_rejected_token_and_403_does_not_renew():
    client, session = make_client(token_response(), FakeResponse({}, 401), token_response(), FakeResponse({}, 401))
    with pytest.raises(AuthenticationError):
        client._console_call("test", {})
    assert client._token is None and len(session.calls) == 4
    client, session = make_client(token_response(), gateway_failure("NotLogined", status=403))
    with pytest.raises(AuthenticationError):
        client._console_call("test", {})
    assert len(session.calls) == 2


def test_token_plan_accepts_iso8601_reset_time_and_rejects_overflow():
    windows = parse_token_plan_windows({
        "per5HourPercentage": 0.25,
        "per5HourResetTime": "2026-11-02T12:00:00Z",
    })
    assert len(windows) == 1
    assert windows[0].used_percent == 25.0
    assert windows[0].reset_at == datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    with pytest.raises(ParseError):
        parse_token_plan_windows({"per5HourPercentage": 1e308})
    with pytest.raises(ParseError):
        parse_coding_plan_windows({
            "codingPlanQuotaInfo": {"per5HourUsedQuota": 1e308, "per5HourTotalQuota": 1e-10}
        })


@pytest.mark.parametrize(
    "secondary_outcome",
    [
        gateway_failure("AccessDenied", "no coding perm", status=403),
        FakeResponse({}, status=503),
        requests.ConnectionError("timeout"),
        gateway_failure("InternalError", "boom", status=500),
    ],
)
def test_bailian_query_all_keeps_token_plan_when_secondary_fails(secondary_outcome, caplog):
    client, _ = make_client(
        token_response(),
        gateway({"per5HourPercentage": 0.2}),
        gateway({"specCode": "pro"}),
        secondary_outcome,
    )
    with caplog.at_level("WARNING"):
        snaps = client.query_all(plan_scope="all")
    assert [s.plan_type for s in snaps] == ["token_plan"]
    assert any("Coding Plan" in rec.message for rec in caplog.records)


def test_bailian_query_all_least_privilege_primary_403_and_symmetry():
    coding_ok = gateway({
        "codingPlanInstanceInfos": [{
            "status": "VALID",
            "instanceType": "Lite",
            "codingPlanQuotaInfo": {"per5HourUsedQuota": 10, "per5HourTotalQuota": 100},
        }]
    })
    client_lp, _ = make_client(
        token_response(),
        gateway_failure("AccessDenied", "no token plan perm", status=403),
        coding_ok,
    )
    assert [s.plan_type for s in client_lp.query_all(plan_scope="all")] == ["coding_plan"]

    # Symmetry: empty primary + 404/NoSubscription secondary vs 503 secondary
    client_404, _ = make_client(
        token_response(),
        gateway({}),
        gateway_failure("NoSubscription", "none", status=404),
    )
    with pytest.raises(ProviderError):
        client_404.query_all(plan_scope="all")

    client_503, _ = make_client(
        token_response(),
        gateway({}),
        FakeResponse({}, status=503),
    )
    with pytest.raises(TransientProviderError):
        client_503.query_all(plan_scope="all")


def test_bailian_query_all_primary_403_does_not_mask_secondary_transient_or_network_error():
    client_503, _ = make_client(
        token_response(),
        gateway_failure("AccessDenied", "no token plan perm", status=403),
        FakeResponse({}, status=503),
    )
    with pytest.raises(TransientProviderError):
        client_503.query_all(plan_scope="all")

    client_net, _ = make_client(
        token_response(),
        gateway_failure("AccessDenied", "no token plan perm", status=403),
        requests.ConnectionError("timeout"),
    )
    with pytest.raises(NetworkError):
        client_net.query_all(plan_scope="all")


def test_keepalive_reset_retries_and_auth_error_clears_token():
    coding_ok = gateway({
        "codingPlanInstanceInfos": [{
            "status": "VALID",
            "instanceType": "Lite",
            "codingPlanQuotaInfo": {"per5HourUsedQuota": 10, "per5HourTotalQuota": 100},
        }]
    })
    client_retry, session = make_client(
        requests.ConnectionError(ConnectionResetError("reset by peer")),
        token_response(),
        FakeResponse({}, status=503),
        coding_ok,
    )
    snaps = client_retry.query_all(plan_scope="all")
    assert [s.plan_type for s in snaps] == ["coding_plan"]
    assert len(session.calls) == 4

    client_auth, _ = make_client(
        token_response(),
        gateway_failure("InvalidAccessKeyId.NotFound", "bad ak", status=403),
    )
    with pytest.raises(AuthenticationError):
        client_auth.query()
    assert client_auth._token is None



def test_http_common_retry_after_overflow_protocol_error_and_two_plans(caplog):
    import logging

    from token_plan_monitor.core.models import NoActivePlanError, decode_json
    from token_plan_monitor.providers.http_common import (
        _is_stale_keepalive_reset,
        parse_retry_after,
        query_two_plans,
    )

    # parse_retry_after overflow on dt.astimezone(UTC) returns None instead of raising.
    assert parse_retry_after({"Retry-After": "Fri, 31 Dec 9999 23:59:59 -0500"}) is None

    # Bare ProtocolError (e.g. IncompleteRead) must NOT be treated as stale keepalive reset.
    class ProtocolError(Exception):
        pass

    assert _is_stale_keepalive_reset(ProtocolError("IncompleteRead")) is False
    assert _is_stale_keepalive_reset(ProtocolError(ConnectionResetError("reset"))) is True

    # decode_json forwards retry_after to TransientProviderError on non-JSON 429.
    class NonJson429:
        status_code = 429
        def json(self):
            raise ValueError("not json")

    with pytest.raises(TransientProviderError) as exc_info:
        decode_json(NonJson429(), service="S", what="W", auth_hint="A", retry_after=12.0)
    assert exc_info.value.retry_after == 12.0

    # query_two_plans re-raises TransientProviderError when plan2 fails with permission denied.
    with pytest.raises(TransientProviderError):
        query_two_plans(
            lambda: (_ for _ in ()).throw(TransientProviderError("busy")),
            lambda: (_ for _ in ()).throw(AuthenticationError("AccessDenied")),
            is_no_plan_fn=lambda e: False,
            is_perm_denied_fn=lambda e: "AccessDenied" in e.message,
            logger=logging.getLogger("test"),
            provider_label="P",
            plan1_label="P1",
            plan2_label="P2",
            no_plan_message="none",
        )

    # query_two_plans catches NoActivePlanError cleanly on both plans.
    with pytest.raises(NoActivePlanError):
        query_two_plans(
            lambda: (_ for _ in ()).throw(NoActivePlanError("no p1")),
            lambda: (_ for _ in ()).throw(NoActivePlanError("no p2")),
            is_no_plan_fn=lambda e: False,
            is_perm_denied_fn=lambda e: False,
            logger=logging.getLogger("test"),
            provider_label="P",
            plan1_label="P1",
            plan2_label="P2",
            no_plan_message="none",
        )
