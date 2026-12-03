"""Cross-platform local process scanner and smoothed activity tracker for AI agents.

Uses stdlib only:
- macOS: ``ps -eo pid=,ppid=,pcpu=,comm=,args=`` with a 1.5s timeout.
- Windows: Win32 ``CreateToolhelp32Snapshot`` / ``Process32FirstW`` via ctypes
  (zero console flash, millisecond latency).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .agent_activity import (
    AGENT_CATALOG_BY_ID,
    AgentCatalogEntry,
    AgentPreferences,
    AgentSession,
    CustomAgentSpec,
)

logger = logging.getLogger(__name__)

_INTERPRETER_NAMES = frozenset(("node", "nodejs", "bun", "deno", "python", "python3", "uv", "npx", "pnpm"))
_IGNORED_BINARIES = frozenset((
    "rg", "grep", "egrep", "fgrep", "ps", "top", "htop", "pgrep", "pkill",
    "git", "vim", "nvim", "vi", "nano", "less", "more", "cat", "tail", "head",
    "sed", "awk", "find", "ls", "zsh", "bash", "sh", "fish", "tmux", "screen",
    "tokenplanmonitor", "token-plan-monitor", "token_plan_monitor",
))


@dataclass(frozen=True)
class ProcessSample:
    """One OS process observation."""

    pid: int
    ppid: int
    cpu_percent: float
    comm: str
    args: str = ""


def _extract_comm_from_args(args: str) -> str:
    """Extract executable path/name from ``ps`` ``args=`` even when paths contain spaces."""
    if not args:
        return ""
    lower = args.lower()
    marker = ".app/contents/macos/"
    if args.startswith("/"):
        idx = lower.find(marker)
        if idx != -1 and " -" not in lower[:idx] and " /" not in lower[:idx]:
            after = idx + len(marker)
            tail = args[after:]
            cuts = [pos for pos in (tail.find(" -"), tail.find(" /")) if pos != -1]
            exe_part = tail[: min(cuts)] if cuts else tail
            return exe_part.strip() or args[:after].strip()
        cuts = [pos for pos in (args.find(" -"), args.find(" /", 1)) if pos != -1]
        candidate = (args[: min(cuts)] if cuts else args).strip()
        cand_lower = candidate.lower()
        if any(
            seg in cand_lower
            for seg in (".app/", ".framework/", ".xpc/", ".bundle/", "/application support/")
        ):
            base = candidate.rsplit("/", 1)[-1].strip()
            if " " in base:
                base = base.split(None, 1)[0]
            if base:
                return base
    return args.split(None, 1)[0]


def parse_ps_output(output: str, *, exclude_pid: int | None = None) -> list[ProcessSample]:
    """Parse ``ps -eo pid=,ppid=,pcpu=,args=`` output safely."""
    samples: list[ProcessSample] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            cpu = float(parts[2].replace(",", "."))
        except ValueError:
            continue
        if pid <= 0 or (exclude_pid is not None and pid == exclude_pid):
            continue
        args = parts[3]
        comm = _extract_comm_from_args(args)
        samples.append(ProcessSample(pid=pid, ppid=ppid, cpu_percent=max(0.0, cpu), comm=comm, args=args))
    return samples


def sample_processes_macos() -> list[ProcessSample] | None:
    """Sample local processes on macOS via ``ps``, returning ``None`` on transient failure."""
    try:
        proc = subprocess.run(
            ["ps", "-ww", "-eo", "pid=,ppid=,pcpu=,args="],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return parse_ps_output(proc.stdout, exclude_pid=os.getpid())


class _WindowsCpuEstimator:
    """Computes per-PID CPU% from successive 100ns kernel+user time snapshots."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._prev: dict[int, tuple[int, float]] = {}

    def update(self, pid: int, total_100ns: int, now_mono: float) -> float:
        with self._lock:
            prev = self._prev.get(pid)
            self._prev[pid] = (total_100ns, now_mono)
            if prev is None:
                return 0.0
            prev_100ns, prev_mono = prev
            delta_wall = now_mono - prev_mono
            delta_cpu = (total_100ns - prev_100ns) / 10_000_000.0
            if delta_wall <= 0.0 or delta_cpu < 0.0:
                return 0.0
            return (delta_cpu / delta_wall) * 100.0

    def prune(self, alive_pids: set[int]) -> None:
        with self._lock:
            for pid in list(self._prev):
                if pid not in alive_pids:
                    self._prev.pop(pid, None)


_WINDOWS_CPU_ESTIMATOR = _WindowsCpuEstimator()
_CANDIDATE_WIN_EXES: frozenset[str] = frozenset(
    {name for entry in AGENT_CATALOG_BY_ID.values() for name in entry.process_names}
    | set(_INTERPRETER_NAMES)
)
_WIN32_API_LOCK = threading.Lock()
_WIN32_APIS: tuple[Any, Any] | None = None


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", wintypes.LPWSTR),
    ]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _get_win32_process_apis() -> tuple[Any, Any]:
    """Initialize Win32 kernel32/ntdll process APIs once across all threads."""
    global _WIN32_APIS
    with _WIN32_API_LOCK:
        if _WIN32_APIS is not None:
            return _WIN32_APIS
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        kernel32.Process32NextW.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        ntdll = getattr(ctypes.windll, "ntdll", None)
        if ntdll is not None:
            try:
                ntdll.NtQueryInformationProcess.argtypes = [
                    wintypes.HANDLE,
                    wintypes.ULONG,
                    ctypes.c_void_p,
                    wintypes.ULONG,
                    ctypes.POINTER(wintypes.ULONG),
                ]
                ntdll.NtQueryInformationProcess.restype = wintypes.LONG
            except Exception:
                ntdll = None
        _WIN32_APIS = (kernel32, ntdll)
        return _WIN32_APIS


def _read_windows_process_details(
    kernel32: Any,
    ntdll: Any,
    pid: int,
    *,
    fetch_cmdline: bool,
    now_mono: float,
    sample_cpu: bool = True,
) -> tuple[float, str | None]:
    """Query Windows CPU% and optional command line for one process handle."""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_CMDLINE_INFO_CLASS = 60
    MAX_CMDLINE_BYTES = 32768

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return 0.0, None
    cpu_pct = 0.0
    cmdline: str | None = None
    try:
        if sample_cpu:
            ct = wintypes.FILETIME()
            et = wintypes.FILETIME()
            kt = wintypes.FILETIME()
            ut = wintypes.FILETIME()
            if kernel32.GetProcessTimes(
                handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)
            ):
                k_100ns = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
                u_100ns = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
                cpu_pct = _WINDOWS_CPU_ESTIMATOR.update(pid, k_100ns + u_100ns, now_mono)

        if fetch_cmdline and ntdll is not None:
            needed = wintypes.ULONG(0)
            ntdll.NtQueryInformationProcess(
                handle, PROCESS_CMDLINE_INFO_CLASS, None, 0, ctypes.byref(needed)
            )
            buf_len = int(needed.value)
            if 0 < buf_len <= MAX_CMDLINE_BYTES:
                buf = ctypes.create_string_buffer(buf_len)
                status = ntdll.NtQueryInformationProcess(
                    handle, PROCESS_CMDLINE_INFO_CLASS, buf, buf_len, ctypes.byref(needed)
                )
                if status == 0:
                    ustr = _UNICODE_STRING.from_buffer(buf)
                    if ustr.Buffer and ustr.Length > 0:
                        cmdline = ctypes.wstring_at(ustr.Buffer, ustr.Length // 2)
    except Exception:
        pass
    finally:
        kernel32.CloseHandle(handle)
    return cpu_pct, cmdline


def sample_processes_windows() -> list[ProcessSample] | None:
    """Sample local processes on Windows via Win32 Toolhelp32 snapshot."""
    if sys.platform != "win32":
        return []

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE = wintypes.HANDLE(-1).value
    kernel32, ntdll = _get_win32_process_apis()

    handle = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if handle == INVALID_HANDLE:
        return None

    own_pid = os.getpid()
    now_mono = time.monotonic()
    alive_pids: set[int] = set()
    samples: list[ProcessSample] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(handle, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            if pid > 0 and pid != own_pid:
                alive_pids.add(pid)
                exe = str(entry.szExeFile)
                norm = _normalize_exe_name(exe)
                cpu_pct = 0.0
                args = exe
                if norm in _CANDIDATE_WIN_EXES:
                    cpu_pct, cmdline = _read_windows_process_details(
                        kernel32,
                        ntdll,
                        pid,
                        fetch_cmdline=True,
                        now_mono=now_mono,
                    )
                    if cmdline:
                        args = cmdline
                samples.append(
                    ProcessSample(
                        pid=pid,
                        ppid=int(entry.th32ParentProcessID),
                        cpu_percent=cpu_pct,
                        comm=exe,
                        args=args,
                    )
                )
            ok = kernel32.Process32NextW(handle, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(handle)
        _WINDOWS_CPU_ESTIMATOR.prune(alive_pids)
    return samples


def read_windows_process_command_lines(pids: Iterable[int]) -> dict[int, str]:
    """Read command lines for specific Windows PIDs without mutating CPU baselines."""
    if sys.platform != "win32":
        return {}
    clean_pids = list(dict.fromkeys(
        int(p) for p in pids if not isinstance(p, bool) and isinstance(p, int) and p > 0
    ))
    if not clean_pids:
        return {}
    kernel32, ntdll = _get_win32_process_apis()
    result: dict[int, str] = {}
    for pid in clean_pids:
        _, cmdline = _read_windows_process_details(
            kernel32,
            ntdll,
            pid,
            fetch_cmdline=True,
            now_mono=0.0,
            sample_cpu=False,
        )
        if cmdline and cmdline.strip():
            result[pid] = cmdline.strip()
    return result


def sample_processes(platform: str | None = None) -> list[ProcessSample] | None:
    target = platform or sys.platform
    if target == "darwin":
        return sample_processes_macos()
    if target == "win32":
        return sample_processes_windows()
    return []


def _normalize_exe_name(comm: str) -> str:
    raw = (comm or "").strip().replace("\\", "/")
    base = Path(raw).name.lower() if raw else ""
    if base.endswith(".exe"):
        base = base[:-4]
    return base


def _is_self_process(args_lower: str) -> bool:
    return (
        "token_plan_monitor" in args_lower
        or "token-plan-monitor" in args_lower
        or "tokenplanmonitor" in args_lower
    )


_CODEX_DAEMON_SUBCOMMANDS = frozenset(("app-server", "exec-server", "mcp-server", "mcp"))
_CODEX_VALUE_FLAGS = frozenset((
    "-c", "--config", "-m", "--model", "-p", "--profile",
    "--cd", "-i", "--image", "-s", "--sandbox", "-a", "--ask-for-approval",
))
_SCRIPT_EXTS = (".js", ".mjs", ".cjs", ".ts")


def _strip_script_ext(name: str) -> str:
    for ext in _SCRIPT_EXTS:
        if name.endswith(ext):
            return name[: -len(ext)]
    return name


def _is_codex_daemon(args_lower: str) -> bool:
    tokens = args_lower.split()
    if not tokens:
        return False
    i = 1
    if _normalize_exe_name(tokens[0]) in _INTERPRETER_NAMES:
        while i < len(tokens) and tokens[i].startswith("-"):
            i += 1
        i += 1  # Skip the script/entrypoint token itself
    while i < len(tokens):
        tok = tokens[i]
        if tok in _CODEX_VALUE_FLAGS:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok in _CODEX_DAEMON_SUBCOMMANDS
    return False


def _is_language_server(exe: str) -> bool:
    return exe == "language_server" or exe.startswith("language_server_")


def _is_explicit_subagent_cli(agent_id: str, args_lower: str) -> bool:
    tokens = args_lower.split()
    if not tokens:
        return False
    if agent_id == "claude_code":
        return "-p" in tokens[1:] or "--print" in tokens[1:]
    if agent_id == "codex":
        i = 1
        if _normalize_exe_name(tokens[0]) in _INTERPRETER_NAMES:
            while i < len(tokens) and tokens[i].startswith("-"):
                i += 1
            i += 1
        while i < len(tokens):
            tok = tokens[i]
            if tok in _CODEX_VALUE_FLAGS:
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            return tok == "exec"
    return False


def _match_entry(
    sample: ProcessSample,
    exe: str,
    args_lower: str,
    entry: AgentCatalogEntry,
) -> bool:
    if "helper" in exe or "crashpad" in exe or "shipit" in exe:
        return False
    if exe in entry.process_names:
        if _is_language_server(exe):
            return "antigravity" in args_lower or "agy" in args_lower
        if entry.agent_id == "codex" and _is_codex_daemon(args_lower):
            return False
        if entry.is_ide_host and "--type=" in args_lower:
            return False
        return True
    if exe in _INTERPRETER_NAMES:
        tokens = [t for t in args_lower.split()[1:] if not t.startswith("-")][:5]
        for token in tokens:
            token_base = _normalize_exe_name(token)
            if token_base in entry.process_names or _strip_script_ext(token_base) in entry.process_names:
                if entry.agent_id == "codex" and _is_codex_daemon(args_lower):
                    return False
                return True
            for marker in entry.arg_markers:
                if token == marker or token.endswith(marker) or f"{marker}/" in token:
                    if entry.agent_id == "codex" and _is_codex_daemon(args_lower):
                        return False
                    return True
    if entry.is_ide_host and "--type=" not in args_lower and any(
        marker in args_lower for marker in entry.arg_markers if ".app" in marker
    ):
        if exe == entry.agent_id or exe in entry.process_names:
            return True
    return False


def match_process(
    sample: ProcessSample,
    enabled_entries: Iterable[AgentCatalogEntry],
    custom_specs: Iterable[CustomAgentSpec],
) -> tuple[str, str, float, bool] | None:
    """Return ``(agent_id, label, cpu_threshold, is_ide_host)`` or None."""
    exe = _normalize_exe_name(sample.comm)
    if not exe or exe in _IGNORED_BINARIES:
        return None
    args_lower = (sample.args or sample.comm).lower()
    if _is_self_process(args_lower):
        return None

    for entry in enabled_entries:
        if _match_entry(sample, exe, args_lower, entry):
            threshold = (
                4.0
                if entry.agent_id == "antigravity" and _is_language_server(exe)
                else entry.cpu_active_threshold
            )
            return entry.agent_id, entry.label, threshold, entry.is_ide_host

    for spec in custom_specs:
        pat = spec.pattern.lower()
        if exe == pat or exe.startswith(pat + "-") or (exe in _INTERPRETER_NAMES and pat in args_lower):
            return spec.agent_id, spec.label, 3.5, False
    return None


@dataclass
class _PidActivityState:
    ema_cpu: float = 0.0
    active_streak: int = 0
    quiet_streak: int = 0
    is_active: bool = False


class ProcessActivityTracker:
    """Two-sample smoothed EMA tracker converting raw active processes into ``AgentSession``s."""

    def __init__(self) -> None:
        self._pids: dict[int, _PidActivityState] = {}

    def evaluate(
        self,
        samples: Iterable[ProcessSample],
        prefs: AgentPreferences,
        now: datetime,
    ) -> tuple[list[AgentSession], set[int]]:
        sample_list = list(samples)
        alive_pids = {s.pid for s in sample_list}

        if not prefs.enabled:
            self._pids.clear()
            return [], alive_pids

        enabled_entries = [
            AGENT_CATALOG_BY_ID[agent_id]
            for agent_id in prefs.enabled_agents
            if agent_id in AGENT_CATALOG_BY_ID
        ]

        sample_by_pid = {s.pid: s for s in sample_list}
        children_by_ppid: dict[int, list[ProcessSample]] = {}
        matched_by_pid: dict[int, tuple[ProcessSample, str, str, float, bool]] = {}
        for sample in sample_list:
            children_by_ppid.setdefault(sample.ppid, []).append(sample)
            matched = match_process(sample, enabled_entries, prefs.custom_agents)
            if matched is not None:
                matched_by_pid[sample.pid] = (sample, *matched)

        # Deduplicate parent-child same-agent wrapper chains (e.g. npx -> node -> claude),
        # while promoting explicit headless child CLI invocations (e.g. claude -p / codex exec).
        suppressed_pids: set[int] = set()
        subagent_parent_by_pid: dict[int, int] = {}
        for pid, (sample, agent_id, _, _, is_ide_host) in matched_by_pid.items():
            if is_ide_host:
                continue
            args_lower = (sample.args or sample.comm).lower()
            is_explicit_sub = _is_explicit_subagent_cli(agent_id, args_lower)
            cur_ppid = sample.ppid
            for _ in range(4):
                if cur_ppid <= 1:
                    break
                ancestor = matched_by_pid.get(cur_ppid)
                if ancestor is not None and ancestor[1] == agent_id:
                    anc_sample = ancestor[0]
                    anc_exe = _normalize_exe_name(anc_sample.comm)
                    anc_args = (anc_sample.args or anc_sample.comm).lower()
                    # Wrapper parent (npx/node/bun) launching the exact same subagent CLI should still deduplicate.
                    if is_explicit_sub and anc_exe not in _INTERPRETER_NAMES and not _is_explicit_subagent_cli(agent_id, anc_args):
                        subagent_parent_by_pid[pid] = cur_ppid
                    else:
                        suppressed_pids.add(pid)
                    break
                parent_sample = sample_by_pid.get(cur_ppid)
                if parent_sample is None:
                    break
                cur_ppid = parent_sample.ppid

        active_matched = {pid: item for pid, item in matched_by_pid.items() if pid not in suppressed_pids}

        def _subtree_cpu(root_pid: int) -> float:
            total = active_matched[root_pid][0].cpu_percent
            queue: list[tuple[int, int]] = [(root_pid, 0)]
            visited = {root_pid}
            while queue:
                cur_pid, depth = queue.pop()
                if depth >= 6:
                    continue
                for child in children_by_ppid.get(cur_pid, ()):
                    if child.pid in visited or child.pid in active_matched:
                        continue
                    visited.add(child.pid)
                    total += child.cpu_percent
                    queue.append((child.pid, depth + 1))
            return total

        best_per_agent_key: dict[str, tuple[AgentSession, float]] = {}
        seen_matched_pids: set[int] = set()

        for pid, (sample, agent_id, label, threshold, is_ide_host) in active_matched.items():
            seen_matched_pids.add(pid)
            effective_cpu = sample.cpu_percent if is_ide_host else _subtree_cpu(pid)

            state = self._pids.get(pid)
            if state is None:
                state = _PidActivityState(ema_cpu=effective_cpu)
                self._pids[pid] = state
            else:
                state.ema_cpu = 0.6 * effective_cpu + 0.4 * state.ema_cpu

            if state.ema_cpu >= threshold:
                state.active_streak += 1
                state.quiet_streak = 0
                if state.active_streak >= 2:
                    state.is_active = True
            else:
                state.quiet_streak += 1
                state.active_streak = 0
                if state.quiet_streak >= 2:
                    state.is_active = False

            if not state.is_active:
                continue

            parent_pid = subagent_parent_by_pid.get(pid)
            is_sub = parent_pid is not None
            if is_sub:
                session_key = f"proc:{agent_id}:pid:{parent_pid}:sub:{pid}"
                candidate = AgentSession(
                    agent_id=agent_id,
                    label=label,
                    phase="running",
                    source="process_active",
                    session_key=session_key,
                    detail="子进程活跃",
                    updated_at=now,
                    pid=pid,
                    is_subagent=True,
                    parent_session_id=f"pid:{parent_pid}",
                    subagent_id=f"pid:{pid}",
                    subagent_type="CLI",
                )
            else:
                session_key = f"proc:{agent_id}" if is_ide_host else f"proc:{agent_id}:{pid}"
                candidate = AgentSession(
                    agent_id=agent_id,
                    label=label,
                    phase="running",
                    source="process_active",
                    session_key=session_key,
                    detail="进程活跃",
                    updated_at=now,
                    pid=pid,
                )
            existing = best_per_agent_key.get(session_key)
            if existing is None or state.ema_cpu > existing[1]:
                best_per_agent_key[session_key] = (candidate, state.ema_cpu)

        for stale_pid in list(self._pids):
            if stale_pid not in seen_matched_pids:
                del self._pids[stale_pid]

        return [pair[0] for pair in best_per_agent_key.values()], alive_pids
