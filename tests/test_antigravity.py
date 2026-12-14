"""Offline unit tests for Antigravity local Language Server RPC client."""
from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from token_plan_monitor.core.models import (
    PROVIDER_ANTIGRAVITY,
    AuthenticationError,
    NetworkError,
    ParseError,
    Settings,
    TransientProviderError,
)
from token_plan_monitor.providers.antigravity import (
    AntigravityClient,
    LocalServerEndpoint,
    parse_antigravity_model_configs,
    parse_antigravity_quota_summary,
    parse_antigravity_user_status,
    parse_csrf_and_ports_from_args,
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
        return [ep2]

    def fake_rpc(ep, method_path, _body):
        if ep.csrf_token == "stale":
            return 403, {"code": "permission_denied"}
        return 200, {
            "clientModelConfigs": [{"label": "Gemini 4 Neon", "quotaInfo": {"remainingFraction": 0.6}}]
        }

    client = AntigravityClient(_settings(), discover_fn=fake_discover, rpc_fn=fake_rpc)
    client._cached_endpoint = ep1
    snap = client.query()
    assert discover_calls == 1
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
    from token_plan_monitor.providers.antigravity import call_connect_rpc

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

    from token_plan_monitor.agent.detector import sample_processes_windows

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


def test_discover_daemon_file_servers_filters_stale_and_orders_newest(tmp_path):
    import json
    import os

    from token_plan_monitor.providers.antigravity import _discover_daemon_file_servers

    daemon_dir = tmp_path / "daemon"
    daemon_dir.mkdir()

    # Stale PID (not in live_processes)
    stale = daemon_dir / "hub_11111.json"
    stale.write_text(json.dumps({"pid": 99999, "httpsPort": 11110, "httpPort": 11111, "csrfToken": "dead"}), encoding="utf-8")

    # Non-Antigravity process reusing a PID
    other = daemon_dir / "hub_22222.json"
    other.write_text(json.dumps({"pid": 200, "httpsPort": 22221, "httpPort": 22222, "csrfToken": "other"}), encoding="utf-8")

    # Non-string csrfToken must be ignored
    bad_tok = daemon_dir / "hub_22223.json"
    bad_tok.write_text(json.dumps({"pid": 400, "httpsPort": 22223, "csrfToken": 12345}), encoding="utf-8")

    # Older live Antigravity PID
    older = daemon_dir / "hub_33333.json"
    older.write_text(json.dumps({"pid": 300, "httpsPort": 33332, "httpPort": 33333, "csrfToken": "tok_old"}), encoding="utf-8")
    os.utime(older, (1000.0, 1000.0))

    # Newer live Antigravity PID (with null httpsPort falling back to snake_case https_port)
    newer = daemon_dir / "hub_44444.json"
    newer.write_text(
        json.dumps({"pid": 400, "httpsPort": None, "https_port": 44443, "httpPort": 44444, "csrfToken": "tok_new"}),
        encoding="utf-8",
    )
    os.utime(newer, (2000.0, 2000.0))

    live = {
        200: ("python.exe", "python.exe -m http.server"),
        300: ("language_server.exe", "language_server.exe"),
        400: ("language_server.exe", "C:\\Antigravity\\language_server.exe --standalone --app_data_dir=antigravity"),
    }
    eps = _discover_daemon_file_servers(live, daemon_dirs=[daemon_dir])
    assert [(e.pid, e.port, e.scheme, e.csrf_token) for e in eps] == [
        (400, 44443, "https", "tok_new"),
        (400, 44444, "http", "tok_new"),
        (300, 33332, "https", "tok_old"),
        (300, 33333, "http", "tok_old"),
    ]


def test_parse_quota_summary_antigravity_2_response_groups():
    now = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)
    payload = {
        "response": {
            "groups": [
                {
                    "displayName": "Gemini Models",
                    "description": "Models within this group: Gemini 4 Neon, Gemini 4 Carbon",
                    "buckets": [
                        {
                            "bucketId": "gemini-weekly",
                            "window": "weekly",
                            "remainingFraction": 0.65,
                            "resetTime": "2026-12-08T06:17:11Z",
                        },
                        {
                            "bucketId": "gemini-5h",
                            "window": "5h",
                            "remainingFraction": 0.96,
                            "resetTime": "2026-12-03T13:17:11Z",
                        },
                    ],
                },
                {
                    "displayName": "Claude and GPT models",
                    "description": "Models within this group: Claude Opus 5.5, Claude Sonnet 5.5",
                    "buckets": [
                        {
                            "bucketId": "3p-weekly",
                            "window": "weekly",
                            "remainingFraction": 0.90,
                        },
                        {
                            "bucketId": "3p-5h",
                            "window": "5h",
                            "remainingFraction": 1.0,
                        },
                    ],
                },
            ]
        }
    }
    snap = parse_antigravity_quota_summary(payload, now)
    assert snap is not None
    assert [(w.kind, w.label, w.used_percent) for w in snap.windows] == [
        ("five_hour", "Gemini 5 小时", 4.0),
        ("weekly", "Gemini 每周", 35.0),
        ("monthly", "Claude · GPT", 10.0),
    ]

    single_group_snap = parse_antigravity_quota_summary(
        {"response": {"groups": [payload["response"]["groups"][0]]}}, now
    )
    assert single_group_snap is not None
    assert [(w.kind, w.label, w.used_percent) for w in single_group_snap.windows] == [
        ("five_hour", "5 小时", 4.0),
        ("weekly", "每周", 35.0),
    ]

    tp_only_snap = parse_antigravity_quota_summary(
        {"response": {"groups": [payload["response"]["groups"][1]]}}, now
    )
    assert tp_only_snap is not None
    assert [(w.kind, w.label, w.used_percent) for w in tp_only_snap.windows] == [
        ("five_hour", "Claude · GPT 5 小时", 0.0),
        ("weekly", "Claude · GPT 每周", 10.0),
    ]


def test_parse_user_status_prefers_user_tier_and_skips_legacy_windsurf_credits():
    now = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)
    payload = {
        "userStatus": {
            "planStatus": {
                "availablePromptCredits": 500,
                "planInfo": {"planName": "Pro", "teamsTier": "TEAMS_TIER_PRO", "monthlyPromptCredits": 50000},
            },
            "userTier": {
                "name": "Google AI Ultra",
                "description": "Google AI Ultra",
                "availableCredits": [{"creditType": "GOOGLE_ONE_AI", "minimumCreditAmountForUsage": "50"}],
            },
            "cascadeModelConfigData": {
                "clientModelConfigs": [
                    {"label": "Gemini 4 Neon (High)", "quotaInfo": {"remainingFraction": 0.96}},
                    {"label": "Claude Sonnet 5.5", "quotaInfo": {"remainingFraction": 1.0}},
                ]
            },
        }
    }
    snap = parse_antigravity_user_status(payload, now)
    assert snap is not None
    assert snap.plan_name == "Google AI Ultra"
    assert [w.label for w in snap.windows] == ["Gemini 主模型", "Claude · GPT"]


def test_call_connect_rpc_sends_both_csrf_headers():
    from token_plan_monitor.providers.antigravity import call_connect_rpc

    captured_headers: dict[str, str] = {}

    class FakeResponse:
        status = 200

        def read(self, _limit: int = -1) -> bytes:
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_open(req, timeout=3.0, context=None):
        captured_headers.update({k.lower(): v for k, v in req.header_items()})
        return FakeResponse()

    ep = LocalServerEndpoint(pid=1, host="127.0.0.1", port=57593, csrf_token="tok_dual", scheme="http")
    with patch("token_plan_monitor.providers.antigravity._open_loopback_request", side_effect=fake_open):
        status, data = call_connect_rpc(ep, "/exa.language_server_pb.LanguageServerService/GetUserStatus", {})
    assert status == 200
    assert data == {"ok": True}
    assert captured_headers["x-codeium-csrf-token"] == "tok_dual"
    assert captured_headers["x-antigravity-csrf-token"] == "tok_dual"


def test_discover_macos_servers_handles_space_app_path(tmp_path):
    import json
    from types import SimpleNamespace

    from token_plan_monitor.providers import antigravity_discovery as agy_disc

    daemon_dir = tmp_path / "daemon"
    daemon_dir.mkdir()
    (daemon_dir / "hub_55555.json").write_text(
        json.dumps({"pid": 777, "httpsPort": 55554, "httpPort": 55555, "csrfToken": "tok_mac"}),
        encoding="utf-8",
    )
    ps_stdout = (
        "  777 /Users/demo/My Apps/Antigravity.app/Contents/Resources/bin/language_server --standalone\n"
    )
    with patch.object(agy_disc, "_default_daemon_dirs", return_value=(daemon_dir,)), patch(
        "subprocess.run",
        return_value=SimpleNamespace(returncode=0, stdout=ps_stdout),
    ):
        eps = agy_disc._discover_macos_servers()
    assert [(e.pid, e.port, e.scheme, e.csrf_token) for e in eps] == [
        (777, 55554, "https", "tok_mac"),
        (777, 55555, "http", "tok_mac"),
    ]


def test_call_connect_rpc_ignores_system_proxy(monkeypatch):
    import urllib.request

    from token_plan_monitor.providers import antigravity as agy_mod

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9999")
    built_handlers = []

    class FakeResp:
        status = 200

        def read(self, _limit: int = -1) -> bytes:
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    class FakeOpener:
        def open(self, req, timeout=3.0):
            return FakeResp()

    def fake_build_opener(*handlers):
        built_handlers.extend(handlers)
        return FakeOpener()

    monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)
    ep = LocalServerEndpoint(pid=1, host="127.0.0.1", port=57593, csrf_token="tok_proxy", scheme="http")
    status, data = agy_mod.call_connect_rpc(ep, "/exa.language_server_pb.LanguageServerService/GetUserStatus", {})
    assert status == 200
    assert data == {"ok": True}
    proxy_handlers = [h for h in built_handlers if isinstance(h, urllib.request.ProxyHandler)]
    assert len(proxy_handlers) == 1
    assert proxy_handlers[0].proxies == {}


def test_call_connect_rpc_rejects_oversized_response(monkeypatch):
    from token_plan_monitor.providers import antigravity as agy_mod

    class OversizedResp:
        status = 200

        def read(self, limit: int = -1) -> bytes:
            return b"x" * (agy_mod.MAX_RPC_RESPONSE_BYTES + 1)

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    ep = LocalServerEndpoint(pid=1, host="127.0.0.1", port=57593, csrf_token="tok_big", scheme="http")
    with patch("token_plan_monitor.providers.antigravity._open_loopback_request", return_value=OversizedResp()):
        with pytest.raises(ParseError, match="过大"):
            agy_mod.call_connect_rpc(ep, "/exa.language_server_pb.LanguageServerService/GetUserStatus", {})


def test_security_and_proto3_edge_cases(tmp_path, monkeypatch):
    import json
    import urllib.request

    from token_plan_monitor.providers import antigravity as agy_mod
    from token_plan_monitor.providers import antigravity_discovery as agy_disc

    ep = LocalServerEndpoint(pid=1, host="127.0.0.1", port=57593, csrf_token="secret_tok", scheme="https")
    assert "secret_tok" not in repr(ep)

    built_handlers = []

    class FakeResp:
        status = 200
        def read(self, _limit: int = -1) -> bytes:
            return b"<html>not json</html>"
        def __enter__(self):
            return self
        def __exit__(self, *_a):
            return False

    class FakeOpener:
        def open(self, req, timeout=3.0):
            return FakeResp()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *h: (built_handlers.extend(h), FakeOpener())[1])
    status, payload, valid_json = agy_mod._call_connect_rpc_checked(
        ep, "/exa.language_server_pb.LanguageServerService/GetUserStatus", {}
    )
    assert status == 200
    assert payload == {}
    assert valid_json is False
    assert any(isinstance(h, agy_mod._NoRedirectHandler) for h in built_handlers)

    # Proto3 omitted remainingFraction with resetTime defaults to 100% used.
    now = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)
    snap = parse_antigravity_user_status(
        {"userStatus": {"cascadeModelConfigData": {"clientModelConfigs": [
            {"label": "Gemini 3 Pro", "quotaInfo": {"resetTime": "2026-12-03T12:00:00Z"}}
        ]}}},
        now,
    )
    assert snap is not None
    assert snap.windows[0].used_percent == 100.0

    # String ports in daemon JSON
    daemon_dir = tmp_path / "daemon"
    daemon_dir.mkdir()
    (daemon_dir / "hub.json").write_text(
        json.dumps({"pid": 123, "httpsPort": "55554", "csrfToken": "tok"}),
        encoding="utf-8",
    )
    eps = agy_disc._discover_daemon_file_servers(
        {123: ("language_server_windows_arm64.exe", "--antigravity")},
        daemon_dirs=(daemon_dir,),
    )
    assert len(eps) == 1
    assert eps[0].port == 55554



def test_antigravity_rejects_3xx_and_explicit_null_fraction(monkeypatch):
    from token_plan_monitor.providers import antigravity as ag_mod
    from token_plan_monitor.providers.antigravity_parser import _extract_quota_fraction

    # Explicit null remainingFraction must return None, not default to 0.0.
    assert _extract_quota_fraction({"remainingFraction": None, "resetTime": "2026-11-16T12:00:00Z"}) is None
    # Epoch 0 resetTime with omitted remainingFraction must return None.
    assert _extract_quota_fraction({"resetTime": "1970-01-01T00:00:00Z"}) is None

    # 302 redirect must be rejected by _query_endpoint.
    ep = LocalServerEndpoint(pid=1, host="127.0.0.1", port=42100, csrf_token="tok")
    client = AntigravityClient(
        Settings(provider="antigravity", region="local"),
        discover_fn=lambda: [ep],
        rpc_fn=lambda _ep, _m, _b: (302, {}),
    )
    snap, status, saw_json = client._query_endpoint(ep)
    assert snap is None
    assert status == 302
    assert saw_json is False

    # Empty non-2xx body in _call_connect_rpc_checked returns valid_json=False.
    class FakeResp:
        status = 302
        def read(self, _n=-1):
            return b""
        def close(self):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    monkeypatch.setattr(ag_mod, "_open_loopback_request", lambda *a, **kw: FakeResp())
    st, body, valid = ag_mod._call_connect_rpc_checked(ep, "/m", {})
    assert st == 302
    assert body == {}
    assert valid is False


def test_retrieve_user_quota_summary_enriches_tier_from_get_user_status():
    ep = LocalServerEndpoint(pid=303, host="127.0.0.1", port=45125, csrf_token="tok_tier", scheme="https")
    calls: list[str] = []

    def fake_rpc(_ep, method_path, _body):
        calls.append(method_path)
        if method_path.endswith("RetrieveUserQuotaSummary"):
            return 200, {
                "groups": [
                    {
                        "displayName": "Gemini",
                        "buckets": [{"window": "5h", "remainingFraction": 0.8}],
                    }
                ]
            }
        if method_path.endswith("GetUserStatus"):
            return 200, {"userStatus": {"userTier": {"name": "Google AI Ultra"}}}
        raise AssertionError(f"Unexpected method: {method_path}")

    client = AntigravityClient(_settings(), discover_fn=lambda: [ep], rpc_fn=fake_rpc)
    snap1 = client.query()
    assert snap1.plan_name == "Google AI Ultra"
    # Second query uses cached tier name without calling GetUserStatus again.
    snap2 = client.query()
    assert snap2.plan_name == "Google AI Ultra"
    assert calls.count("/exa.language_server_pb.LanguageServerService/GetUserStatus") == 1

    # Failure in GetUserStatus never breaks quota query.
    ep_err = LocalServerEndpoint(pid=304, host="127.0.0.1", port=45126, csrf_token="tok_err", scheme="https")

    def fake_rpc_err(_ep, method_path, _body):
        if method_path.endswith("RetrieveUserQuotaSummary"):
            return 200, {
                "groups": [
                    {
                        "displayName": "Gemini",
                        "buckets": [{"window": "5h", "remainingFraction": 0.7}],
                    }
                ]
            }
        raise TransientProviderError("timeout")

    client_err = AntigravityClient(_settings(), discover_fn=lambda: [ep_err], rpc_fn=fake_rpc_err)
    assert client_err.query().plan_name == "Antigravity"
