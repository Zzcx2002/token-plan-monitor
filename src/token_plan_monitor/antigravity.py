"""Local Antigravity Language Server quota client (loopback Connect RPC only).

Privacy & security invariants:
- Communicates ONLY with ``127.0.0.1`` / ``::1`` loopback ports owned by a
  running local Antigravity / ``agy`` process.
- NEVER reads or reuses Google OAuth tokens and NEVER contacts
  ``cloudcode-pa.googleapis.com`` or any remote Google endpoint.
- NEVER calls ``fetchAvailableModels`` (known to return dummy ``1.0`` quotas).
- NEVER logs ``csrf_token`` or raw conversation/prompt content.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import ipaddress
import json
import logging
import math
import re
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from .models import (
    AuthenticationError,
    Credentials,
    NetworkError,
    ParseError,
    QuotaWindow,
    Settings,
    TransientProviderError,
    UsageSnapshot,
    datetime_from_iso,
)

logger = logging.getLogger(__name__)

_ANTIGRAVITY_PROCESS_STEMS = frozenset((
    "language_server",
    "language_server_windows_x64",
    "language_server_macos_arm",
    "language_server_macos_x64",
    "agy",
))

_CSRF_PATTERNS = (
    re.compile(r"--csrf_token(?:=|\s+)([^\s\"']+)"),
    re.compile(r"--extension_server_csrf_token(?:=|\s+)([^\s\"']+)"),
)
_PORT_PATTERNS = (
    re.compile(r"--https_server_port(?:=|\s+)(\d+)"),
    re.compile(r"--http_server_port(?:=|\s+)(\d+)"),
    re.compile(r"--extension_server_port(?:=|\s+)(\d+)"),
)

_RPC_METHODS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary", {}),
    (
        "/exa.language_server_pb.LanguageServerService/GetUserStatus",
        {"metadata": {"ideName": "antigravity", "extensionName": "antigravity", "locale": "en"}},
    ),
    (
        "/exa.language_server_pb.LanguageServerService/GetCommandModelConfigs",
        {"metadata": {"ideName": "antigravity", "extensionName": "antigravity", "locale": "en"}},
    ),
)

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _is_loopback_host(host: str) -> bool:
    cleaned = (host or "").strip().strip("[]")
    if not cleaned:
        return False
    if cleaned.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class LocalServerEndpoint:
    """Validated loopback Connect RPC target for a local Antigravity server."""

    pid: int
    host: str
    port: int
    csrf_token: str
    scheme: str = "https"

    def __post_init__(self) -> None:
        if isinstance(self.pid, bool) or not isinstance(self.pid, int) or self.pid <= 0:
            raise ValueError("Invalid local server pid")
        if not _is_loopback_host(self.host):
            raise ValueError("Antigravity local client only permits loopback hosts")
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not 1 <= self.port <= 65535:
            raise ValueError("Invalid local server port")
        token = (self.csrf_token or "").strip()
        if not token:
            raise ValueError("Local server csrf_token must be non-empty")
        scheme = (self.scheme or "https").strip().lower()
        if scheme not in ("https", "http"):
            raise ValueError("Unsupported local server scheme")
        object.__setattr__(self, "csrf_token", token)
        object.__setattr__(self, "scheme", scheme)

    @property
    def base_url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"{self.scheme}://{host}:{self.port}"


def parse_csrf_and_ports_from_args(args: str) -> tuple[str | None, list[int]]:
    """Extract ``--csrf_token`` and positive explicit server ports from process args."""
    if not args:
        return None, []
    token: str | None = None
    for pat in _CSRF_PATTERNS:
        m = pat.search(args)
        if m:
            candidate = m.group(1).strip().strip("\"'")
            if candidate:
                token = candidate
                break
    ports: list[int] = []
    for pat in _PORT_PATTERNS:
        for m in pat.finditer(args):
            try:
                p = int(m.group(1))
            except ValueError:
                continue
            if 1 <= p <= 65535 and p not in ports:
                ports.append(p)
    return token, ports


def _is_antigravity_process(comm: str, args: str = "") -> bool:
    stem = Path((comm or "").strip().strip('"')).stem.lower()
    if stem not in _ANTIGRAVITY_PROCESS_STEMS:
        return False
    if stem == "agy":
        return True
    lowered = (args or "").lower()
    if not lowered:
        return True
    return "antigravity" in lowered or "agy" in lowered or "--csrf_token" in lowered


def _windows_listening_ports_by_pid(target_pids: set[int]) -> dict[int, list[int]]:
    """Query IPv4 listening loopback TCP ports for ``target_pids`` via iphlpapi."""
    if sys.platform != "win32" or not target_pids:
        return {}

    class MIB_TCPROW_OWNER_PID(ctypes.Structure):
        _fields_ = [
            ("dwState", wintypes.DWORD),
            ("dwLocalAddr", wintypes.DWORD),
            ("dwLocalPort", wintypes.DWORD),
            ("dwRemoteAddr", wintypes.DWORD),
            ("dwRemotePort", wintypes.DWORD),
            ("dwOwningPid", wintypes.DWORD),
        ]

    iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
    get_tcp_table = iphlpapi.GetExtendedTcpTable
    get_tcp_table.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.BOOL,
        wintypes.ULONG,
        ctypes.c_int,
        wintypes.ULONG,
    ]
    get_tcp_table.restype = wintypes.DWORD
    af_inet = 2
    tcp_table_owner_pid_listener = 3
    buf = None
    for _ in range(2):
        buf_size = wintypes.DWORD(0)
        rc = get_tcp_table(None, ctypes.byref(buf_size), False, af_inet, tcp_table_owner_pid_listener, 0)
        if rc not in (0, 122) or buf_size.value <= 0:
            return {}
        buf = (ctypes.c_byte * buf_size.value)()
        rc = get_tcp_table(buf, ctypes.byref(buf_size), False, af_inet, tcp_table_owner_pid_listener, 0)
        if rc == 0:
            break
        if rc != 122:
            return {}
    else:
        return {}
    num_entries = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD)).contents.value
    row_size = ctypes.sizeof(MIB_TCPROW_OWNER_PID)
    max_rows = max(0, (len(buf) - ctypes.sizeof(wintypes.DWORD)) // row_size)
    num_entries = min(num_entries, max_rows)
    base_addr = ctypes.addressof(buf) + ctypes.sizeof(wintypes.DWORD)
    by_pid: dict[int, list[int]] = {}
    for idx in range(num_entries):
        row = MIB_TCPROW_OWNER_PID.from_address(base_addr + idx * row_size)
        pid = int(row.dwOwningPid)
        if pid not in target_pids:
            continue
        # Only accept 127.0.0.1 (0x0100007F in little-endian) or 0.0.0.0 (0)
        local_ip = socket.inet_ntoa(int(row.dwLocalAddr).to_bytes(4, "little"))
        if local_ip not in ("127.0.0.1", "0.0.0.0"):
            continue
        port = socket.ntohs(int(row.dwLocalPort) & 0xFFFF)
        if 1 <= port <= 65535:
            ports = by_pid.setdefault(pid, [])
            if port not in ports:
                ports.append(port)
    return by_pid


def _windows_process_command_lines(pids: list[int]) -> dict[int, str]:
    """Fetch CommandLine for matched PIDs without flashing a console window."""
    if sys.platform != "win32" or not pids:
        return {}
    filt = " OR ".join(f"ProcessId={int(p)}" for p in pids)
    script = (
        f"Get-CimInstance Win32_Process -Filter \"{filt}\" "
        "| ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if proc.returncode != 0:
        return {}
    result: dict[int, str] = {}
    for line in proc.stdout.splitlines():
        if "\t" not in line:
            continue
        pid_str, cmdline = line.split("\t", 1)
        try:
            pid = int(pid_str.strip())
        except ValueError:
            continue
        if cmdline.strip():
            result[pid] = cmdline.strip()
    return result


def _discover_windows_servers() -> list[LocalServerEndpoint]:
    from .agent_detector import sample_processes_windows

    samples = sample_processes_windows() or []
    candidates = [(s.pid, s.comm) for s in samples if _is_antigravity_process(s.comm)]
    if not candidates:
        return []
    candidate_pids = [pid for pid, _ in candidates]
    cmdlines = _windows_process_command_lines(candidate_pids)
    tcp_ports = _windows_listening_ports_by_pid(set(candidate_pids))
    prioritized: list[tuple[int, list[LocalServerEndpoint]]] = []
    for pid, comm in candidates:
        args = cmdlines.get(pid, "")
        if not _is_antigravity_process(comm, args):
            continue
        token, arg_ports = parse_csrf_and_ports_from_args(args)
        if not token:
            continue
        ports = list(arg_ports)
        for p in tcp_ports.get(pid, []):
            if p not in ports:
                ports.append(p)
        lowered_args = args.lower()
        priority = 0 if ("antigravity" in lowered_args or "agy" in lowered_args) else 1
        ep_list = [
            LocalServerEndpoint(pid=pid, host="127.0.0.1", port=port, csrf_token=token, scheme=scheme)
            for port in ports
            for scheme in ("https", "http")
        ]
        if ep_list:
            prioritized.append((priority, ep_list))
    prioritized.sort(key=lambda item: item[0])
    endpoints: list[LocalServerEndpoint] = []
    for _, ep_list in prioritized:
        endpoints.extend(ep_list)
    return endpoints


def _discover_macos_servers() -> list[LocalServerEndpoint]:
    try:
        proc = subprocess.run(
            ["ps", "-ww", "-eo", "pid=,args="],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    candidates: list[tuple[int, str, list[int]]] = []
    for line in proc.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) < 2:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        args = parts[1]
        comm = args.split(None, 1)[0]
        if not _is_antigravity_process(comm, args):
            continue
        token, arg_ports = parse_csrf_and_ports_from_args(args)
        if token:
            candidates.append((pid, token, arg_ports))
    endpoints: list[LocalServerEndpoint] = []
    for pid, token, arg_ports in candidates:
        ports = list(arg_ports)
        try:
            lsof_proc = subprocess.run(
                ["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if lsof_proc.returncode == 0:
                for m in re.finditer(r"(?:127\.0\.0\.1|\[::1\]|\*):(\d+)\s+\(LISTEN\)", lsof_proc.stdout):
                    p = int(m.group(1))
                    if 1 <= p <= 65535 and p not in ports:
                        ports.append(p)
        except (OSError, subprocess.SubprocessError):
            pass
        for port in ports:
            for scheme in ("https", "http"):
                endpoints.append(LocalServerEndpoint(pid=pid, host="127.0.0.1", port=port, csrf_token=token, scheme=scheme))
    return endpoints


def discover_local_servers() -> list[LocalServerEndpoint]:
    """Discover running local Antigravity Language Server loopback endpoints."""
    if sys.platform == "win32":
        return _discover_windows_servers()
    if sys.platform == "darwin":
        return _discover_macos_servers()
    return []


def _loopback_ssl_context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def call_connect_rpc(
    endpoint: LocalServerEndpoint,
    method_path: str,
    payload: dict[str, Any],
    *,
    timeout: float = 3.0,
) -> tuple[int, dict[str, Any]]:
    """Invoke a local Connect HTTP+JSON RPC method on a validated loopback endpoint."""
    if not _is_loopback_host(endpoint.host):
        raise NetworkError("拒绝访问非本机回环地址")
    url = f"{endpoint.base_url}{method_path}"
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "X-Codeium-Csrf-Token": endpoint.csrf_token,
        },
    )
    context = _loopback_ssl_context() if endpoint.scheme == "https" else None
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        raw = exc.read() if exc.fp is not None else b""
    except (urllib.error.URLError, TimeoutError, OSError, ssl.SSLError) as exc:
        raise TransientProviderError("本机 Antigravity 端口连接失败") from exc

    try:
        decoded = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
    except json.JSONDecodeError:
        decoded = {}
    return status, decoded if isinstance(decoded, dict) else {}


def _parse_fraction(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    if not math.isfinite(f):
        return None
    return max(0.0, min(1.0, f))


def _parse_reset(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime_from_iso(raw.strip())
    except ValueError:
        return None
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _classify_model_group(name: str) -> str:
    lower = name.lower()
    if any(k in lower for k in ("claude", "sonnet", "opus", "haiku", "gpt", "o3", "o4")):
        return "claude_gpt"
    if "flash" in lower or "lite" in lower:
        return "gemini_flash"
    return "gemini_pro"


def _extract_model_buckets(configs: list[Any]) -> dict[str, tuple[float, datetime | None]]:
    """Aggregate clientModelConfigs into tightest used_percent per model family."""
    buckets: dict[str, tuple[float, datetime | None]] = {}
    for item in configs:
        if not isinstance(item, dict):
            continue
        quota_info = item.get("quotaInfo")
        if not isinstance(quota_info, dict):
            continue
        frac = _parse_fraction(quota_info.get("remainingFraction"))
        if frac is None:
            continue
        used_percent = round(max(0.0, min(100.0, (1.0 - frac) * 100.0)), 2)
        reset_at = _parse_reset(quota_info.get("resetTime"))
        alias = item.get("modelOrAlias")
        alias_model = alias.get("model") if isinstance(alias, dict) else None
        name = str(item.get("label") or alias_model or item.get("model") or "")
        group = _classify_model_group(name)
        prev = buckets.get(group)
        if prev is None or used_percent > prev[0]:
            buckets[group] = (used_percent, reset_at)
    return buckets


def _build_windows_from_payload(
    *,
    configs: list[Any],
    plan_status: dict[str, Any] | None,
    plan_info: dict[str, Any] | None,
    queried_at: datetime,
    explicit_five_hour: dict[str, Any] | None = None,
    explicit_weekly: dict[str, Any] | None = None,
) -> UsageSnapshot | None:
    windows: list[QuotaWindow] = []
    buckets = _extract_model_buckets(configs)

    if explicit_five_hour is not None:
        frac = _parse_fraction(explicit_five_hour.get("remainingFraction"))
        if frac is not None:
            windows.append(
                QuotaWindow(
                    kind="five_hour",
                    used_percent=round((1.0 - frac) * 100.0, 2),
                    reset_at=_parse_reset(explicit_five_hour.get("resetTime")),
                    label="5 小时",
                )
            )
    elif "gemini_pro" in buckets:
        used_p, reset_at = buckets["gemini_pro"]
        windows.append(QuotaWindow(kind="five_hour", used_percent=used_p, reset_at=reset_at, label="Gemini 主模型"))

    if explicit_weekly is not None:
        frac = _parse_fraction(explicit_weekly.get("remainingFraction"))
        if frac is not None:
            windows.append(
                QuotaWindow(
                    kind="weekly",
                    used_percent=round((1.0 - frac) * 100.0, 2),
                    reset_at=_parse_reset(explicit_weekly.get("resetTime")),
                    label="每周",
                )
            )
    elif "claude_gpt" in buckets:
        used_p, reset_at = buckets["claude_gpt"]
        windows.append(QuotaWindow(kind="weekly", used_percent=used_p, reset_at=reset_at, label="Claude · GPT"))

    # Third slot: prefer AI Credits if reported, otherwise Gemini Flash bucket
    credits_added = False
    if isinstance(plan_status, dict) and isinstance(plan_info, dict):
        avail = plan_status.get("availablePromptCredits")
        monthly = plan_info.get("monthlyPromptCredits")
        if (
            not isinstance(avail, bool)
            and not isinstance(monthly, bool)
            and isinstance(avail, (int, float))
            and isinstance(monthly, (int, float))
            and monthly > 0
            and math.isfinite(avail)
            and math.isfinite(monthly)
        ):
            used = max(0.0, float(monthly) - max(0.0, float(avail)))
            used_p = round(min(100.0, used / float(monthly) * 100.0), 2)
            windows.append(
                QuotaWindow(
                    kind="monthly",
                    used_percent=used_p,
                    quota=float(monthly),
                    used=used,
                    label="AI Credits",
                )
            )
            credits_added = True

    if not credits_added and "gemini_flash" in buckets:
        used_p, reset_at = buckets["gemini_flash"]
        windows.append(QuotaWindow(kind="monthly", used_percent=used_p, reset_at=reset_at, label="Gemini Flash"))

    if not windows:
        return None

    plan_name = "Antigravity"
    if isinstance(plan_info, dict):
        raw_name = str(plan_info.get("planName") or plan_info.get("teamsTier") or "").strip()
        if raw_name:
            plan_name = raw_name[:40]
    return UsageSnapshot(
        plan_type="antigravity_plan",
        queried_at=queried_at,
        windows=tuple(windows),
        plan_name=plan_name,
    )


def parse_antigravity_quota_summary(payload: dict[str, Any], queried_at: datetime) -> UsageSnapshot | None:
    if not isinstance(payload, dict):
        return None
    summary = payload.get("quotaSummary") if isinstance(payload.get("quotaSummary"), dict) else payload
    configs = summary.get("clientModelConfigs")
    if not isinstance(configs, list):
        configs = summary.get("modelQuotas") if isinstance(summary.get("modelQuotas"), list) else []
    five_h = summary.get("fiveHourQuota") if isinstance(summary.get("fiveHourQuota"), dict) else None
    weekly = summary.get("weeklyQuota") if isinstance(summary.get("weeklyQuota"), dict) else None
    plan_status = summary.get("planStatus") if isinstance(summary.get("planStatus"), dict) else None
    plan_info = summary.get("planInfo") if isinstance(summary.get("planInfo"), dict) else None
    return _build_windows_from_payload(
        configs=configs,
        plan_status=plan_status,
        plan_info=plan_info,
        queried_at=queried_at,
        explicit_five_hour=five_h,
        explicit_weekly=weekly,
    )


def parse_antigravity_user_status(payload: dict[str, Any], queried_at: datetime) -> UsageSnapshot | None:
    if not isinstance(payload, dict):
        return None
    user_status = payload.get("userStatus") if isinstance(payload.get("userStatus"), dict) else payload
    cascade = user_status.get("cascadeModelConfigData")
    configs = cascade.get("clientModelConfigs") if isinstance(cascade, dict) else []
    if not isinstance(configs, list):
        configs = []
    plan_status = user_status.get("planStatus") if isinstance(user_status.get("planStatus"), dict) else None
    plan_info = plan_status.get("planInfo") if isinstance(plan_status, dict) and isinstance(plan_status.get("planInfo"), dict) else None
    if plan_info is None and isinstance(user_status.get("planInfo"), dict):
        plan_info = user_status.get("planInfo")
    return _build_windows_from_payload(
        configs=configs,
        plan_status=plan_status,
        plan_info=plan_info,
        queried_at=queried_at,
    )


def parse_antigravity_model_configs(payload: dict[str, Any], queried_at: datetime) -> UsageSnapshot | None:
    if not isinstance(payload, dict):
        return None
    configs = payload.get("clientModelConfigs")
    if not isinstance(configs, list):
        return None
    return _build_windows_from_payload(
        configs=configs,
        plan_status=None,
        plan_info=None,
        queried_at=queried_at,
    )


_PARSERS = {
    "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary": parse_antigravity_quota_summary,
    "/exa.language_server_pb.LanguageServerService/GetUserStatus": parse_antigravity_user_status,
    "/exa.language_server_pb.LanguageServerService/GetCommandModelConfigs": parse_antigravity_model_configs,
}


class AntigravityClient:
    """Queries local running Antigravity Language Server for subscription quota."""

    def __init__(
        self,
        settings: Settings,
        credentials: Credentials | None = None,
        *,
        discover_fn: Callable[[], list[LocalServerEndpoint]] | None = None,
        rpc_fn: Callable[[LocalServerEndpoint, str, dict[str, Any]], tuple[int, dict[str, Any]]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self.credentials = credentials
        self._discover = discover_fn or discover_local_servers
        self._rpc = rpc_fn or call_connect_rpc
        self._clock = clock or (lambda: datetime.now(UTC))
        self._cached_endpoint: LocalServerEndpoint | None = None

    def close(self) -> None:
        self._cached_endpoint = None

    def _query_endpoint(self, endpoint: LocalServerEndpoint) -> tuple[UsageSnapshot | None, int, bool]:
        """Try 3-tier RPC methods against ``endpoint``. Returns (snapshot, last_status, saw_valid_json)."""
        last_status = 200
        saw_valid_json = False
        for method_path, body in _RPC_METHODS:
            status, payload = self._rpc(endpoint, method_path, body)
            last_status = status
            if status in (401, 403):
                return None, status, saw_valid_json
            if status in (404, 405, 501):
                continue
            if status >= 400:
                continue
            saw_valid_json = True
            parser = _PARSERS[method_path]
            snapshot = parser(payload, self._clock())
            if snapshot is not None:
                return snapshot, status, saw_valid_json
        return None, last_status, saw_valid_json

    def query(self) -> UsageSnapshot:
        auth_failed = False
        had_transient = False
        saw_valid_json = False

        for attempt in range(2):
            endpoints = (
                [self._cached_endpoint]
                if attempt == 0 and self._cached_endpoint is not None
                else self._discover()
            )
            if not endpoints:
                if attempt == 0 and self._cached_endpoint is not None:
                    self._cached_endpoint = None
                    continue
                raise NetworkError("未检测到运行中的 Antigravity 进程，请启动 Antigravity 后重试")

            for ep in endpoints:
                if ep is None:
                    continue
                try:
                    snap, status, ep_valid_json = self._query_endpoint(ep)
                except TransientProviderError:
                    had_transient = True
                    continue
                saw_valid_json = saw_valid_json or ep_valid_json
                if status in (401, 403):
                    auth_failed = True
                    continue
                if snap is not None:
                    self._cached_endpoint = ep
                    return snap
            if self._cached_endpoint is not None and attempt == 0:
                self._cached_endpoint = None
                continue
            if not auth_failed:
                break
            self._cached_endpoint = None

        if saw_valid_json:
            raise ParseError("本地 Antigravity 接口未返回可识别的配额数据")
        if auth_failed:
            raise AuthenticationError("本地 Antigravity 会话校验失败，请重试")
        if had_transient:
            raise TransientProviderError("无法连接本机 Antigravity 服务，请稍后重试")
        raise ParseError("本地 Antigravity 接口未返回可识别的配额数据")
