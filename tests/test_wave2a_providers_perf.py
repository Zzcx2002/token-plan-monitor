from __future__ import annotations

import json
import logging
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests

from token_plan_monitor.core import claude_code as cc
from token_plan_monitor.core.agent_log_common import (
    _is_unsafe_stat,
    codex_date_prefixes,
    safe_walk_jsonl,
)
from token_plan_monitor.core.models import (
    AuthenticationError,
    Credentials,
    ParseError,
    ProviderError,
    QuotaWindow,
    Settings,
    UsageSnapshot,
)
from token_plan_monitor.providers import antigravity as agy_mod
from token_plan_monitor.providers import antigravity_discovery as agy_disc
from token_plan_monitor.providers.antigravity_parser import _classify_model_group
from token_plan_monitor.providers.bailian import BailianClient
from token_plan_monitor.providers.http_common import (
    DEFAULT_TIMEOUT,
    query_two_plans,
    request_with_keepalive_retry,
)
from token_plan_monitor.providers.volcengine import VolcengineClient

NOW = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)


def _snap(plan_type: str = "token_plan") -> UsageSnapshot:
    return UsageSnapshot(
        plan_type=plan_type,
        plan_name=plan_type,
        queried_at=NOW,
        windows=(QuotaWindow("five_hour", 25.0, NOW),),
    )


def test_antigravity_client_persistent_loopback_session_and_close() -> None:
    calls: list[dict[str, object]] = []

    class FakeResp:
        status_code = 200

        def iter_content(self, chunk_size: int = 65536):
            yield json.dumps({
                "clientModelConfigs": [
                    {"label": "Gemini 3 Pro", "quotaInfo": {"remainingFraction": 0.75}}
                ]
            }).encode("utf-8")

        def close(self) -> None:
            pass

    class FakeSession:
        def __init__(self) -> None:
            self.closed = False
            self.trust_env = False
            self.proxies = {"http": None, "https": None}

        def post(self, url: str, **kwargs):
            calls.append({"url": url, **kwargs})
            return FakeResp()

        def close(self) -> None:
            self.closed = True

    default_client = agy_mod.AntigravityClient(Settings(provider="antigravity", region="local"))
    assert default_client._session is not None
    assert default_client._session.trust_env is False
    assert default_client._session.proxies.get("http") is None
    assert default_client._session.proxies.get("https") is None
    default_client.close()

    ep = agy_disc.LocalServerEndpoint(pid=1, host="127.0.0.1", port=42100, csrf_token="tok", scheme="https")
    fake_session = FakeSession()
    client = agy_mod.AntigravityClient(
        Settings(provider="antigravity", region="local"),
        discover_fn=lambda: [ep],
        session=fake_session,
    )
    snap = client.query()
    assert snap.plan_type == "antigravity_plan"
    assert snap.windows[0].used_percent == pytest.approx(25.0)
    assert len(calls) == 1
    assert calls[0]["allow_redirects"] is False
    assert calls[0]["verify"] is False
    client.close()
    assert fake_session.closed is True


def test_antigravity_query_no_rediscover_on_uncached_401() -> None:
    ep = agy_disc.LocalServerEndpoint(pid=1, host="127.0.0.1", port=42100, csrf_token="tok")
    discover_count = 0

    def fake_discover():
        nonlocal discover_count
        discover_count += 1
        return [ep]

    client = agy_mod.AntigravityClient(
        Settings(provider="antigravity", region="local"),
        discover_fn=fake_discover,
        rpc_fn=lambda _ep, _m, _b: (401, {}),
    )
    with pytest.raises(AuthenticationError):
        client.query()
    assert discover_count == 1

    # When cached endpoint exists and returns 401, rediscover runs once.
    discover_count = 0
    client._cached_endpoint = ep
    with pytest.raises(AuthenticationError):
        client.query()
    assert discover_count == 1


def test_antigravity_discovery_win32_cache_skip_powershell_and_batch_daemon_ports(tmp_path: Path) -> None:
    # Module-level Win32 struct definitions exist.
    assert hasattr(agy_disc, "_MIB_TCPROW_OWNER_PID")
    assert hasattr(agy_disc, "_MIB_TCP6ROW_OWNER_PID")

    # ERROR_INVALID_PARAMETER (87) is treated as non-retryable for powershell fallback.
    fake_kernel32 = MagicMock()
    fake_kernel32.OpenProcess.return_value = 0
    with patch.object(agy_disc, "_get_kernel32", return_value=fake_kernel32), patch(
        "ctypes.get_last_error", return_value=87, create=True
    ):
        assert agy_disc._is_access_denied_pid(99999) is True

    # _discover_windows_servers skips _windows_process_command_lines when sample_processes_windows ran.
    sample = SimpleNamespace(pid=42, comm="language_server_windows_x64.exe", args="language_server_windows_x64.exe")
    with patch(
        "token_plan_monitor.core.process_utils.sample_processes_windows",
        return_value=[sample],
    ), patch.object(agy_disc, "_discover_daemon_file_servers", return_value=[]), patch.object(
        agy_disc, "_windows_listening_ports_by_pid", return_value={}
    ), patch.object(
        agy_disc, "_windows_process_command_lines"
    ) as mock_ps:
        agy_disc._discover_windows_servers()
        mock_ps.assert_not_called()

    # _discover_daemon_file_servers batches port_lookup in a single call.
    daemon_dir = tmp_path / "daemon"
    daemon_dir.mkdir()
    (daemon_dir / "a.json").write_text(json.dumps({"pid": 10, "csrfToken": "t1"}), encoding="utf-8")
    (daemon_dir / "b.json").write_text(json.dumps({"pid": 20, "csrfToken": "t2"}), encoding="utf-8")
    lookup_calls: list[set[int]] = []

    def fake_lookup(pids: set[int]) -> dict[int, list[tuple[str, int]]]:
        lookup_calls.append(set(pids))
        return {10: [("127.0.0.1", 50001)], 20: [("127.0.0.1", 50002)]}

    eps = agy_disc._discover_daemon_file_servers(
        {10: ("agy", "--antigravity"), 20: ("agy", "--antigravity")},
        daemon_dirs=(daemon_dir,),
        port_lookup=fake_lookup,
    )
    assert len(lookup_calls) == 1
    assert lookup_calls[0] == {10, 20}
    assert len(eps) == 4


def test_antigravity_macos_batched_lsof(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    lsof_stdout = (
        "COMMAND   PID USER   FD   TYPE             DEVICE SIZE/OFF NODE NAME\n"
        "language_ 101 user   12u  IPv4 0x1234      0t0  TCP 127.0.0.1:42100 (LISTEN)\n"
        "language_ 202 user   15u  IPv6 0x5678      0t0  TCP [::1]:42101 (LISTEN)\n"
    )
    run_calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        run_calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout=lsof_stdout)

    with patch("subprocess.run", side_effect=fake_run):
        result = agy_disc._macos_listening_ports_by_pid({101, 202})

    assert len(run_calls) == 1
    assert "-p" in run_calls[0]
    assert "101,202" in run_calls[0]
    assert result == {101: [("127.0.0.1", 42100)], 202: [("::1", 42101)]}


def test_antigravity_parser_o3_o4_word_boundaries() -> None:
    assert _classify_model_group("o3") == "claude_gpt"
    assert _classify_model_group("o3-mini") == "claude_gpt"
    assert _classify_model_group("OpenAI o4-mini") == "claude_gpt"
    assert _classify_model_group("gemini-pro3") == "gemini_pro"
    assert _classify_model_group("gemini-nano4") == "gemini_pro"
    assert _classify_model_group("foo3bar-flash") == "gemini_flash"


def test_query_two_plans_symmetric_provider_and_parse_errors(caplog: pytest.LogCaptureFixture) -> None:
    log = logging.getLogger("test_wave2a")
    snap2 = _snap("coding_plan")

    for err in (ProviderError("gateway 500"), ParseError("bad json")):
        with caplog.at_level("WARNING"):
            snaps = query_two_plans(
                lambda e=err: (_ for _ in ()).throw(e),
                lambda: snap2,
                logger=log,
                provider_label="Test",
                plan1_label="Plan1",
                plan2_label="Plan2",
                no_plan_message="none",
            )
        assert snaps == [snap2]


def test_query_two_plans_absent_negative_cache_and_manual_clear() -> None:
    log = logging.getLogger("test_wave2a")
    cache: dict[str, float] = {}
    calls = {"p1": 0, "p2": 0}
    now_box = [100.0]

    def p1():
        calls["p1"] += 1
        return _snap("token_plan")

    def p2():
        calls["p2"] += 1
        return None

    for _ in range(2):
        snaps = query_two_plans(
            p1,
            p2,
            logger=log,
            provider_label="Test",
            plan1_label="Plan1",
            plan2_label="Plan2",
            no_plan_message="none",
            absent_cache=cache,
            absent_ttl=3600.0,
            now_fn=lambda: now_box[0],
        )
        assert len(snaps) == 1

    assert calls == {"p1": 2, "p2": 1}

    # Manual clear (or TTL expiry) forces re-query.
    cache.clear()
    query_two_plans(
        p1,
        p2,
        logger=log,
        provider_label="Test",
        plan1_label="Plan1",
        plan2_label="Plan2",
        no_plan_message="none",
        absent_cache=cache,
        absent_ttl=3600.0,
        now_fn=lambda: now_box[0],
    )
    assert calls == {"p1": 3, "p2": 2}


def test_keepalive_retry_uses_request_builder_and_tuple_timeout() -> None:
    seen_calls: list[dict[str, object]] = []
    nonce = 0

    class FakeSession:
        def request(self, **kwargs):
            seen_calls.append(kwargs)
            if len(seen_calls) == 1:
                raise requests.ConnectionError(ConnectionResetError("stale"))
            return SimpleNamespace(status_code=200)

    def builder():
        nonlocal nonce
        nonce += 1
        return "POST", "https://example.com/api", {"X-Nonce": str(nonce)}, b"{}"

    resp = request_with_keepalive_retry(
        FakeSession(),
        request_builder=builder,
        timeout=DEFAULT_TIMEOUT,
        error_message="net err",
    )
    assert resp.status_code == 200
    assert len(seen_calls) == 2
    assert seen_calls[0]["headers"] == {"X-Nonce": "1"}
    assert seen_calls[1]["headers"] == {"X-Nonce": "2"}
    assert seen_calls[0]["timeout"] == (5.0, 10.0)


def test_bailian_top_level_success_false_raises_provider_error_and_caches_absent() -> None:
    class FakeResp:
        def __init__(self, payload: dict[str, object], status: int = 200) -> None:
            self._payload = payload
            self.status_code = status
            self.headers: dict[str, str] = {}

        def json(self):
            return self._payload

    class FakeSession:
        def __init__(self, outcomes: list[object]) -> None:
            self.outcomes = outcomes
            self.calls = 0

        def request(self, **_kwargs):
            self.calls += 1
            return self.outcomes.pop(0)

    session = FakeSession([
        FakeResp({"cliAccessToken": "tok", "Success": True}),
        FakeResp({"success": False, "errorCode": "SystemError", "errorMsg": "boom"}),
    ])
    client = BailianClient(
        Settings(provider="bailian"),
        Credentials("LTAItest", "secret"),
        session=session,
        clock=lambda: NOW,
    )
    assert client.timeout == (5.0, 10.0)
    with pytest.raises(ProviderError, match="boom"):
        client.query_all(plan_scope="token_plan")

    # VolcengineClient exposes clear_absent_plan_cache and tuple timeout.
    vclient = VolcengineClient(Settings(), Credentials("AKLTtest", "secret"))
    assert vclient.timeout == (5.0, 10.0)
    vclient._absent_plans["Coding Plan"] = 1.0
    vclient.clear_absent_plan_cache()
    assert vclient._absent_plans == {}
    vclient.close()


def test_agent_log_common_scandir_and_codex_prefixes(tmp_path: Path) -> None:
    prefixes = codex_date_prefixes(NOW)
    assert "2026/12/10" in prefixes

    day_dir = tmp_path / "2026" / "12" / "10"
    day_dir.mkdir(parents=True)
    old_dir = tmp_path / "2025" / "01" / "01"
    old_dir.mkdir(parents=True)
    target = day_dir / "session.jsonl"
    target.write_text("{}\n", encoding="utf-8")
    (old_dir / "old.jsonl").write_text("{}\n", encoding="utf-8")

    found = list(safe_walk_jsonl(tmp_path, allowed_date_prefixes=prefixes))
    assert [p for p, _ in found] == [target]

    # Junction reparse tag check.
    fake_stat = SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=0xA0000003)
    assert _is_unsafe_stat(fake_stat) is True  # type: ignore[arg-type]


def test_claude_code_same_second_backup_and_single_strip_jsonc(tmp_path: Path) -> None:
    settings = tmp_path / "settings.json"
    settings.write_text('{\n  // comment\n  "env": {}\n}\n', encoding="utf-8")

    with patch.object(cc, "strip_jsonc", wraps=cc.strip_jsonc) as spy_strip:
        doc, had_comments, _digest, _raw = cc._read_document_bytes(settings)
    assert doc == {"env": {}}
    assert had_comments is True
    assert spy_strip.call_count == 1

    b1 = cc.backup_file(settings, 1000.1)
    b2 = cc.backup_file(settings, 1000.2)
    b3 = cc.backup_file(settings, 1000.2)
    assert b1 is not None and b2 is not None and b3 is not None
    assert len({b1.name, b2.name, b3.name}) == 3
    assert b1.name == "settings.json.bak.1000"
    assert b2.name.startswith("settings.json.bak.1000.")
    assert b3.name.startswith("settings.json.bak.1000.")

    # Unused _discard helper was removed.
    assert not hasattr(cc, "_discard")
