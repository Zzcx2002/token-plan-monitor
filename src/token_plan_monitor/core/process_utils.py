"""Cross-platform OS process sampling and command-line inspection helpers."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_INTERPRETER_NAMES = frozenset(("node", "nodejs", "bun", "deno", "python", "python3", "uv", "npx", "pnpm"))


@dataclass(frozen=True)
class ProcessSample:
    """One OS process observation."""

    pid: int
    ppid: int
    cpu_percent: float
    comm: str
    args: str = ""


def normalize_exe_name(comm: str) -> str:
    raw = (comm or "").strip().strip("\"'").strip().replace("\\", "/").rstrip("/")
    if not raw or (len(raw) == 2 and raw[1] == ":"):
        return ""
    base = raw.rsplit("/", 1)[-1].lower()
    return base[:-4] if base.endswith(".exe") else base


def split_cmdline_tokens(cmdline: str) -> list[str]:
    """Split a command line into tokens, handling quoted paths with spaces."""
    tokens: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    in_token = False
    for ch in cmdline or "":
        if quote is not None:
            if ch == quote:
                quote = None
            else:
                buf.append(ch)
        elif ch in ('"', "'"):
            quote = ch
            in_token = True
        elif ch.isspace():
            if in_token:
                tokens.append("".join(buf))
                buf.clear()
                in_token = False
        else:
            buf.append(ch)
            in_token = True
    if in_token:
        tokens.append("".join(buf))
    return tokens


def extract_comm_from_args(args: str) -> str:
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
            exe_part = (tail[: min(cuts)] if cuts else tail).strip()
            if exe_part:
                if " helper" not in exe_part.lower() and " (" not in exe_part:
                    exe_part = exe_part.split(None, 1)[0]
                return exe_part
            return args[:after].strip()
        cuts = [pos for pos in (args.find(" -"), args.find(" /", 1)) if pos != -1]
        candidate = (args[: min(cuts)] if cuts else args).strip()
        cand_lower = candidate.lower()
        if any(
            seg in cand_lower
            for seg in (".app/", ".framework/", ".xpc/", ".bundle/", "/application support/")
        ):
            base = candidate.rsplit("/", 1)[-1].strip()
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
        comm = extract_comm_from_args(args)
        samples.append(ProcessSample(pid=pid, ppid=ppid, cpu_percent=max(0.0, cpu), comm=comm, args=args))
    return samples


def sample_processes_macos() -> list[ProcessSample] | None:
    """Sample local processes on macOS via ``ps``, returning ``None`` on transient failure."""
    try:
        proc = subprocess.run(
            ["ps", "-ww", "-eo", "pid=,ppid=,pcpu=,args="],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=1.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("macOS ps sampling failed: %s", exc)
        return None
    if proc.returncode != 0:
        logger.debug("macOS ps exited with code %d", proc.returncode)
        return None
    return parse_ps_output(proc.stdout, exclude_pid=os.getpid())


class WindowsCpuEstimator:
    """Computes per-PID CPU% from successive 100ns kernel+user time snapshots."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._prev: dict[int, tuple[int, int, float]] = {}

    def update(self, pid: int, total_100ns: int, now_mono: float, *, creation_time_100ns: int = 0) -> float:
        with self._lock:
            prev = self._prev.get(pid)
            self._prev[pid] = (creation_time_100ns, total_100ns, now_mono)
            if prev is None:
                return 0.0
            prev_creation, prev_100ns, prev_mono = prev
            if creation_time_100ns != 0 and prev_creation != 0 and creation_time_100ns != prev_creation:
                return 0.0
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


WINDOWS_CPU_ESTIMATOR = WindowsCpuEstimator()
_WindowsCpuEstimator = WindowsCpuEstimator
_WINDOWS_CPU_ESTIMATOR = WINDOWS_CPU_ESTIMATOR
_WIN_CMDLINE_LOCK = threading.Lock()
_WIN_CMDLINE_CACHE: dict[int, tuple[int, str]] = {}
_MAX_WIN_CMDLINE_CACHE = 512
_WIN_NON_AGENT_CACHE: dict[tuple[int, int], None] = {}
_WIN_NON_AGENT_MARKERS: frozenset[str] | None = None
_WIN_SKIPPED_PIDS: dict[int, tuple[int, str, float, bool]] = {}
_WIN_SKIPPED_TTL_SECONDS = 20.0
_MAX_WIN_NON_AGENT_CACHE = 1024
_WIN32_API_LOCK = threading.Lock()
_WIN32_APIS: tuple[Any, Any] | None = None


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", ctypes.c_void_p),
    ]


def _decode_unicode_string_buffer(buf: ctypes.Array[Any], buf_len: int) -> str | None:
    """Safely decode a _UNICODE_STRING + trailing UTF-16LE payload inside ``buf``."""
    effective_len = min(buf_len, ctypes.sizeof(buf))
    header_size = ctypes.sizeof(_UNICODE_STRING)
    if effective_len < header_size:
        return None
    ustr = _UNICODE_STRING.from_buffer(buf)
    ptr = ustr.Buffer
    length = int(ustr.Length)
    if not ptr or length <= 0 or length % 2 != 0 or int(ustr.MaximumLength) < length:
        return None
    buf_addr = ctypes.addressof(buf)
    if not (buf_addr + header_size <= ptr <= buf_addr + effective_len - length):
        return None
    offset = ptr - buf_addr
    return memoryview(buf).tobytes()[offset : offset + length].decode("utf-16-le", errors="replace")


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
        win_dll = getattr(ctypes, "WinDLL", None)
        if sys.platform != "win32" or win_dll is None:
            raise RuntimeError("WinDLL is only available on Windows")
        kernel32 = win_dll("kernel32", use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.argtypes, kernel32.CreateToolhelp32Snapshot.restype = [wintypes.DWORD, wintypes.DWORD], wintypes.HANDLE
        kernel32.Process32FirstW.argtypes, kernel32.Process32FirstW.restype = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)], wintypes.BOOL
        kernel32.Process32NextW.argtypes, kernel32.Process32NextW.restype = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)], wintypes.BOOL
        kernel32.OpenProcess.argtypes, kernel32.OpenProcess.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE
        ft_ptr = ctypes.POINTER(wintypes.FILETIME)
        kernel32.GetProcessTimes.argtypes, kernel32.GetProcessTimes.restype = [wintypes.HANDLE, ft_ptr, ft_ptr, ft_ptr, ft_ptr], wintypes.BOOL
        kernel32.CloseHandle.argtypes, kernel32.CloseHandle.restype = [wintypes.HANDLE], wintypes.BOOL
        try:
            ntdll = win_dll("ntdll", use_last_error=True)
        except OSError:
            ntdll = None
        if ntdll is not None:
            try:
                ntdll.NtQueryInformationProcess.argtypes = [
                    wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG),
                ]
                ntdll.NtQueryInformationProcess.restype = wintypes.LONG
            except Exception:
                ntdll = None
        _WIN32_APIS = (kernel32, ntdll)
        return _WIN32_APIS


_WIN_IDE_HOST_EXES = frozenset(("cursor", "antigravity", "agy", "trae", "trae cn", "qoder", "qoder cn", "windsurf", "kiro"))
_EXCLUDED_ELECTRON_HELPER_TYPES = (
    "--type=gpu-process", "--type=renderer", "--type=crashpad-handler",
    "--type=zygote", "--type=ppapi", "--type=broker",
)
_ELECTRON_WORKER_MARKERS = (
    "--type=extensionhost", "--type=extension-host", "extensionhost",
    "extension-host", "ai-worker", "cursor-agent", "node.mojom.nodeservice",
)


def _is_electron_helper_cmdline(cmdline: str | None) -> bool:
    if not cmdline:
        return False
    lower = cmdline.lower()
    tokens = lower.split()
    if any(tok in _EXCLUDED_ELECTRON_HELPER_TYPES for tok in tokens):
        return True
    if "--type=utility" in tokens:
        return not any(marker in lower for marker in _ELECTRON_WORKER_MARKERS)
    return False


def _prune_windows_cmdline_cache(alive_pids: set[int], *, now_mono: float | None = None) -> None:
    with _WIN_CMDLINE_LOCK:
        for pid in list(_WIN_CMDLINE_CACHE):
            if pid not in alive_pids:
                _WIN_CMDLINE_CACHE.pop(pid, None)
        for key in list(_WIN_NON_AGENT_CACHE):
            if key[0] not in alive_pids:
                _WIN_NON_AGENT_CACHE.pop(key, None)
        for pid, entry in list(_WIN_SKIPPED_PIDS.items()):
            if pid not in alive_pids or (
                now_mono is not None and (now_mono - entry[2]) >= _WIN_SKIPPED_TTL_SECONDS
            ):
                _WIN_SKIPPED_PIDS.pop(pid, None)


def _matches_cmdline_markers(norm_exe: str, cmdline: str | None, markers: frozenset[str]) -> bool:
    if norm_exe not in _INTERPRETER_NAMES:
        return True
    if not cmdline:
        return False
    lower = cmdline.lower().replace("\\", "/")
    return any(marker in lower for marker in markers)


def _read_windows_process_details(
    kernel32: Any, ntdll: Any, pid: int, *, fetch_cmdline: bool, now_mono: float,
    sample_cpu: bool = True, skip_non_agent: bool = False,
    norm_exe: str = "", non_agent_markers: frozenset[str] | None = None,
) -> tuple[float, str | None, bool]:
    """Query Windows CPU% and optional command line for one process handle."""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_CMDLINE_INFO_CLASS = 60
    MAX_CMDLINE_BYTES = 32768

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return 0.0, None, False
    cpu_pct = 0.0
    cmdline: str | None = None
    creation_time_100ns = 0
    try:
        if sample_cpu or fetch_cmdline:
            ct, et, kt, ut = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
            if kernel32.GetProcessTimes(handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                creation_time_100ns = (ct.dwHighDateTime << 32) | ct.dwLowDateTime
                if skip_non_agent and creation_time_100ns != 0:
                    with _WIN_CMDLINE_LOCK:
                        if (pid, creation_time_100ns) in _WIN_NON_AGENT_CACHE:
                            return 0.0, None, True
                if sample_cpu:
                    k_100ns = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
                    u_100ns = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
                    cpu_pct = _WINDOWS_CPU_ESTIMATOR.update(
                        pid, k_100ns + u_100ns, now_mono, creation_time_100ns=creation_time_100ns,
                    )

        if fetch_cmdline and creation_time_100ns != 0:
            with _WIN_CMDLINE_LOCK:
                cached = _WIN_CMDLINE_CACHE.get(pid)
                if cached is not None and cached[0] == creation_time_100ns:
                    cmdline = cached[1]
                    _WIN_CMDLINE_CACHE.pop(pid, None)
                    _WIN_CMDLINE_CACHE[pid] = cached

        if fetch_cmdline and cmdline is None and ntdll is not None:
            needed = wintypes.ULONG(0)
            ntdll.NtQueryInformationProcess(handle, PROCESS_CMDLINE_INFO_CLASS, None, 0, ctypes.byref(needed))
            buf_len = int(needed.value)
            if 0 < buf_len <= MAX_CMDLINE_BYTES:
                buf = ctypes.create_string_buffer(buf_len)
                status = ntdll.NtQueryInformationProcess(handle, PROCESS_CMDLINE_INFO_CLASS, buf, buf_len, ctypes.byref(needed))
                if status == 0:
                    cmdline = _decode_unicode_string_buffer(buf, buf_len)
                    if cmdline is not None and creation_time_100ns != 0:
                        with _WIN_CMDLINE_LOCK:
                            if pid in _WIN_CMDLINE_CACHE:
                                _WIN_CMDLINE_CACHE.pop(pid, None)
                            elif len(_WIN_CMDLINE_CACHE) >= _MAX_WIN_CMDLINE_CACHE:
                                _WIN_CMDLINE_CACHE.pop(next(iter(_WIN_CMDLINE_CACHE)), None)
                            _WIN_CMDLINE_CACHE[pid] = (creation_time_100ns, cmdline)

        if skip_non_agent and fetch_cmdline and cmdline is not None and creation_time_100ns != 0:
            cmd_lower = cmdline.lower()
            is_python_acp = norm_exe in ("python", "python3") and "acp" in cmd_lower
            is_non_agent = (
                _is_electron_helper_cmdline(cmdline)
                or (
                    non_agent_markers is not None
                    and norm_exe in _INTERPRETER_NAMES
                    and not is_python_acp
                    and not _matches_cmdline_markers(norm_exe, cmdline, non_agent_markers)
                )
                or (non_agent_markers is not None and norm_exe == "cmd" and "hermes" not in cmd_lower)
            )
            if is_non_agent:
                with _WIN_CMDLINE_LOCK:
                    if len(_WIN_NON_AGENT_CACHE) >= _MAX_WIN_NON_AGENT_CACHE:
                        _WIN_NON_AGENT_CACHE.pop(next(iter(_WIN_NON_AGENT_CACHE)), None)
                    _WIN_NON_AGENT_CACHE[(pid, creation_time_100ns)] = None
                return 0.0, cmdline, True
    except Exception as exc:
        logger.debug("Windows process detail query failed for pid=%d: %s", pid, exc)
    finally:
        kernel32.CloseHandle(handle)
    return cpu_pct, cmdline, False


def sample_processes_windows(
    candidate_exes: frozenset[str] | None = None,
    *,
    sample_cpu: bool = True,
    cmdline_markers: frozenset[str] | None = None,
) -> list[ProcessSample] | None:
    """Sample local processes on Windows via Win32 Toolhelp32 snapshot."""
    global _WIN_NON_AGENT_MARKERS
    if sys.platform != "win32":
        return []
    with _WIN_CMDLINE_LOCK:
        if cmdline_markers != _WIN_NON_AGENT_MARKERS:
            _WIN_NON_AGENT_CACHE.clear()
            _WIN_SKIPPED_PIDS.clear()
            _WIN_NON_AGENT_MARKERS = cmdline_markers

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE = wintypes.HANDLE(-1).value
    kernel32, ntdll = _get_win32_process_apis()

    handle = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not handle or handle == INVALID_HANDLE:
        logger.debug("CreateToolhelp32Snapshot failed (last_error=%d)", ctypes.get_last_error())
        return None

    own_pid, now_mono = os.getpid(), time.monotonic()
    alive_pids: set[int] = set()
    samples: list[ProcessSample] = []
    candidate_pids: set[int] = set()
    skipped_pids: set[int] = set()
    norm_by_pid: dict[int, str] = {}
    no_cmdline_ide: list[tuple[int, int, str, str]] = []
    children_by_ppid: dict[int, list[int]] = {}
    idx_by_pid: dict[int, int] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(handle, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            if pid > 0 and pid != own_pid:
                alive_pids.add(pid)
                ppid, exe = int(entry.th32ParentProcessID), str(entry.szExeFile)
                norm = normalize_exe_name(exe)
                norm_by_pid[pid] = norm
                cpu_pct, args = 0.0, exe
                is_candidate = (
                    candidate_exes is None
                    or norm in candidate_exes
                    or ("language_server" in candidate_exes and norm.startswith("language_server"))
                    or ("-" in norm and any(norm.startswith(pat + "-") for pat in candidate_exes))
                )
                if is_candidate:
                    with _WIN_CMDLINE_LOCK:
                        skipped_entry = _WIN_SKIPPED_PIDS.get(pid)
                        already_skipped = (
                            skipped_entry is not None
                            and skipped_entry[0] == ppid
                            and skipped_entry[1] == norm
                            and (now_mono - skipped_entry[2]) < _WIN_SKIPPED_TTL_SECONDS
                        )
                    if already_skipped:
                        assert skipped_entry is not None
                        if skipped_entry[3]:
                            skipped_pids.add(pid)
                            args = f"{exe} --type=helper"
                    else:
                        cpu_pct, cmdline, skipped_non_agent = _read_windows_process_details(
                            kernel32, ntdll, pid, fetch_cmdline=True, now_mono=now_mono,
                            sample_cpu=sample_cpu, skip_non_agent=True, norm_exe=norm, non_agent_markers=cmdline_markers,
                        )
                        if skipped_non_agent:
                            is_helper = _is_electron_helper_cmdline(cmdline) or norm in _WIN_IDE_HOST_EXES
                            if is_helper:
                                skipped_pids.add(pid)
                                args = cmdline if cmdline else f"{exe} --type=helper"
                                with _WIN_CMDLINE_LOCK:
                                    if len(_WIN_SKIPPED_PIDS) >= _MAX_WIN_NON_AGENT_CACHE and pid not in _WIN_SKIPPED_PIDS:
                                        _WIN_SKIPPED_PIDS.pop(next(iter(_WIN_SKIPPED_PIDS)), None)
                                    _WIN_SKIPPED_PIDS[pid] = (ppid, norm, now_mono, True)
                        else:
                            if cmdline:
                                args = cmdline
                            elif norm in _WIN_IDE_HOST_EXES:
                                no_cmdline_ide.append((pid, ppid, exe, norm))
                            if cmdline_markers is None or _matches_cmdline_markers(norm, cmdline, cmdline_markers):
                                candidate_pids.add(pid)
                idx_by_pid[pid] = len(samples)
                children_by_ppid.setdefault(ppid, []).append(pid)
                samples.append(ProcessSample(pid=pid, ppid=ppid, cpu_percent=cpu_pct, comm=exe, args=args))
            ok = kernel32.Process32NextW(handle, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(handle)

    for pid, ppid, exe, norm in no_cmdline_ide:
        if norm_by_pid.get(ppid) == norm:
            samples[idx_by_pid[pid]] = replace(samples[idx_by_pid[pid]], args=f"{exe} --type=helper")
            candidate_pids.discard(pid)
            skipped_pids.add(pid)

    with _WIN_CMDLINE_LOCK:
        skipped_pids.update(pid for pid, ent in _WIN_SKIPPED_PIDS.items() if ent[3])
    bfs_roots = [
        pid for pid in candidate_pids
        if norm_by_pid.get(pid, "") not in _WIN_IDE_HOST_EXES
        and not norm_by_pid.get(pid, "").startswith("language_server")
    ]
    if sample_cpu and candidate_exes is not None and bfs_roots:
        descendant_pids: list[int] = []
        visited = set(candidate_pids) | skipped_pids
        queue: list[tuple[int, int]] = [(pid, 0) for pid in bfs_roots]
        while queue:
            cur_pid, depth = queue.pop()
            if depth >= 6:
                continue
            for child_pid in children_by_ppid.get(cur_pid, ()):
                if child_pid in visited:
                    continue
                visited.add(child_pid)
                descendant_pids.append(child_pid)
                queue.append((child_pid, depth + 1))
        for desc_pid in descendant_pids:
            desc_cpu, _, _ = _read_windows_process_details(kernel32, ntdll, desc_pid, fetch_cmdline=False, now_mono=now_mono, sample_cpu=True)
            idx = idx_by_pid.get(desc_pid)
            if idx is not None:
                samples[idx] = replace(samples[idx], cpu_percent=desc_cpu)

    if sample_cpu:
        _WINDOWS_CPU_ESTIMATOR.prune(alive_pids)
    _prune_windows_cmdline_cache(alive_pids, now_mono=now_mono)
    return samples


def windows_process_parent_map() -> dict[int, tuple[int, str]] | None:
    """Return ``{pid: (ppid, exe_lower)}`` on Windows via Toolhelp32 (<1ms, zero subprocess)."""
    if sys.platform != "win32":
        return None

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE = wintypes.HANDLE(-1).value
    try:
        kernel32, _ntdll = _get_win32_process_apis()
        handle = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    except (AttributeError, OSError) as exc:
        logger.debug("windows_process_parent_map init failed: %s", exc)
        return None
    if not handle or handle == INVALID_HANDLE:
        logger.debug("windows_process_parent_map snapshot failed")
        return None

    parent_map: dict[int, tuple[int, str]] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(handle, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            if pid > 0:
                parent_map[pid] = (
                    int(entry.th32ParentProcessID),
                    str(entry.szExeFile).replace("\\", "/").rsplit("/", 1)[-1].lower(),
                )
            ok = kernel32.Process32NextW(handle, ctypes.byref(entry))
    except (AttributeError, OSError) as exc:
        logger.debug("windows_process_parent_map iteration failed: %s", exc)
        return None
    finally:
        kernel32.CloseHandle(handle)
    return parent_map


def read_windows_process_command_lines(pids: Iterable[int]) -> dict[int, str]:
    """Read command lines for specific Windows PIDs without mutating CPU baselines."""
    if sys.platform != "win32":
        return {}
    clean_pids = list(dict.fromkeys(int(p) for p in pids if not isinstance(p, bool) and isinstance(p, int) and p > 0))
    if not clean_pids:
        return {}
    kernel32, ntdll = _get_win32_process_apis()
    result: dict[int, str] = {}
    for pid in clean_pids:
        _, cmdline, _ = _read_windows_process_details(kernel32, ntdll, pid, fetch_cmdline=True, now_mono=0.0, sample_cpu=False)
        if cmdline and cmdline.strip():
            result[pid] = cmdline.strip()
    return result


_LINUX_CPU_LOCK = threading.Lock()
_LINUX_CPU_CACHE: dict[tuple[int, int], tuple[int, float]] = {}


def _get_linux_clk_tck() -> int:
    sysconf = getattr(os, "sysconf", None)
    if callable(sysconf):
        try:
            val = int(sysconf("SC_CLK_TCK"))
            if val > 0:
                return val
        except (OSError, ValueError, TypeError):
            pass
    return 100


def _sample_linux_cpu_percent(pid: int, starttime: int, total_ticks: int, now_mono: float, clk_tck: int) -> float:
    key = (pid, starttime)
    with _LINUX_CPU_LOCK:
        prev = _LINUX_CPU_CACHE.get(key)
        _LINUX_CPU_CACHE[key] = (total_ticks, now_mono)
        if prev is None:
            return 0.0
        prev_ticks, prev_mono = prev
    elapsed = now_mono - prev_mono
    delta_ticks = total_ticks - prev_ticks
    if elapsed <= 0.0 or delta_ticks < 0:
        return 0.0
    return 100.0 * delta_ticks / (clk_tck * elapsed)


def _prune_linux_cpu_cache(active_keys: set[tuple[int, int]]) -> None:
    with _LINUX_CPU_LOCK:
        for key in list(_LINUX_CPU_CACHE):
            if key not in active_keys:
                _LINUX_CPU_CACHE.pop(key, None)


def sample_processes_linux(proc_root: Path | None = None) -> list[ProcessSample] | None:
    """Sample local processes on Linux via ``/proc``."""
    root = proc_root or Path("/proc")
    try:
        if not root.is_dir():
            return None
        with os.scandir(root) as it:
            entries = list(it)
    except OSError:
        return None

    own_pid = os.getpid()
    now_mono = time.monotonic()
    clk_tck = _get_linux_clk_tck()
    active_keys: set[tuple[int, int]] = set()
    samples: list[ProcessSample] = []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid <= 0 or pid == own_pid:
            continue
        ep = Path(entry.path)
        try:
            stat_text = (ep / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lparen = stat_text.find("(")
        rparen = stat_text.rfind(")")
        if lparen == -1 or rparen == -1 or rparen <= lparen:
            continue
        stat_comm = stat_text[lparen + 1 : rparen]
        rest = stat_text[rparen + 1 :].split()
        if len(rest) < 2:
            continue
        try:
            ppid = int(rest[1])
        except ValueError:
            continue
        cpu_percent = 0.0
        if len(rest) > 19:
            try:
                utime = int(rest[11])
                stime = int(rest[12])
                starttime = int(rest[19])
            except ValueError:
                pass
            else:
                active_keys.add((pid, starttime))
                cpu_percent = _sample_linux_cpu_percent(pid, starttime, utime + stime, now_mono, clk_tck)
        args = ""
        parts: list[str] = []
        try:
            raw_cmd = (ep / "cmdline").read_bytes()
            if raw_cmd:
                parts = [p.decode("utf-8", errors="replace") for p in raw_cmd.split(b"\x00") if p]
                args = " ".join(parts).strip()
        except OSError:
            pass
        comm = parts[0] if parts else stat_comm
        if not args:
            args = stat_comm
        samples.append(ProcessSample(pid=pid, ppid=ppid, cpu_percent=cpu_percent, comm=comm, args=args))
    _prune_linux_cpu_cache(active_keys)
    return samples


def sample_processes(
    platform: str | None = None, *, candidate_exes: frozenset[str] | None = None, cmdline_markers: frozenset[str] | None = None,
) -> list[ProcessSample] | None:
    target = platform or sys.platform
    if target == "darwin":
        return sample_processes_macos()
    if target == "win32":
        return sample_processes_windows(candidate_exes=candidate_exes, cmdline_markers=cmdline_markers)
    if target.startswith("linux"):
        return sample_processes_linux()
    return []
