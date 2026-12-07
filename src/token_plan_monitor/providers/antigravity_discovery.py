"""Local Antigravity Language Server discovery (daemon files + Win32/macOS processes)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import ipaddress
import json
import re
import socket
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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
    if buf is None or len(buf) < ctypes.sizeof(wintypes.DWORD) or buf_size.value < ctypes.sizeof(wintypes.DWORD):
        return {}
    num_entries = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD)).contents.value
    row_size = ctypes.sizeof(MIB_TCPROW_OWNER_PID)
    effective_size = min(len(buf), buf_size.value)
    max_rows = max(0, (effective_size - ctypes.sizeof(wintypes.DWORD)) // row_size)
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
    from ..core.process_utils import read_windows_process_command_lines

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
            stdin=subprocess.DEVNULL,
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
    from ..core.process_utils import sample_processes_windows

    samples = sample_processes_windows(candidate_exes=_ANTIGRAVITY_PROCESS_STEMS, sample_cpu=False) or []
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
    from ..core.process_utils import extract_comm_from_args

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
        comm = extract_comm_from_args(args)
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
