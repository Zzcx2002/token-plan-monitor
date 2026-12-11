from datetime import UTC, datetime

import pytest
import requests

from token_plan_monitor.core.models import (
    AuthenticationError,
    Credentials,
    NetworkError,
    NoActivePlanError,
    ParseError,
    ProviderError,
    Settings,
    TransientProviderError,
)
from token_plan_monitor.providers.volcengine import (
    VolcengineClient,
    parse_agent_windows,
    parse_coding_windows,
    parse_reset_time,
)

NOW = datetime(2026, 11, 2, tzinfo=UTC)


class FakeResponse:
    def __init__(self, body, status=200, json_error=None):
        self.body = body
        self.status_code = status
        self.json_error = json_error

    def json(self):
        if self.json_error is not None:
            raise self.json_error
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
    client = VolcengineClient(
        Settings(),
        Credentials("AKLTtest", "secret"),
        session=session,
        clock=lambda: NOW,
    )
    return client, session


def agent_body(quota=50.0, used=12.5):
    return {
        "Result": {
            "PlanType": "Large",
            "AFPFiveHour": {
                "Quota": quota,
                "Used": used,
                "ResetTime": 1778806800000,
            },
            "AFPDaily": {"Quota": 100.0, "Used": 22.5},
            "AFPWeekly": {"Quota": 0.0, "Used": 0.0},
            "AFPMonthly": {"Quota": 0.0, "Used": 0.0},
        }
    }


def coding_body():
    return {
        "Result": {
            "Status": "Running",
            "QuotaUsage": [
                {"Level": "session", "Percent": 0.0, "ResetTimestamp": -1},
                {"Level": "weekly", "Percent": 1.672568, "ResetTimestamp": 1782057600},
                {"Level": "monthly", "Percent": 0.836284, "ResetTimestamp": 1784303999},
            ],
        }
    }


def test_agent_three_windows_and_daily_filter():
    result = {
        "AFPFiveHour": {"Quota": 50, "Used": 12.5, "ResetTime": 1778806800000},
        "AFPDaily": {"Quota": 100, "Used": 22.5},
        "AFPWeekly": {"Quota": 500, "Used": 150, "ResetTime": 1779062400000},
        "AFPMonthly": {"Quota": 2000, "Used": 850.5, "ResetTime": 1780531200000},
    }
    windows = parse_agent_windows(result)
    assert [window.kind for window in windows] == ["five_hour", "weekly", "monthly"]
    assert [window.used_percent for window in windows] == [25.0, 30.0, 42.525]
    assert windows[0].remaining_absolute == 37.5
    assert all(window.reset_at is not None for window in windows)


def test_agent_zero_quota_and_partial_windows():
    assert parse_agent_windows(agent_body(0, 0)["Result"]) == ()
    windows = parse_agent_windows(agent_body()["Result"])
    assert len(windows) == 1
    assert windows[0].used_percent == 25.0


def test_coding_real_response_levels():
    windows = parse_coding_windows(coding_body()["Result"])
    assert [window.kind for window in windows] == ["five_hour", "weekly", "monthly"]
    assert windows[0].reset_at is None
    assert windows[1].used_percent == pytest.approx(1.672568)
    assert windows[2].remaining_percent == pytest.approx(99.163716)


def test_coding_unknown_window_and_fallback_fields():
    windows = parse_coding_windows(
        {
            "Usages": [
                {"Type": "daily", "Percent": 9},
                {"Period": "week", "UsedPercent": 20},
                {"Window": "5h", "UsagePercent": 10},
            ]
        }
    )
    assert [window.kind for window in windows] == ["weekly", "five_hour"]
    assert parse_coding_windows({}) == ()


def test_reset_time_seconds_milliseconds_iso_and_invalid():
    expected = datetime(2026, 6, 22, tzinfo=UTC)
    timestamp = expected.timestamp()
    assert parse_reset_time(timestamp) == expected
    assert parse_reset_time(timestamp * 1000) == expected
    assert parse_reset_time("2026-06-22T00:00:00Z") == expected
    assert parse_reset_time(-1) is None
    with pytest.raises(ParseError):
        parse_reset_time("not-a-date")


def test_query_agent_does_not_call_coding_and_request_is_exact():
    client, session = make_client(FakeResponse(agent_body()))
    snapshot = client.query()
    assert snapshot.plan_type == "agent_plan"
    assert snapshot.plan_name == "Agent Plan Large"
    assert snapshot.queried_at == NOW
    assert len(session.calls) == 1
    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["data"] == b""
    assert call["timeout"] == (5.0, 10.0)
    assert call["verify"] is True
    assert call["allow_redirects"] is False
    assert "Action=GetAFPUsage" in call["url"]
    assert call["headers"]["Authorization"].startswith("HMAC-SHA256 ")


def test_query_falls_back_only_after_valid_empty_agent_result():
    client, session = make_client(
        FakeResponse(agent_body(0, 0)),
        FakeResponse(coding_body()),
    )
    snapshot = client.query()
    assert snapshot.plan_type == "coding_plan"
    assert len(session.calls) == 2
    assert "Action=GetCodingPlanUsage" in session.calls[1]["url"]


def test_authentication_error_stops_fallback_even_with_http_400():
    body = {
        "ResponseMetadata": {
            "Error": {"Code": "InvalidAuthorization", "Message": "bad signature"}
        }
    }
    client, session = make_client(FakeResponse(body, status=400))
    with pytest.raises(AuthenticationError):
        client.query()
    assert len(session.calls) == 1


def test_network_error_stops_fallback():
    client, session = make_client(requests.Timeout("secret request details"))
    with pytest.raises(NetworkError) as error:
        client.query()
    assert len(session.calls) == 1
    assert "secret request details" not in error.value.message


def test_http_200_embedded_provider_error_is_not_success():
    body = {"ResponseMetadata": {"Error": {"Code": "InvalidParameter.Action", "Message": "bad action"}}}
    client, _ = make_client(FakeResponse(body))
    with pytest.raises(ProviderError):
        client.query()


def test_malformed_agent_result_does_not_fall_back():
    client, session = make_client(FakeResponse({"Result": []}))
    with pytest.raises(ParseError):
        client.query()
    assert len(session.calls) == 1


def test_no_active_plan_is_visible():
    client, _ = make_client(
        FakeResponse(agent_body(0, 0)),
        FakeResponse({"Result": {"QuotaUsage": []}}),
    )
    with pytest.raises(NoActivePlanError):
        client.query()


def test_non_json_success_is_parse_error():
    client, _ = make_client(FakeResponse(None, json_error=ValueError("bad json")))
    with pytest.raises(ParseError):
        client.query()


def test_close_releases_the_session_and_tolerates_fakes_without_close():
    client, session = make_client()
    client.close()  # FakeSession has no close(): the guard must not raise
    closed = []
    session.close = lambda: closed.append(1)
    client.close()
    assert closed == [1]


@pytest.mark.parametrize("missing", [{}, {"Used": None}])
def test_incomplete_agent_window_keeps_only_reported_usage(missing):
    partial = {"AFPFiveHour": {"Quota": 100, **missing}}
    with pytest.raises(ParseError):
        parse_agent_windows(partial)
    partial["AFPWeekly"] = {"Quota": 100, "Used": 0}
    assert [(w.kind, w.remaining_percent) for w in parse_agent_windows(partial)] == [("weekly", 100)]


@pytest.mark.parametrize("missing", [{}, {"Percent": None}])
def test_incomplete_coding_window_keeps_only_reported_usage(missing):
    rows = [{"Level": "monthly", **missing}]
    with pytest.raises(ParseError):
        parse_coding_windows({"QuotaUsage": rows})
    rows.append({"Level": "weekly", "UsedPercent": 0})
    assert [(w.kind, w.remaining_percent) for w in parse_coding_windows({"QuotaUsage": rows})] == [("weekly", 100)]


@pytest.mark.parametrize(
    "secondary_outcome",
    [
        FakeResponse({"ResponseMetadata": {"Error": {"Code": "AccessDenied", "Message": "no coding perm"}}}, status=403),
        FakeResponse({"ResponseMetadata": {"Error": {"Code": "ServiceUnavailable", "Message": "busy"}}}, status=503),
        requests.ConnectionError("timeout"),
        FakeResponse({"ResponseMetadata": {"Error": {"Code": "InternalError", "Message": "oops"}}}, status=500),
    ],
)
def test_query_all_keeps_agent_plan_when_secondary_fails(secondary_outcome, caplog):
    client, _ = make_client(FakeResponse(agent_body(100, 25)), secondary_outcome)
    with caplog.at_level("WARNING"):
        snaps = client.query_all(plan_scope="all")
    assert [s.plan_type for s in snaps] == ["agent_plan"]
    assert any("Coding Plan" in rec.message for rec in caplog.records)


def test_query_all_allows_least_privilege_primary_403_fallback_and_symmetry():
    coding_ok = FakeResponse({"Result": {"QuotaUsage": [{"Level": "5h", "Percent": 40.0}]}})
    # Least-privilege Coding-Plan-only key: GetAFPUsage returns AccessDenied, Coding succeeds.
    client_lp, _ = make_client(
        FakeResponse({"ResponseMetadata": {"Error": {"Code": "AccessDenied", "Message": "no afp"}}}, status=403),
        coding_ok,
    )
    assert [s.plan_type for s in client_lp.query_all(plan_scope="all")] == ["coding_plan"]

    # If both fail with AccessDenied -> primary AuthenticationError propagates.
    client_denied, _ = make_client(
        FakeResponse({"ResponseMetadata": {"Error": {"Code": "AccessDenied", "Message": "no afp"}}}, status=403),
        FakeResponse({"ResponseMetadata": {"Error": {"Code": "AccessDenied", "Message": "no coding"}}}, status=403),
    )
    with pytest.raises(AuthenticationError):
        client_denied.query_all(plan_scope="all")

    # Symmetry: empty primary + 404 secondary raises the 404 ProviderError, non-no-plan error raises directly.
    client_404, _ = make_client(
        FakeResponse(agent_body(0, 0)),
        FakeResponse({"ResponseMetadata": {"Error": {"Code": "NotFound", "Message": "none"}}}, status=404),
    )
    with pytest.raises(ProviderError):
        client_404.query_all(plan_scope="all")

    client_503, _ = make_client(
        FakeResponse(agent_body(0, 0)),
        FakeResponse({"ResponseMetadata": {"Error": {"Code": "ServiceUnavailable", "Message": "down"}}}, status=503),
    )
    with pytest.raises(TransientProviderError):
        client_503.query_all(plan_scope="all")


def test_query_all_primary_403_does_not_mask_secondary_transient_or_network_error():
    primary_403 = FakeResponse(
        {"ResponseMetadata": {"Error": {"Code": "AccessDenied", "Message": "no afp"}}},
        status=403,
    )
    client_503, _ = make_client(
        primary_403,
        FakeResponse({"ResponseMetadata": {"Error": {"Code": "ServiceUnavailable", "Message": "busy"}}}, status=503),
    )
    with pytest.raises(TransientProviderError):
        client_503.query_all(plan_scope="all")

    client_net, _ = make_client(primary_403, requests.ConnectionError("timeout"))
    with pytest.raises(NetworkError):
        client_net.query_all(plan_scope="all")


def test_parse_coding_windows_strips_and_dedupes():
    from token_plan_monitor.providers.volcengine import parse_coding_windows

    windows = parse_coding_windows({
        "QuotaUsage": [
            {"Level": " 5h ", "Percent": 12.0},
            {"Level": "five_hour", "Percent": 99.0},
            {"Level": " weekly ", "Percent": 34.0},
        ]
    })
    assert [(w.kind, w.used_percent) for w in windows] == [
        ("five_hour", 12.0),
        ("weekly", 34.0),
    ]
