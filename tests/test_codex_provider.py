from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from token_plan_monitor.core.history import QuotaSource
from token_plan_monitor.core.models import (
    PROVIDER_CODEX,
    AuthenticationError,
    NetworkError,
    ParseError,
    ProviderError,
    Settings,
)
from token_plan_monitor.core.plan_poll_runner import run_test_plan_account
from token_plan_monitor.core.plan_profiles import PlanAccountConfig
from token_plan_monitor.core.settings_rules import validate_configuration, validate_plan_account_form
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.providers.codex import (
    CodexClient,
    query_codex_app_server,
    read_codex_session_rate_limits,
)
from token_plan_monitor.providers.codex_parser import (
    extract_latest_rate_limits_from_jsonl_lines,
    parse_codex_rate_limits,
)


def test_parse_codex_rate_limits_app_server_and_jsonl():
    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    snap = parse_codex_rate_limits(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "result": {
                "rateLimitsByLimitId": {
                    "other_model": {
                        "limitId": "other_model",
                        "primary": {"usedPercent": 99, "windowDurationMins": 300, "resetsAt": 1797246000},
                    },
                    "codex": {
                        "limitId": "codex",
                        "planType": "plus",
                        "primary": {"usedPercent": 12.5, "windowDurationMins": 300, "resetsAt": 1797246000},
                        "secondary": {"usedPercent": 45.0, "windowDurationMins": 10080, "resetsAt": 1797678000},
                    },
                }
            },
        },
        now,
    )
    assert snap.plan_type == "codex_plan"
    assert snap.plan_name == "Codex Plus"
    assert len(snap.windows) == 2
    assert snap.windows[0].kind == "five_hour"
    assert snap.windows[0].used_percent == 12.5
    assert snap.windows[0].quota is None and snap.windows[0].used is None
    assert snap.windows[0].label is None
    assert snap.windows[1].kind == "weekly"
    assert snap.windows[1].used_percent == 45.0

    snap_custom = parse_codex_rate_limits(
        {
            "rate_limits": {
                "plan_type": "pro",
                "primary": {"used_percent": 30.0, "window_minutes": 1440, "resets_at": 1797246000},
            }
        },
        now,
    )
    assert snap_custom.plan_name == "Codex Pro"
    assert snap_custom.windows[0].label == "1 天"

    with pytest.raises(ParseError):
        parse_codex_rate_limits({"rateLimits": {}}, now)


def test_extract_latest_rate_limits_from_jsonl_lines_prefers_codex_and_reverse_order():
    lines = [
        json.dumps({"type": "response_item", "payload": {"type": "message", "text": "secret prompt"}}),
        json.dumps({
            "type": "event_msg",
            "timestamp": "2026-12-14T09:00:00Z",
            "payload": {
                "type": "token_count",
                "rate_limits": {"limit_id": "codex", "plan_type": "plus", "primary": {"used_percent": 10.0}},
            },
        }),
        json.dumps({
            "type": "event_msg",
            "timestamp": "2026-12-14T09:30:00Z",
            "payload": {
                "type": "token_count",
                "rate_limits": {"limit_id": "codex", "plan_type": "plus", "primary": {"used_percent": 22.0}},
            },
        }),
    ]
    hit = extract_latest_rate_limits_from_jsonl_lines(lines)
    assert hit is not None
    rl, ts = hit
    assert rl["primary"]["used_percent"] == 22.0
    assert ts == datetime(2026, 12, 14, 9, 30, tzinfo=UTC)


def test_codex_client_tier1_live_and_tier2_fallback(tmp_path: Path, monkeypatch):
    sessions_dir = tmp_path / "sessions" / "2026" / "12" / "14"
    sessions_dir.mkdir(parents=True)
    log_file = sessions_dir / "rollout-1.jsonl"
    log_file.write_text(
        json.dumps({
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "plan_type": "team",
                    "primary": {"used_percent": 18.0, "window_minutes": 300, "resets_at": 1797246000},
                    "secondary": {"used_percent": 40.0, "window_minutes": 10080, "resets_at": 1797678000},
                },
            },
        })
        + "\n",
        encoding="utf-8",
    )

    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    settings = Settings(provider=PROVIDER_CODEX, region="local")

    # Tier 1 succeeds
    live_client = CodexClient(
        settings,
        app_server_fn=lambda: {
            "result": {
                "rateLimits": {
                    "planType": "plus",
                    "primary": {"usedPercent": 5.0, "windowDurationMins": 300, "resetsAt": 1797246000},
                }
            }
        },
        sessions_root=tmp_path / "sessions",
        clock=lambda: now,
    )
    snap_live = live_client.query()
    assert snap_live.plan_name == "Codex Plus"
    assert snap_live.windows[0].used_percent == 5.0

    # Tier 1 unavailable -> Tier 2 JSONL fallback
    fallback_client = CodexClient(
        settings,
        app_server_fn=lambda: (_ for _ in ()).throw(NetworkError("no binary")),
        sessions_root=tmp_path / "sessions",
        clock=lambda: now,
    )
    snap_fb = fallback_client.query()
    assert snap_fb.plan_name == "Codex Team"
    assert snap_fb.windows[0].used_percent == 18.0
    assert snap_fb.windows[1].used_percent == 40.0

    # Tier 1 auth error must not be masked by stale logs
    auth_client = CodexClient(
        settings,
        app_server_fn=lambda: (_ for _ in ()).throw(AuthenticationError("not logged in")),
        sessions_root=tmp_path / "sessions",
        clock=lambda: now,
    )
    with pytest.raises(AuthenticationError):
        auth_client.query()

    # Honors CODEX_HOME
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    hit = read_codex_session_rate_limits(now=now)
    assert hit is not None and hit[0]["plan_type"] == "team"


def test_query_codex_app_server_c_flag_fallback(monkeypatch):
    seen_cmds: list[list[str]] = []

    class _FakeStdout:
        def __init__(self, lines: list[bytes]):
            self._lines = list(lines)

        def readline(self, _n: int = -1) -> bytes:
            return self._lines.pop(0) if self._lines else b""

        def close(self) -> None:
            pass

    class _FakeStdin:
        def write(self, _b: bytes) -> None:
            pass

        def flush(self) -> None:
            pass

        def close(self) -> None:
            pass

    class _FakeProc:
        def __init__(self, cmd: list[str], fail_init: bool):
            seen_cmds.append(cmd)
            self.stdin = _FakeStdin()
            self.stderr = _FakeStdin()
            if fail_init:
                self.stdout = _FakeStdout([])
            else:
                self.stdout = _FakeStdout([
                    b'{"jsonrpc":"2.0","id":1,"result":{"serverInfo":{"name":"codex"}}}\n',
                    b'{"jsonrpc":"2.0","method":"account/rateLimits/updated"}\n',
                    b'{"jsonrpc":"2.0","id":2,"result":{"rateLimits":{"planType":"pro","primary":{"usedPercent":7}}}}\n',
                ])

        def poll(self):
            return 0

        def terminate(self) -> None:
            pass

        def kill(self) -> None:
            pass

        def wait(self, timeout: float | None = None) -> int:
            return 0

    def fake_spawn(cmd: list[str]):
        return _FakeProc(cmd, fail_init=("-c" in cmd))

    monkeypatch.setattr("token_plan_monitor.providers.codex._spawn_app_server", fake_spawn)
    resp = query_codex_app_server(timeout=2.0, codex_bin="codex")
    assert len(seen_cmds) == 2
    assert "-c" in seen_cmds[0]
    assert "-c" not in seen_cmds[1]
    assert resp["result"]["rateLimits"]["planType"] == "pro"


def test_codex_keyless_core_storage_and_poll_runner(tmp_path: Path):
    settings = Settings.from_dict({"provider": PROVIDER_CODEX})
    assert settings.provider == PROVIDER_CODEX
    assert settings.region == "local"

    cfg_settings, creds = validate_configuration(PROVIDER_CODEX, "", "", "", "15", None)
    assert cfg_settings.region == "local"
    assert creds is None

    acct, acct_creds = validate_plan_account_form(PROVIDER_CODEX, "", "", "", "我的 Codex", "codex_plan")
    assert acct.region == "local"
    assert acct.plan_scope == "codex_plan"
    assert acct_creds is None

    src = QuotaSource.for_credentials(cfg_settings, None)
    assert src.provider == PROVIDER_CODEX
    assert len(src.account) == 12

    storage = Storage(data_dir=tmp_path)
    assert storage.load_credentials(PROVIDER_CODEX, account_id=acct.account_id) is None

    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    snaps = run_test_plan_account(
        storage,
        lambda s, c: CodexClient(
            s,
            c,
            app_server_fn=lambda: {"rateLimits": {"planType": "plus", "primary": {"usedPercent": 15}}},
            clock=lambda: now,
        ),
        cfg_settings,
        PlanAccountConfig(account_id=acct.account_id, provider=PROVIDER_CODEX, region="local"),
        None,
    )
    assert len(snaps) == 1 and snaps[0].plan_type == "codex_plan"


def test_codex_tier2_falls_back_past_empty_today_and_malformed_lines(tmp_path: Path):
    from token_plan_monitor.core.models import ConfigurationError

    # Today's directory has a session with NO rate_limits; older day has a malformed line then a valid line.
    today_dir = tmp_path / "sessions" / "2026" / "12" / "14"
    today_dir.mkdir(parents=True)
    (today_dir / "rollout-empty.jsonl").write_text(
        json.dumps({"type": "response_item", "payload": {"type": "message", "text": "hello"}}) + "\n",
        encoding="utf-8",
    )

    old_dir = tmp_path / "sessions" / "2026" / "12" / "10"
    old_dir.mkdir(parents=True)
    old_file = old_dir / "rollout-old.jsonl"
    old_file.write_text(
        json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {"plan_type": "pro", "primary": {"used_percent": 33.0}}}})
        + "\n"
        + json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {"primary": {}}}})
        + "\n",
        encoding="utf-8",
    )

    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    client = CodexClient(
        Settings(provider=PROVIDER_CODEX, region="local"),
        app_server_fn=lambda: (_ for _ in ()).throw(ProviderError("method not found")),
        sessions_root=tmp_path / "sessions",
        clock=lambda: now,
    )
    snap = client.query()
    assert snap.plan_name == "Codex Pro"
    assert snap.windows[0].used_percent == 33.0

    with pytest.raises(ConfigurationError):
        client.query_all(plan_scope="coding_plan")

    # JSON-RPC -32601 triggers ProviderError (allowing Tier 2 fallback) instead of NoActivePlanError
    def rpc_32601():
        raise ProviderError("unsupported method")

    assert CodexClient(
        Settings(provider=PROVIDER_CODEX, region="local"),
        app_server_fn=rpc_32601,
        sessions_root=tmp_path / "sessions",
        clock=lambda: now,
    ).query().windows[0].used_percent == 33.0


def test_codex_parser_ultra_and_top_level_plan_type():
    from token_plan_monitor.providers.codex_parser import parse_codex_rate_limits

    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    snap_ultra = parse_codex_rate_limits(
        {"rateLimits": {"plan_type": "ultra", "primary": {"used_percent": 15, "window_minutes": 300}}},
        now,
    )
    assert snap_ultra.plan_name == "Codex Ultra"

    snap_top = parse_codex_rate_limits(
        {"planType": "pro", "rateLimits": {"primary": {"usedPercent": 25, "windowDurationMins": 300}}},
        now,
    )
    assert snap_top.plan_name == "Codex Pro"


def test_rpc_once_terminates_hung_child_without_deadlock(monkeypatch):
    import time as _time

    events: list[str] = []

    class _HungStdout:
        def readline(self, _n: int = -1) -> bytes:
            _time.sleep(0.05)
            return b""

        def close(self) -> None:
            events.append("stdout_closed")

    class _Stdin:
        def write(self, _b: bytes) -> None:
            pass

        def flush(self) -> None:
            pass

        def close(self) -> None:
            events.append("stdin_closed")

    class _HungProc:
        pid = 99999
        stdin = _Stdin()
        stdout = _HungStdout()
        stderr = None

        def __init__(self):
            self._killed = False

        def poll(self):
            return 0 if self._killed else None

        def terminate(self) -> None:
            self._killed = True
            events.append("terminated")

        def kill(self) -> None:
            self._killed = True

        def wait(self, timeout: float | None = None) -> int:
            return 0

    monkeypatch.setattr("token_plan_monitor.providers.codex._spawn_app_server", lambda _cmd: _HungProc())
    monkeypatch.setattr("token_plan_monitor.providers.codex._terminate_process_tree", lambda p: p.terminate())

    with pytest.raises(ProviderError):
        query_codex_app_server(timeout=0.6, codex_bin="codex")
    assert events.index("stdin_closed") < events.index("terminated") < events.index("stdout_closed")


def test_codex_client_uses_injected_caches_without_module_singleton(tmp_path):
    from token_plan_monitor.core.agent_log_common import MtimeDirCache
    from token_plan_monitor.core.orca_discovery import OrcaDiscoveryCache
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.providers import codex as codex_mod
    from token_plan_monitor.runtime import AppRuntime

    assert not hasattr(codex_mod, "_SHARED_ORCA_DISCOVERY")

    disc = OrcaDiscoveryCache()
    dcache = MtimeDirCache()
    client = CodexClient(
        Settings(provider=PROVIDER_CODEX, region="local"),
        orca_discovery=disc,
        dir_cache=dcache,
    )
    assert client._orca_discovery is disc
    assert client._dir_cache is dcache

    rt = AppRuntime(Storage(data_dir=tmp_path / "rt"))
    created = rt.monitor.client_factory(Settings(provider=PROVIDER_CODEX, region="local"), None)
    assert isinstance(created, CodexClient)
    assert created._orca_discovery is rt.monitor._orca_discovery
    assert created._dir_cache is rt.monitor._dir_cache
    assert created._orca_discovery is not None
    assert created._dir_cache is not None
