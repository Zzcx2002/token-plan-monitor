"""Codex plan quota client: Tier 1 live app-server RPC with Tier 2 session-log fallback."""
from __future__ import annotations

import json
import logging
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import (
    MtimeDirCache,
    codex_date_prefixes,
    default_agent_log_roots,
    is_unsafe_path,
)
from ..core.models import (
    AuthenticationError,
    ConfigurationError,
    Credentials,
    NetworkError,
    NoActivePlanError,
    ParseError,
    ProviderError,
    QueryError,
    Settings,
    UsageSnapshot,
    safe_error,
)
from ..core.orca_discovery import OrcaDiscoveryCache
from .codex_parser import extract_latest_rate_limits_from_jsonl_lines, parse_codex_rate_limits

DEFAULT_APP_SERVER_TIMEOUT = 6.0
MAX_RPC_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_TAIL_BYTES = 512 * 1024
MAX_LOG_FILES_TO_SCAN = 20

_AUTH_MARKERS = ("login", "unauth", "unauthorized", "401", "not authenticated", "not logged in")
_NO_PLAN_MARKERS = ("no_plan", "no plan", "api_key", "api key", "no rate limit")


def _resolve_codex_command(codex_bin: str | None, args: list[str]) -> list[str]:
    binary = codex_bin
    if not binary:
        if sys.platform == "win32":
            binary = shutil.which("codex.exe") or shutil.which("codex.cmd") or shutil.which("codex")
        else:
            binary = shutil.which("codex")
    if not binary:
        raise NetworkError("未找到本机 codex 命令")
    if sys.platform == "win32":
        suffix = Path(binary).suffix.lower()
        if suffix == ".ps1":
            raise NetworkError("不支持直接执行 .ps1 脚本形式的 codex，请将 codex.exe 或 codex.cmd 加入 PATH")
        if suffix in (".cmd", ".bat"):
            return ["cmd.exe", "/d", "/c", binary, *args]
    return [binary, *args]


def _spawn_app_server(cmd: list[str]) -> subprocess.Popen[bytes]:
    kwargs: dict[str, Any] = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "shell": False,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                timeout=3.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except OSError:
            pass
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            if sys.platform != "win32":
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except OSError:
                    pass
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                pass


def _rpc_once(cmd: list[str], timeout: float) -> dict[str, Any]:
    try:
        proc = _spawn_app_server(cmd)
    except OSError as exc:
        raise NetworkError("无法启动本机 codex app-server") from exc

    line_queue: queue.Queue[bytes | None] = queue.Queue()

    def _reader() -> None:
        stdout = proc.stdout
        if stdout is None:
            line_queue.put(None)
            return
        try:
            while True:
                line = stdout.readline(MAX_RPC_RESPONSE_BYTES + 1)
                if not line:
                    break
                line_queue.put(line)
        except (OSError, ValueError):
            pass
        finally:
            line_queue.put(None)

    reader = threading.Thread(target=_reader, name="codex-app-server-reader", daemon=True)
    reader.start()
    deadline = time.monotonic() + max(0.5, timeout)

    def _send(payload: dict[str, Any]) -> None:
        assert proc.stdin is not None
        raw = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        proc.stdin.write(raw)
        proc.stdin.flush()

    def _wait_id(target_id: int) -> dict[str, Any]:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NetworkError("codex app-server 查询超时")
            try:
                raw_line = line_queue.get(timeout=remaining)
            except queue.Empty as exc:
                raise NetworkError("codex app-server 查询超时") from exc
            if raw_line is None:
                raise ProviderError("codex app-server 提前退出")
            if len(raw_line) > MAX_RPC_RESPONSE_BYTES:
                raise ParseError("codex app-server 响应超出大小限制")
            text = raw_line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("id") == target_id:
                return msg

    try:
        _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "token-plan-monitor", "version": "1.0.0"}},
            }
        )
        init_resp = _wait_id(1)
        if isinstance(init_resp.get("error"), dict):
            err = init_resp["error"]
            raise ProviderError(
                f"codex app-server 初始化失败：{safe_error(str(err.get('code', '')), str(err.get('message', '')))}"
            )
        _send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read", "params": {}})
        resp = _wait_id(2)
    except OSError as exc:
        if proc.poll() is not None:
            raise ProviderError("codex app-server 提前退出") from exc
        raise NetworkError("codex app-server 通信中断") from exc
    finally:
        # Close stdin first, terminate process tree, then close stdout to avoid BufferedReader deadlock.
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass
        _terminate_process_tree(proc)
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except (OSError, ValueError):
                pass
        reader.join(timeout=1.0)

    if isinstance(resp.get("error"), dict):
        err = resp["error"]
        code = str(err.get("code") or "").strip()
        message = str(err.get("message") or "").strip()
        lowered = f"{code} {message}".lower()
        if code in ("-32601", "method_not_found") or "method not found" in lowered or "unsupported method" in lowered:
            raise ProviderError(f"codex app-server 不支持限流查询方法：{safe_error(code, message)}")
        if any(mark in lowered for mark in _AUTH_MARKERS):
            raise AuthenticationError("Codex 未登录 ChatGPT 订阅账号，请先在终端执行 codex login")
        if any(mark in lowered for mark in _NO_PLAN_MARKERS):
            raise NoActivePlanError("当前 Codex 账号暂无 ChatGPT 订阅套餐配额")
        raise ProviderError(f"codex app-server 返回错误：{safe_error(code, message)}")
    return resp


def query_codex_app_server(
    timeout: float = DEFAULT_APP_SERVER_TIMEOUT,
    codex_bin: str | None = None,
) -> dict[str, Any]:
    """Query live Codex subscription rate limits via ``codex app-server``."""
    cmd_with_override = _resolve_codex_command(codex_bin, ["-c", "model_provider=openai", "app-server"])
    try:
        return _rpc_once(cmd_with_override, timeout)
    except ProviderError:
        cmd_plain = _resolve_codex_command(codex_bin, ["app-server"])
        return _rpc_once(cmd_plain, timeout)


def _scan_candidates_for_rate_limits(
    candidates: list[tuple[Path, os.stat_result]],
    *,
    seen_paths: set[Path],
    max_files: int,
) -> tuple[dict[str, Any], datetime | None] | None:
    for path, _st in candidates:
        if len(seen_paths) >= max_files:
            return None
        if path in seen_paths:
            continue
        seen_paths.add(path)
        if is_unsafe_path(path):
            continue
        try:
            with path.open("rb") as fh:
                actual_size = fh.seek(0, os.SEEK_END)
                start = max(0, actual_size - MAX_TAIL_BYTES)
                fh.seek(start, os.SEEK_SET)
                raw = fh.read(MAX_TAIL_BYTES)
        except OSError:
            continue
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        if start > 0 and lines:
            lines = lines[1:]
        hit = extract_latest_rate_limits_from_jsonl_lines(lines)
        if hit is not None:
            return hit
    return None


def read_codex_session_rate_limits(
    sessions_root: Path | None = None,
    now: datetime | None = None,
    dir_cache: MtimeDirCache | None = None,
    orca_discovery: OrcaDiscoveryCache | None = None,
) -> tuple[dict[str, Any], datetime | None] | None:
    """Read-only tail scan of ``~/.codex/sessions`` and Orca Codex roots for ``rate_limits``."""
    roots: list[Path] = []
    if sessions_root is not None:
        roots.append(sessions_root)
    else:
        default_codex = default_agent_log_roots()[1]
        roots.append(default_codex)
        seen_keys = {str(default_codex).replace("\\", "/").lower()}
        discovery = orca_discovery if orca_discovery is not None else OrcaDiscoveryCache()
        try:
            extra_roots, _ = discovery.refresh_index()
            for r in extra_roots.codex_session_roots:
                key = str(r).replace("\\", "/").lower()
                if key not in seen_keys:
                    seen_keys.add(key)
                    roots.append(r)
        except Exception:
            logging.getLogger(__name__).debug("Orca Codex session root discovery failed", exc_info=True)

    valid_roots = [r for r in roots if not is_unsafe_path(r) and r.is_dir()]
    if not valid_roots:
        return None
    cache = dir_cache if dir_cache is not None else MtimeDirCache()
    now_utc = now or datetime.now(UTC)

    seen_paths: set[Path] = set()
    recent: list[tuple[Path, os.stat_result]] = []
    prefixes = codex_date_prefixes(now_utc)
    for root in valid_roots:
        recent.extend(cache.walk_jsonl(root, allowed_date_prefixes=prefixes))
    recent.sort(key=lambda item: item[1].st_mtime_ns, reverse=True)
    hit = _scan_candidates_for_rate_limits(recent, seen_paths=seen_paths, max_files=MAX_LOG_FILES_TO_SCAN)
    if hit is not None or len(seen_paths) >= MAX_LOG_FILES_TO_SCAN:
        return hit

    older: list[tuple[Path, os.stat_result]] = []
    for root in valid_roots:
        older.extend(cache.walk_jsonl(root, allowed_date_prefixes=None))
    older.sort(key=lambda item: item[1].st_mtime_ns, reverse=True)
    return _scan_candidates_for_rate_limits(older, seen_paths=seen_paths, max_files=MAX_LOG_FILES_TO_SCAN)


class CodexClient:
    """Keyless local client for Codex subscription quota monitoring."""

    def __init__(
        self,
        settings: Settings,
        credentials: Credentials | None = None,
        *,
        app_server_fn: Callable[[], dict[str, Any]] | None = None,
        sessions_root: Path | None = None,
        clock: Callable[[], datetime] | None = None,
        timeout: float = DEFAULT_APP_SERVER_TIMEOUT,
        orca_discovery: OrcaDiscoveryCache | None = None,
        dir_cache: MtimeDirCache | None = None,
    ) -> None:
        self.settings = settings
        self.credentials = credentials
        self._app_server_fn = app_server_fn
        self._sessions_root = sessions_root
        self.clock = clock or (lambda: datetime.now(UTC))
        self.timeout = timeout
        self._orca_discovery = orca_discovery
        self._dir_cache = dir_cache if dir_cache is not None else MtimeDirCache()
        self._last_live_queried_at: datetime | None = None

    def close(self) -> None:
        return None

    def query_all(self, *, plan_scope: str = "all") -> list[UsageSnapshot]:
        if plan_scope not in ("all", "codex_plan"):
            raise ConfigurationError(f"Codex 不支持套餐范围：{plan_scope}")
        return [self.query()]

    def query(self) -> UsageSnapshot:
        now = self.clock()
        tier1_err: QueryError | None = None
        try:
            raw = (
                self._app_server_fn()
                if self._app_server_fn is not None
                else query_codex_app_server(timeout=self.timeout)
            )
            snap = parse_codex_rate_limits(raw, now)
            self._last_live_queried_at = snap.queried_at
            return snap
        except QueryError as exc:
            tier1_err = exc

        if isinstance(tier1_err, (AuthenticationError, NoActivePlanError)):
            raise tier1_err

        hit = read_codex_session_rate_limits(
            sessions_root=self._sessions_root,
            now=now,
            dir_cache=self._dir_cache,
            orca_discovery=self._orca_discovery,
        )
        if hit is not None:
            rl, _ts = hit
            observed_at = _ts or now
            snap = parse_codex_rate_limits(rl, observed_at)
            regressed = (
                self._last_live_queried_at is not None
                and snap.queried_at < self._last_live_queried_at
            )
            expired = bool(
                snap.windows
                and all(w.reset_at is not None and w.reset_at <= now for w in snap.windows)
            )
            if not regressed and not expired:
                return snap

        raise tier1_err
