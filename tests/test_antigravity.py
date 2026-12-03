"""Offline unit tests for Antigravity local Language Server RPC client."""
from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from token_plan_monitor.antigravity import (
    AntigravityClient,
    LocalServerEndpoint,
    parse_antigravity_model_configs,
    parse_antigravity_quota_summary,
    parse_antigravity_user_status,
    parse_csrf_and_ports_from_args,
)
from token_plan_monitor.models import (
    PROVIDER_ANTIGRAVITY,
    AuthenticationError,
    NetworkError,
    ParseError,
    Settings,
    TransientProviderError,
)


def _settings() -> Settings:
    return Settings(provider=PROVIDER_ANTIGRAVITY, region="local", refresh_minutes=15)


def test_parse_csrf_and_ports_from_args():
    args = (
        r'"C:\Program Files\Antigravity\language_server.exe" '
        r"--csrf_token=tok_abc123 --https_server_port 0 --http_server_port=45123 "
        r"--extension_server_port 45124"
    )
    token, ports = parse_csrf_and_ports_from_args(args)
    assert token == "tok_abc123"
    assert ports == [45123, 45124]


def test_parse_csrf_fallback_extension_token():
    token, ports = parse_csrf_and_ports_from_args(
        "agy --extension_server_csrf_token ext_xyz --https_server_port 9443"
    )
    assert token == "ext_xyz"
    assert ports == [9443]


def test_local_endpoint_rejects_non_loopback():
    with pytest.raises(ValueError, match="loopback"):
        LocalServerEndpoint(pid=123, host="192.168.1.10", port=8443, csrf_token="tok")
    with pytest.raises(ValueError, match="loopback"):
        LocalServerEndpoint(pid=123, host="cloudcode-pa.googleapis.com", port=443, csrf_token="tok")
    ep = LocalServerEndpoint(pid=123, host="127.0.0.1", port=8443, csrf_token="tok")
    assert ep.base_url == "https://127.0.0.1:8443"


def test_parse_user_status_groups_and_credits():
    now = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)
    payload = {
        "userStatus": {
            "planStatus": {
                "availablePromptCredits": 1200,
                "planInfo": {"planName": "Google AI Pro", "monthlyPromptCredits": 2000},
            },
            "cascadeModelConfigData": {
                "clientModelConfigs": [
                    {
                        "label": "Gemini 4 Neon (High)",
                        "quotaInfo": {"remainingFraction": 0.72, "resetTime": "2026-12-03T12:00:00Z"},
                    },
                    {
                        "label": "Gemini 3.1 Pro",
                        "quotaInfo": {"remainingFraction": 0.85, "resetTime": "2026-12-03T12:00:00Z"},
                    },
                    {
                        "label": "Claude Sonnet 4.5",
                        "quotaInfo": {"remainingFraction": 0.40, "resetTime": "2026-12-07T00:00:00Z"},
                    },
                ]
            },
        }
    }
    snap = parse_antigravity_user_status(payload, now)
    assert snap is not None
    assert snap.plan_type == "antigravity_plan"
    assert snap.plan_name == "Google AI Pro"
    by_kind = {w.kind: w for w in snap.windows}
    assert by_kind["five_hour"].label == "Gemini 主模型"
    assert by_kind["five_hour"].used_percent == pytest.approx(28.0)
    assert by_kind["weekly"].label == "Claude · GPT"
    assert by_kind["weekly"].used_percent == pytest.approx(60.0)
    assert by_kind["monthly"].label == "AI Credits"
    assert by_kind["monthly"].quota == pytest.approx(2000.0)
    assert by_kind["monthly"].used == pytest.approx(800.0)
    assert by_kind["monthly"].used_percent == pytest.approx(40.0)


def test_parse_quota_summary_explicit_windows():
    now = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)
    payload = {
        "fiveHourQuota": {"remainingFraction": 0.5, "resetTime": "2026-12-03T10:00:00Z"},
        "weeklyQuota": {"remainingFraction": 0.9, "resetTime": "2026-12-08T00:00:00Z"},
    }
    snap = parse_antigravity_quota_summary(payload, now)
    assert snap is not None
    assert [(w.kind, w.label, w.used_percent) for w in snap.windows] == [
        ("five_hour", "5 小时", 50.0),
        ("weekly", "每周", 10.0),
    ]


def test_parse_model_configs_fallback():
    now = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)
    payload = {
        "clientModelConfigs": [
            {"label": "Gemini 3 Flash", "quotaInfo": {"remainingFraction": 0.95}},
        ]
    }
    snap = parse_antigravity_model_configs(payload, now)
    assert snap is not None
    assert len(snap.windows) == 1
    assert snap.windows[0].kind == "monthly"
    assert snap.windows[0].label == "Gemini Flash"
    assert snap.windows[0].used_percent == pytest.approx(5.0)


def test_client_three_tier_fallback_and_never_calls_fetch_available_models():
    ep = LocalServerEndpoint(pid=101, host="127.0.0.1", port=45123, csrf_token="tok_1", scheme="https")
    called_methods: list[str] = []

    def fake_rpc(_ep, method_path, _body):
        called_methods.append(method_path)
        if method_path.endswith("RetrieveUserQuotaSummary"):
            return 404, {"code": "unimplemented"}
        if method_path.endswith("GetUserStatus"):
            return 200, {
                "userStatus": {
                    "cascadeModelConfigData": {
                        "clientModelConfigs": [
                            {"label": "Gemini 4 Neon", "quotaInfo": {"remainingFraction": 0.8}}
                        ]
                    }
                }
            }
        raise AssertionError(f"Unexpected method: {method_path}")

    client = AntigravityClient(_settings(), discover_fn=lambda: [ep], rpc_fn=fake_rpc)
    snap = client.query()
    assert snap.windows[0].used_percent == pytest.approx(20.0)
    assert called_methods == [
        "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary",
        "/exa.language_server_pb.LanguageServerService/GetUserStatus",
    ]
    assert not any("fetchAvailableModels" in m for m in called_methods)


def test_client_csrf_403_triggers_rediscovery():
    ep1 = LocalServerEndpoint(pid=101, host="127.0.0.1", port=45123, csrf_token="stale", scheme="https")
    ep2 = LocalServerEndpoint(pid=202, host="127.0.0.1", port=45124, csrf_token="fresh", scheme="https")
    discover_calls = 0

    def fake_discover():
        nonlocal discover_calls
        discover_calls += 1
        return [ep1] if discover_calls == 1 else [ep2]

    def fake_rpc(ep, method_path, _body):
        if ep.csrf_token == "stale":
            return 403, {"code": "permission_denied"}
        return 200, {
            "clientModelConfigs": [{"label": "Gemini 4 Neon", "quotaInfo": {"remainingFraction": 0.6}}]
        }

    client = AntigravityClient(_settings(), discover_fn=fake_discover, rpc_fn=fake_rpc)
    snap = client.query()
    assert discover_calls == 2
    assert snap.windows[0].used_percent == pytest.approx(40.0)


def test_client_offline_and_errors():
    client_none = AntigravityClient(_settings(), discover_fn=lambda: [])
    with pytest.raises(NetworkError, match="未检测到运行中的 Antigravity"):
        client_none.query()

    ep = LocalServerEndpoint(pid=101, host="127.0.0.1", port=45123, csrf_token="tok", scheme="https")
    client_auth = AntigravityClient(
        _settings(), discover_fn=lambda: [ep], rpc_fn=lambda *_a: (403, {})
    )
    with pytest.raises(AuthenticationError):
        client_auth.query()

    def raise_transient(*_a):
        raise TransientProviderError("conn refused")

    client_trans = AntigravityClient(_settings(), discover_fn=lambda: [ep], rpc_fn=raise_transient)
    with pytest.raises(TransientProviderError):
        client_trans.query()

    client_empty = AntigravityClient(
        _settings(), discover_fn=lambda: [ep], rpc_fn=lambda *_a: (200, {"userStatus": {}})
    )
    with pytest.raises(ParseError):
        client_empty.query()


def test_call_connect_rpc_blocks_non_loopback():
    from token_plan_monitor.antigravity import call_connect_rpc

    ep = LocalServerEndpoint(pid=1, host="127.0.0.1", port=45000, csrf_token="tok")
    object.__setattr__(ep, "host", "example.com")
    with pytest.raises(NetworkError, match="回环"):
        call_connect_rpc(ep, "/exa.language_server_pb.LanguageServerService/GetUserStatus", {})


def test_multi_port_fallback_skips_empty_json_and_403_endpoints():
    ep1 = LocalServerEndpoint(pid=101, host="127.0.0.1", port=45121, csrf_token="tok", scheme="https")
    ep2 = LocalServerEndpoint(pid=101, host="127.0.0.1", port=45122, csrf_token="tok", scheme="http")
    ep3 = LocalServerEndpoint(pid=101, host="127.0.0.1", port=45123, csrf_token="tok", scheme="https")

    def fake_rpc(ep, method_path, _body):
        if ep.port == 45121:
            return 200, {}  # valid empty JSON on wrong port must not abort scan
        if ep.port == 45122:
            return 403, {}  # 403 on wrong port must not abort remaining endpoints
        if ep.port == 45123 and method_path.endswith("GetUserStatus"):
            return 200, {
                "userStatus": {
                    "cascadeModelConfigData": {
                        "clientModelConfigs": [
                            {"label": "Gemini 4 Neon", "quotaInfo": {"remainingFraction": 0.75}}
                        ]
                    }
                }
            }
        return 404, {"code": "unimplemented"}

    client = AntigravityClient(_settings(), discover_fn=lambda: [ep1, ep2, ep3], rpc_fn=fake_rpc)
    snap = client.query()
    assert snap.windows[0].used_percent == pytest.approx(25.0)


def test_parse_user_status_handles_null_model_or_alias():
    now = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)
    payload = {
        "userStatus": {
            "cascadeModelConfigData": {
                "clientModelConfigs": [
                    {
                        "modelOrAlias": None,
                        "model": "claude-sonnet-4",
                        "quotaInfo": {"remainingFraction": 0.5},
                    }
                ]
            }
        }
    }
    snap = parse_antigravity_user_status(payload, now)
    assert snap is not None
    assert snap.windows[0].kind == "weekly"
    assert snap.windows[0].label == "Claude · GPT"
    assert snap.windows[0].used_percent == pytest.approx(50.0)


def test_sample_processes_windows_is_thread_safe():
    import sys
    from concurrent.futures import ThreadPoolExecutor

    if sys.platform != "win32":
        pytest.skip("Windows Toolhelp32 process sampling")

    from token_plan_monitor.agent_detector import sample_processes_windows

    def worker() -> list:
        out = []
        for _ in range(3):
            res = sample_processes_windows()
            assert isinstance(res, list)
            out.append(len(res))
        return out

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: worker(), range(4)))
    assert len(results) == 4
