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
from typing import Any, Callable, Iterable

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
_MAX_DAEMON_JSON_BYTES = 65536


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
    cleaned_comm = (comm or "").strip().strip('"')
    stem = Path(cleaned_comm).stem.lower()
    if stem not in _ANTIGRAVITY_PROCESS_STEMS:
        return False
    if stem == "agy":
        return True
    lowered = (args or "").strip().strip('"').lower()
    if not lowered or lowered == cleaned_comm.lower():
        return True
    return "antigravity" in lowered or "agy" in lowered or "--csrf_token" in lowered


def _default_daemon_dirs() -> tuple[Path, ...]:
    home = Path.home()
    return (
        home / ".gemini" / "antigravity" / "daemon",
        home / ".gemini" / "antigravity-ide" / "daemon",
        home / ".gemini" / "antigravity-cli" / "daemon",
    )


def _parse_valid_port(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1 <= value <= 65535 else None


def _dedupe_endpoints(endpoints: list[LocalServerEndpoint]) -> list[LocalServerEndpoint]:
    seen: set[tuple[int, str, int, str]] = set()
    unique: list[LocalServerEndpoint] = []
    for ep in endpoints:
        key = (ep.pid, ep.host, ep.port, ep.scheme)
        if key not in seen:
            seen.add(key)
            unique.append(ep)
    return unique


def _discover_daemon_file_servers(
    live_processes: dict[int, tuple[str, str]],
    *,
    daemon_dirs: Iterable[Path] | None = None,
    port_lookup: Callable[[set[int]], dict[int, list[int]]] | None = None,
) -> list[LocalServerEndpoint]:
    """Discover local Antigravity servers from ``~/.gemini/antigravity*/daemon/*.json``."""
    if not live_processes:
        return []
    candidates: list[tuple[int, Path]] = []
    for directory in (daemon_dirs if daemon_dirs is not None else _default_daemon_dirs()):
        try:
            if directory.is_symlink() or not directory.is_dir():
                continue
            for path in directory.iterdir():
                try:
                    if path.suffix.lower() != ".json" or path.is_symlink() or not path.is_file():
                        continue
                    st = path.stat()
                    if 0 < st.st_size <= _MAX_DAEMON_JSON_BYTES:
                        candidates.append((st.st_mtime_ns, path))
                except OSError:
                    continue
        except OSError:
            continue

    candidates.sort(key=lambda item: item[0], reverse=True)
    endpoints: list[LocalServerEndpoint] = []
    for _, path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        pid = data.get("pid")
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
            continue
        proc_info = live_processes.get(pid)
        if proc_info is None:
            continue
        comm, args = proc_info
        if not _is_antigravity_process(comm, args):
            continue
        raw_token = data.get("csrfToken")
        if not isinstance(raw_token, str) or not raw_token.strip():
            raw_token = data.get("csrf_token")
        if not isinstance(raw_token, str):
            continue
        csrf_token = raw_token.strip()
        if not csrf_token:
            continue
        https_port = _parse_valid_port(data.get("httpsPort")) or _parse_valid_port(data.get("https_port"))
        http_port = _parse_valid_port(data.get("httpPort")) or _parse_valid_port(data.get("http_port"))
        if https_port is not None:
            endpoints.append(
                LocalServerEndpoint(
                    pid=pid, host="127.0.0.1", port=https_port, csrf_token=csrf_token, scheme="https"
                )
            )
        if http_port is not None:
            endpoints.append(
                LocalServerEndpoint(
                    pid=pid, host="127.0.0.1", port=http_port, csrf_token=csrf_token, scheme="http"
                )
            )
        if https_port is None and http_port is None and port_lookup is not None:
            for port in port_lookup({pid}).get(pid, []):
                for scheme in ("https", "http"):
                    endpoints.append(
                        LocalServerEndpoint(
                            pid=pid, host="127.0.0.1", port=port, csrf_token=csrf_token, scheme=scheme
                        )
                    )
    return _dedupe_endpoints(endpoints)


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
    from .agent_detector import read_windows_process_command_lines

    result = read_windows_process_command_lines(pids)
    missing = [int(p) for p in pids if int(p) not in result]
    if not missing:
        return result

    filt = " OR ".join(f"ProcessId={p}" for p in missing)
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
        return result
    if proc.returncode != 0:
        return result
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
    if not samples:
        return []
    live_processes = {s.pid: (s.comm, s.args) for s in samples}
    daemon_endpoints = _discover_daemon_file_servers(
        live_processes,
        port_lookup=_windows_listening_ports_by_pid,
    )
    daemon_pids = {ep.pid for ep in daemon_endpoints}

    candidates = [
        (s.pid, s.comm, s.args)
        for s in samples
        if s.pid not in daemon_pids and _is_antigravity_process(s.comm)
    ]
    if not candidates:
        return daemon_endpoints

    inline_args: dict[int, str] = {}
    need_cmdline_pids: list[int] = []
    for pid, comm, args in candidates:
        if args and args.strip().lower() != comm.strip().lower():
            inline_args[pid] = args
        else:
            need_cmdline_pids.append(pid)

    cmdlines = dict(inline_args)
    if need_cmdline_pids:
        cmdlines.update(_windows_process_command_lines(need_cmdline_pids))

    tcp_ports = _windows_listening_ports_by_pid({pid for pid, _, _ in candidates})
    prioritized: list[tuple[int, list[LocalServerEndpoint]]] = []
    for pid, comm, _ in candidates:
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
    cli_endpoints: list[LocalServerEndpoint] = []
    for _, ep_list in prioritized:
        cli_endpoints.extend(ep_list)
    return _dedupe_endpoints(daemon_endpoints + cli_endpoints)


def _macos_listening_ports_by_pid(target_pids: set[int]) -> dict[int, list[int]]:
    if sys.platform != "darwin" or not target_pids:
        return {}
    by_pid: dict[int, list[int]] = {}
    for pid in sorted(target_pids):
        try:
            lsof_proc = subprocess.run(
                ["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if lsof_proc.returncode == 0:
                ports: list[int] = []
                for m in re.finditer(r"(?:127\.0\.0\.1|\[::1\]|\*):(\d+)\s+\(LISTEN\)", lsof_proc.stdout):
                    p = int(m.group(1))
                    if 1 <= p <= 65535 and p not in ports:
                        ports.append(p)
                if ports:
                    by_pid[pid] = ports
        except (OSError, subprocess.SubprocessError):
            continue
    return by_pid


def _discover_macos_servers() -> list[LocalServerEndpoint]:
    from .agent_detector import _extract_comm_from_args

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
    live_processes: dict[int, tuple[str, str]] = {}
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
        comm = _extract_comm_from_args(args)
        live_processes[pid] = (comm, args)
        if not _is_antigravity_process(comm, args):
            continue
        token, arg_ports = parse_csrf_and_ports_from_args(args)
        if token:
            candidates.append((pid, token, arg_ports))

    daemon_endpoints = _discover_daemon_file_servers(
        live_processes,
        port_lookup=_macos_listening_ports_by_pid,
    )
    daemon_pids = {ep.pid for ep in daemon_endpoints}

    remaining_pids = {pid for pid, _, _ in candidates if pid not in daemon_pids}
    lsof_ports = _macos_listening_ports_by_pid(remaining_pids) if remaining_pids else {}

    cli_endpoints: list[LocalServerEndpoint] = []
    for pid, token, arg_ports in candidates:
        if pid in daemon_pids:
            continue
        ports = list(arg_ports)
        for p in lsof_ports.get(pid, []):
            if p not in ports:
                ports.append(p)
        for port in ports:
            for scheme in ("https", "http"):
                cli_endpoints.append(
                    LocalServerEndpoint(pid=pid, host="127.0.0.1", port=port, csrf_token=token, scheme=scheme)
                )
    return _dedupe_endpoints(daemon_endpoints + cli_endpoints)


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
            "x-antigravity-csrf-token": endpoint.csrf_token,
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


def _extract_plan_name(
    plan_info: dict[str, Any] | None,
    user_tier: dict[str, Any] | None = None,
) -> str:
    if isinstance(user_tier, dict):
        tier_name = str(user_tier.get("name") or user_tier.get("description") or "").strip()
        if tier_name:
            return tier_name[:40]
    if isinstance(plan_info, dict):
        raw_name = str(plan_info.get("planName") or plan_info.get("teamsTier") or "").strip()
        if raw_name:
            return raw_name[:40]
    return "Antigravity"


def _has_google_one_credits(user_tier: dict[str, Any] | None) -> bool:
    if not isinstance(user_tier, dict):
        return False
    credits = user_tier.get("availableCredits")
    if not isinstance(credits, list):
        return False
    return any(
        isinstance(item, dict) and str(item.get("creditType") or "").strip().upper() == "GOOGLE_ONE_AI"
        for item in credits
    )


def _build_windows_from_payload(
    *,
    configs: list[Any],
    plan_status: dict[str, Any] | None,
    plan_info: dict[str, Any] | None,
    queried_at: datetime,
    explicit_five_hour: dict[str, Any] | None = None,
    explicit_weekly: dict[str, Any] | None = None,
    user_tier: dict[str, Any] | None = None,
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

    # Third slot: prefer AI Credits if reported (unless Google One AI tier supersedes legacy Windsurf fields),
    # otherwise fall back to Gemini Flash bucket.
    credits_added = False
    if (
        not _has_google_one_credits(user_tier)
        and isinstance(plan_status, dict)
        and isinstance(plan_info, dict)
    ):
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

    return UsageSnapshot(
        plan_type="antigravity_plan",
        queried_at=queried_at,
        windows=tuple(windows),
        plan_name=_extract_plan_name(plan_info, user_tier),
    )


def _is_third_party_group(group: dict[str, Any], buckets: list[Any]) -> bool:
    text = f"{group.get('displayName') or ''} {group.get('description') or ''}".lower()
    if any(k in text for k in ("claude", "gpt", "sonnet", "opus", "haiku", "o3", "o4")):
        return True
    return any(
        isinstance(b, dict) and str(b.get("bucketId") or "").strip().lower().startswith("3p")
        for b in buckets
    )


def _bucket_window_kind(bucket: dict[str, Any]) -> str | None:
    win = str(bucket.get("window") or "").strip().lower()
    bid = str(bucket.get("bucketId") or "").strip().lower()
    if win in ("5h", "five_hour", "5_hour") or "5h" in bid:
        return "five_hour"
    if win in ("weekly", "week", "7d") or "weekly" in bid:
        return "weekly"
    return None


def _parse_quota_summary_groups(
    groups: list[Any],
    queried_at: datetime,
    *,
    plan_info: dict[str, Any] | None = None,
    user_tier: dict[str, Any] | None = None,
) -> UsageSnapshot | None:
    primary_5h: tuple[float, datetime | None] | None = None
    primary_weekly: tuple[float, datetime | None] | None = None
    tp_5h: tuple[float, datetime | None] | None = None
    tp_weekly: tuple[float, datetime | None] | None = None
    third_party_buckets: list[tuple[float, datetime | None]] = []
    has_third_party = False

    for group in groups:
        if not isinstance(group, dict):
            continue
        buckets = group.get("buckets")
        if not isinstance(buckets, list):
            continue
        is_3p = _is_third_party_group(group, buckets)
        if is_3p:
            has_third_party = True
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            frac = _parse_fraction(bucket.get("remainingFraction"))
            if frac is None:
                continue
            used_p = round(max(0.0, min(100.0, (1.0 - frac) * 100.0)), 2)
            reset_at = _parse_reset(bucket.get("resetTime"))
            kind = _bucket_window_kind(bucket)
            if is_3p:
                third_party_buckets.append((used_p, reset_at))
                if kind == "five_hour" and (tp_5h is None or used_p > tp_5h[0]):
                    tp_5h = (used_p, reset_at)
                elif kind == "weekly" and (tp_weekly is None or used_p > tp_weekly[0]):
                    tp_weekly = (used_p, reset_at)
            else:
                if kind == "five_hour" and (primary_5h is None or used_p > primary_5h[0]):
                    primary_5h = (used_p, reset_at)
                elif kind == "weekly" and (primary_weekly is None or used_p > primary_weekly[0]):
                    primary_weekly = (used_p, reset_at)

    windows: list[QuotaWindow] = []
    if primary_5h is not None or primary_weekly is not None:
        if primary_5h is not None:
            windows.append(
                QuotaWindow(
                    kind="five_hour",
                    used_percent=primary_5h[0],
                    reset_at=primary_5h[1],
                    label="Gemini 5 小时" if has_third_party else "5 小时",
                )
            )
        if primary_weekly is not None:
            windows.append(
                QuotaWindow(
                    kind="weekly",
                    used_percent=primary_weekly[0],
                    reset_at=primary_weekly[1],
                    label="Gemini 每周" if has_third_party else "每周",
                )
            )
        if third_party_buckets:
            tightest_3p = max(
                third_party_buckets, key=lambda item: (item[0], 1 if item[1] is not None else 0)
            )
            windows.append(
                QuotaWindow(
                    kind="monthly",
                    used_percent=tightest_3p[0],
                    reset_at=tightest_3p[1],
                    label="Claude · GPT",
                )
            )
    elif third_party_buckets:
        if tp_5h is not None:
            windows.append(
                QuotaWindow(
                    kind="five_hour",
                    used_percent=tp_5h[0],
                    reset_at=tp_5h[1],
                    label="Claude · GPT 5 小时",
                )
            )
        if tp_weekly is not None:
            windows.append(
                QuotaWindow(
                    kind="weekly",
                    used_percent=tp_weekly[0],
                    reset_at=tp_weekly[1],
                    label="Claude · GPT 每周",
                )
            )
        if not windows:
            tightest_3p = max(
                third_party_buckets, key=lambda item: (item[0], 1 if item[1] is not None else 0)
            )
            windows.append(
                QuotaWindow(
                    kind="monthly",
                    used_percent=tightest_3p[0],
                    reset_at=tightest_3p[1],
                    label="Claude · GPT",
                )
            )

    if not windows:
        return None
    return UsageSnapshot(
        plan_type="antigravity_plan",
        queried_at=queried_at,
        windows=tuple(windows),
        plan_name=_extract_plan_name(plan_info, user_tier),
    )


def parse_antigravity_quota_summary(payload: dict[str, Any], queried_at: datetime) -> UsageSnapshot | None:
    if not isinstance(payload, dict):
        return None
    if isinstance(payload.get("response"), dict):
        summary = payload["response"]
    elif isinstance(payload.get("quotaSummary"), dict):
        summary = payload["quotaSummary"]
    else:
        summary = payload
    plan_status = summary.get("planStatus") if isinstance(summary.get("planStatus"), dict) else None
    plan_info = summary.get("planInfo") if isinstance(summary.get("planInfo"), dict) else None
    user_tier = summary.get("userTier") if isinstance(summary.get("userTier"), dict) else None
    groups = summary.get("groups")
    if isinstance(groups, list):
        grouped_snap = _parse_quota_summary_groups(
            groups,
            queried_at,
            plan_info=plan_info,
            user_tier=user_tier,
        )
        if grouped_snap is not None:
            return grouped_snap
    configs = summary.get("clientModelConfigs")
    if not isinstance(configs, list):
        configs = summary.get("modelQuotas") if isinstance(summary.get("modelQuotas"), list) else []
    five_h = summary.get("fiveHourQuota") if isinstance(summary.get("fiveHourQuota"), dict) else None
    weekly = summary.get("weeklyQuota") if isinstance(summary.get("weeklyQuota"), dict) else None
    return _build_windows_from_payload(
        configs=configs,
        plan_status=plan_status,
        plan_info=plan_info,
        queried_at=queried_at,
        explicit_five_hour=five_h,
        explicit_weekly=weekly,
        user_tier=user_tier,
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
    user_tier = user_status.get("userTier") if isinstance(user_status.get("userTier"), dict) else None
    return _build_windows_from_payload(
        configs=configs,
        plan_status=plan_status,
        plan_info=plan_info,
        queried_at=queried_at,
        user_tier=user_tier,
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
