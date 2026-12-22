"""Cross-platform local process scanner and smoothed activity tracker for AI agents.

Uses stdlib only:
- macOS: ``ps -eo pid=,ppid=,pcpu=,comm=,args=`` with a 1.5s timeout.
- Windows: Win32 ``CreateToolhelp32Snapshot`` / ``Process32FirstW`` via ctypes
  (zero console flash, millisecond latency).
"""
from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from ..core.process_utils import WINDOWS_CPU_ESTIMATOR as _WINDOWS_CPU_ESTIMATOR  # noqa: F401
from ..core.process_utils import (
    ProcessSample,
    parse_ps_output,  # noqa: F401
    read_windows_process_command_lines,  # noqa: F401
)
from ..core.process_utils import WindowsCpuEstimator as _WindowsCpuEstimator  # noqa: F401
from ..core.process_utils import normalize_exe_name as _normalize_exe_name
from ..core.process_utils import sample_processes as _raw_sample_processes
from ..core.process_utils import sample_processes_windows as _raw_sample_processes_windows
from ..core.process_utils import split_cmdline_tokens as _split_cmdline_tokens
from .models import (
    AGENT_CATALOG_BY_ID,
    AgentCatalogEntry,
    AgentPreferences,
    AgentSession,
    CustomAgentSpec,
)

logger = logging.getLogger(__name__)

_INTERPRETER_NAMES = frozenset(("node", "nodejs", "bun", "deno", "python", "python3", "uv", "npx", "pnpm"))
_CANDIDATE_WIN_EXES: frozenset[str] = frozenset(
    {name for entry in AGENT_CATALOG_BY_ID.values() for name in entry.process_names}
    | set(_INTERPRETER_NAMES)
    | {"cmd"}
)
_CANDIDATE_CMDLINE_MARKERS: frozenset[str] = frozenset(
    token.lower().replace("\\", "/")
    for entry in AGENT_CATALOG_BY_ID.values()
    for token in (*entry.process_names, *entry.arg_markers)
    if token
)


def candidate_exes_for(prefs: AgentPreferences | None = None) -> frozenset[str]:
    """Return Windows candidate executable names scoped to enabled + custom agents."""
    if prefs is None:
        return _CANDIDATE_WIN_EXES
    exes: set[str] = set()
    needs_interpreters = False
    for aid in prefs.enabled_agents:
        entry = AGENT_CATALOG_BY_ID.get(aid)
        if entry is None:
            continue
        exes.update(entry.process_names)
        if aid == "hermes":
            exes.add("cmd")
        if not entry.is_ide_host:
            needs_interpreters = True
    if prefs.custom_agents:
        needs_interpreters = True
        for spec in prefs.custom_agents:
            pat = (spec.pattern or "").strip().lower()
            if not pat:
                continue
            tokens = _split_cmdline_tokens(pat)
            first_tok = tokens[0] if tokens else ""
            norm = _normalize_exe_name(first_tok)
            if norm:
                exes.add(norm)
    if needs_interpreters:
        exes.update(_INTERPRETER_NAMES)
    return frozenset(exes)


def candidate_markers_for(prefs: AgentPreferences | None = None) -> frozenset[str]:
    """Return lowercase command-line markers scoped to enabled + custom agents."""
    if prefs is None:
        return _CANDIDATE_CMDLINE_MARKERS
    markers: set[str] = set()
    for aid in prefs.enabled_agents:
        entry = AGENT_CATALOG_BY_ID.get(aid)
        if entry is None:
            continue
        for token in (*entry.process_names, *entry.arg_markers):
            if token:
                markers.add(token.lower().replace("\\", "/"))
    for spec in prefs.custom_agents:
        m = (spec.pattern or "").strip().strip("\"'").lower().replace("\\", "/").removesuffix(".exe")
        if m:
            markers.add(m)
    return frozenset(markers)


def sample_processes_windows(
    candidate_exes: frozenset[str] | None = None,
    *,
    cmdline_markers: frozenset[str] | None = None,
) -> list[ProcessSample] | None:
    return _raw_sample_processes_windows(
        candidate_exes=candidate_exes if candidate_exes is not None else _CANDIDATE_WIN_EXES,
        cmdline_markers=cmdline_markers if cmdline_markers is not None else _CANDIDATE_CMDLINE_MARKERS,
    )


def sample_processes(
    platform: str | None = None,
    *,
    candidate_exes: frozenset[str] | None = None,
    cmdline_markers: frozenset[str] | None = None,
) -> list[ProcessSample] | None:
    return _raw_sample_processes(
        platform,
        candidate_exes=candidate_exes if candidate_exes is not None else _CANDIDATE_WIN_EXES,
        cmdline_markers=cmdline_markers if cmdline_markers is not None else _CANDIDATE_CMDLINE_MARKERS,
    )
_IGNORED_BINARIES = frozenset((
    "rg", "grep", "egrep", "fgrep", "ps", "top", "htop", "pgrep", "pkill",
    "git", "vim", "nvim", "vi", "nano", "less", "more", "cat", "tail", "head",
    "sed", "awk", "find", "ls", "zsh", "bash", "sh", "fish", "tmux", "screen",
    "tokenplanmonitor", "token-plan-monitor", "token_plan_monitor",
))


_SELF_PROCESS_NAMES = ("token_plan_monitor", "token-plan-monitor", "tokenplanmonitor")


def _has_self_tag(token: str) -> bool:
    return any(tag in token for tag in _SELF_PROCESS_NAMES)


def _is_self_process(exe: str, args_lower: str, tokens: list[str] | None = None) -> bool:
    if _has_self_tag(exe):
        return True
    if "token" not in args_lower:
        return False
    toks = _split_cmdline_tokens(args_lower) if tokens is None else tokens
    if not toks:
        return False
    first_tok, rest_tokens = toks[0], toks[1:]
    if exe in _INTERPRETER_NAMES and _normalize_exe_name(first_tok) != exe:
        for idx, tok in enumerate(rest_tokens):
            if _has_self_tag(tok) or _has_self_tag(_normalize_exe_name(tok)):
                return True
            if _normalize_exe_name(tok) == exe:
                rest_tokens = rest_tokens[idx + 1 :]
                break
            if tok.startswith("-"):
                break
    if _has_self_tag(first_tok) or _has_self_tag(_normalize_exe_name(first_tok)):
        return True
    if exe in _INTERPRETER_NAMES:
        i = 0
        while i < len(rest_tokens):
            tok = rest_tokens[i]
            if tok == "-m":
                if i + 1 < len(rest_tokens):
                    mod = rest_tokens[i + 1]
                    return _has_self_tag(mod) or _has_self_tag(_normalize_exe_name(mod))
                return False
            if tok.startswith("-m") and len(tok) > 2:
                mod = tok[2:]
                return _has_self_tag(mod) or _has_self_tag(_normalize_exe_name(mod))
            if tok.startswith("-"):
                i += 1
                continue
            return _has_self_tag(tok) or _has_self_tag(_normalize_exe_name(tok))
    return False


_CODEX_DAEMON_SUBCOMMANDS = frozenset(("app-server", "exec-server", "mcp-server", "mcp"))
_CODEX_VALUE_FLAGS = frozenset((
    "-c", "--config", "-m", "--model", "-p", "--profile",
    "--cd", "-i", "--image", "-s", "--sandbox", "-a", "--ask-for-approval",
))
_SCRIPT_EXTS = (".js", ".mjs", ".cjs", ".ts", ".py")


def _strip_script_ext(name: str) -> str:
    for ext in _SCRIPT_EXTS:
        if name.endswith(ext):
            return name[: -len(ext)]
    return name


def _is_daemon_subcommand(
    args_lower: str, subcommands: frozenset[str],
    value_flags: frozenset[str] = frozenset(), tokens: list[str] | None = None,
) -> bool:
    toks = _split_cmdline_tokens(args_lower) if tokens is None else tokens
    if not toks:
        return False
    i = 1
    first_exe = _normalize_exe_name(toks[0])
    if first_exe in _INTERPRETER_NAMES:
        consumed_entry = False
        while i < len(toks) and toks[i].startswith("-"):
            if toks[i] in ("-c", "-m"):
                i += 2
                consumed_entry = True
                break
            i += 1
        if not consumed_entry:
            i += 1
    elif first_exe == "cmd":
        while i < len(toks) and toks[i].startswith("/"):
            i += 1
        i += 1
    while i < len(toks):
        tok = toks[i]
        if tok in value_flags:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok in subcommands
    return False


def _is_codex_daemon(args_lower: str, tokens: list[str] | None = None) -> bool:
    return _is_daemon_subcommand(args_lower, _CODEX_DAEMON_SUBCOMMANDS, _CODEX_VALUE_FLAGS, tokens=tokens)


def _is_gateway_daemon(args_lower: str, tokens: list[str] | None = None) -> bool:
    return _is_daemon_subcommand(args_lower, frozenset(("gateway",)), tokens=tokens)


def _is_hermes_acp_wrapper(exe: str, args_lower: str, tokens: list[str] | None = None) -> bool:
    """Match ``cmd.exe /c hermes.cmd acp`` and ``python.exe -I -c ... acp`` for Hermes."""
    if exe not in ("cmd", "python", "python3"):
        return False
    if "hermes" not in args_lower:
        return False
    toks = _split_cmdline_tokens(args_lower) if tokens is None else tokens
    if _is_gateway_daemon(args_lower, tokens=toks):
        return False
    if exe == "cmd":
        return any(
            _normalize_exe_name(t).removesuffix(".cmd").removesuffix(".bat") in ("hermes", "hermes-acp", "hermes-agent")
            for t in toks[1:]
        ) and any(t == "acp" for t in toks[1:])
    has_acp = any(t == "acp" for t in toks[1:])
    has_hermes = "hermes_cli" in args_lower or "hermes_acp" in args_lower or "hermes-acp" in args_lower
    return has_hermes or has_acp


def _is_language_server(exe: str) -> bool:
    return exe == "language_server" or exe.startswith("language_server_")


_ORCA_PATH_MARKERS = ("/orca/agy-sessions/", "/orca/codex-runtime-home/", "/orca/workspaces/", "/.orca/")


def _is_antigravity_acp(exe: str, args_lower: str) -> bool:
    if exe not in ("agy", "antigravity"):
        return False
    norm = args_lower.replace("\\", "/")
    if "/orca/agy-sessions/" in norm:
        return True
    tokens = _split_cmdline_tokens(norm)
    return any(tok == "acp" for tok in tokens[1:])


def _detect_host_app(
    pid: int,
    args_lower: str,
    sample_by_pid: dict[int, ProcessSample],
) -> str:
    norm = args_lower.replace("\\", "/")
    if any(marker in norm for marker in _ORCA_PATH_MARKERS):
        return "orca"
    cur = sample_by_pid.get(pid)
    cur_ppid = cur.ppid if cur is not None else 0
    visited = {pid}
    while cur_ppid > 1 and cur_ppid not in visited:
        visited.add(cur_ppid)
        parent = sample_by_pid.get(cur_ppid)
        if parent is None:
            break
        p_exe = _normalize_exe_name(parent.comm)
        if p_exe == "orca" or parent.comm.strip().lower().startswith("orca helper"):
            return "orca"
        cur_ppid = parent.ppid
    return ""


_IDE_EXCLUDED_TYPES = (
    "--type=gpu-process", "--type=renderer", "--type=crashpad-handler",
    "--type=zygote", "--type=ppapi", "--type=broker",
)
_IDE_WORKER_MARKERS = (
    "--type=extensionhost", "--type=extension-host", "extensionhost",
    "extension-host", "ai-worker", "cursor-agent", "node.mojom.nodeservice",
)

_IDE_WORKER_SPECS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "cursor": (("cursor",), ("cursor",)),
    "trae": (("trae", "trae cn"), ("trae",)),
    "qoder": (("qoder", "qoder cn"), ("qoder",)),
    "windsurf": (("windsurf",), ("windsurf", "codeium")),
    "kiro": (("kiro",), ("kiro",)),
}
_TRAE_CLI_NAMES = frozenset(("traex", "traex-code-mode-host", "trae-cli", "traecli", "trae-agent"))
_QODER_CLI_NAMES = frozenset(("qodercli", "qoderclicn"))
_QODER_CLI_PREFIXES = ("qodercli-", "qoderclicn-")
_KIRO_CLI_NAMES = frozenset(("kiro-cli",))


def _is_qoder_cli_name(name: str) -> bool:
    return name in _QODER_CLI_NAMES or name.startswith(_QODER_CLI_PREFIXES)


def _is_ide_cli_variant(
    agent_id: str, exe: str, args_lower: str,
    interp_tokens: tuple[tuple[str, str, str], ...] | None = None,
) -> bool:
    """Return True when a hybrid IDE/CLI agent is running as a standalone CLI binary."""
    if agent_id not in ("trae", "qoder", "kiro"):
        return False
    if (agent_id == "trae" and exe in _TRAE_CLI_NAMES) or (agent_id == "qoder" and _is_qoder_cli_name(exe)) or (
        agent_id == "kiro" and exe in _KIRO_CLI_NAMES
    ):
        return True
    if exe not in _INTERPRETER_NAMES:
        return False
    parsed = interp_tokens if interp_tokens is not None else _parse_interp_tokens(_split_cmdline_tokens(args_lower))
    for tok_norm, _base, stripped in parsed:
        if (agent_id == "trae" and stripped in _TRAE_CLI_NAMES) or (
            agent_id == "qoder" and (_is_qoder_cli_name(stripped) or "@qoder/" in tok_norm)
        ) or (agent_id == "kiro" and stripped in _KIRO_CLI_NAMES):
            return True
    return False


def _is_ide_worker(agent_id: str, exe: str, args_lower: str) -> bool:
    """Match Electron IDE extension-host / AI worker child processes, excluding GPU/renderer/crashpad."""
    spec = _IDE_WORKER_SPECS.get(agent_id)
    if spec is None:
        return False
    if "crashpad" in exe or "shipit" in exe or "gpu" in exe or "renderer" in exe:
        return False
    if any(excluded in args_lower for excluded in _IDE_EXCLUDED_TYPES):
        return False
    ide_exes, brand_tokens = spec
    if "helper" in exe:
        return any(tok in exe for tok in brand_tokens) and "(plugin)" in exe
    if exe in ide_exes:
        if "--type=" not in args_lower:
            return False
        return any(marker in args_lower for marker in _IDE_WORKER_MARKERS)
    if exe in _INTERPRETER_NAMES:
        return (
            any(tok in args_lower for tok in brand_tokens)
            and any(marker in args_lower for marker in _IDE_WORKER_MARKERS)
        )
    return False


def _is_explicit_subagent_cli(agent_id: str, args_lower: str) -> bool:
    tokens = _split_cmdline_tokens(args_lower)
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


def _parse_interp_tokens(tokens: list[str]) -> tuple[tuple[str, str, str], ...]:
    out: list[tuple[str, str, str]] = []
    for tok in tokens[1:]:
        if tok.startswith("-"):
            continue
        tok_norm = tok.replace("\\", "/")
        tok_base = _normalize_exe_name(tok_norm)
        out.append((tok_norm, tok_base, _strip_script_ext(tok_base)))
        if len(out) >= 5:
            break
    return tuple(out)


def _match_candidates_for(
    enabled_entries: Iterable[AgentCatalogEntry], custom_specs: Iterable[CustomAgentSpec],
) -> tuple[frozenset[str], tuple[str, ...]]:
    exes: set[str] = set(_INTERPRETER_NAMES) | {"cmd"} | _TRAE_CLI_NAMES | _QODER_CLI_NAMES | _KIRO_CLI_NAMES
    for entry in enabled_entries:
        exes.update(entry.process_names)
        exes.add(entry.agent_id)
    custom_prefixes: list[str] = []
    for spec in custom_specs:
        pat = (spec.pattern or "").strip().strip("\"'").lower().replace("\\", "/").removesuffix(".exe")
        if pat:
            exes.add(pat)
            custom_prefixes.append(pat + "-")
    return frozenset(exes), tuple(custom_prefixes)


def _match_entry(
    sample: ProcessSample, exe: str, args_lower: str, entry: AgentCatalogEntry, *,
    tokens: list[str] | None = None, interp_tokens: tuple[tuple[str, str, str], ...] | None = None,
    is_gateway: bool | None = None, is_codex_d: bool | None = None,
) -> bool:
    if entry.agent_id in _IDE_WORKER_SPECS and _is_ide_worker(entry.agent_id, exe, args_lower):
        return True
    if "helper" in exe or "crashpad" in exe or "shipit" in exe:
        return False
    if _is_language_server(exe):
        if entry.agent_id == "antigravity":
            return "antigravity" in args_lower or "agy" in args_lower
        if entry.agent_id == "windsurf":
            return "windsurf" in args_lower or "codeium" in args_lower
        return False
    if entry.agent_id == "qoder" and _is_qoder_cli_name(exe):
        return True
    if entry.agent_id == "hermes" and _is_hermes_acp_wrapper(exe, args_lower, tokens=tokens):
        return True
    if exe in entry.process_names:
        if entry.agent_id == "codex" and (is_codex_d if is_codex_d is not None else _is_codex_daemon(args_lower, tokens=tokens)):
            return False
        if entry.agent_id in ("hermes", "openclaw") and (is_gateway if is_gateway is not None else _is_gateway_daemon(args_lower, tokens=tokens)):
            return False
        if entry.is_ide_host and not _is_ide_cli_variant(entry.agent_id, exe, args_lower, interp_tokens=interp_tokens) and "--type=" in args_lower:
            return False
        return True
    if exe in _INTERPRETER_NAMES:
        if entry.agent_id in ("hermes", "openclaw") and (is_gateway if is_gateway is not None else _is_gateway_daemon(args_lower, tokens=tokens)):
            return False
        parsed = interp_tokens if interp_tokens is not None else _parse_interp_tokens(_split_cmdline_tokens(args_lower) if tokens is None else tokens)
        for tok_norm, token_base, stripped_base in parsed:
            if token_base in entry.process_names or stripped_base in entry.process_names or (
                entry.agent_id == "qoder" and _is_qoder_cli_name(stripped_base)
            ):
                return not (entry.agent_id == "codex" and (is_codex_d if is_codex_d is not None else _is_codex_daemon(args_lower, tokens=tokens)))
            for marker in entry.arg_markers:
                m_norm = marker.replace("\\", "/")
                if tok_norm == m_norm or tok_norm.endswith(m_norm) or (m_norm in tok_norm if m_norm.endswith("/") else f"{m_norm}/" in tok_norm):
                    return not (entry.agent_id == "codex" and (is_codex_d if is_codex_d is not None else _is_codex_daemon(args_lower, tokens=tokens)))
    if entry.is_ide_host and "--type=" not in args_lower and (exe == entry.agent_id or exe in entry.process_names):
        if any(marker.replace("\\", "/") in args_lower.replace("\\", "/") for marker in entry.arg_markers if ".app" in marker):
            return True
    return False


def match_process(
    sample: ProcessSample, enabled_entries: Iterable[AgentCatalogEntry], custom_specs: Iterable[CustomAgentSpec], *,
    _cand_exes: frozenset[str] | None = None, _custom_prefixes: tuple[str, ...] | None = None,
) -> tuple[str, str, float, bool] | None:
    """Return ``(agent_id, label, cpu_threshold, is_ide_host)`` or None."""
    exe = _normalize_exe_name(sample.comm)
    if not exe or exe in _IGNORED_BINARIES:
        return None
    entries_list = enabled_entries if isinstance(enabled_entries, (list, tuple)) else list(enabled_entries)
    specs_list = custom_specs if isinstance(custom_specs, (list, tuple)) else list(custom_specs)
    if _cand_exes is None or _custom_prefixes is None:
        _cand_exes, _custom_prefixes = _match_candidates_for(entries_list, specs_list)
    if (
        exe not in _cand_exes
        and not exe.startswith("language_server_")
        and not exe.startswith(_QODER_CLI_PREFIXES)
        and not ("helper" in exe and "(plugin)" in exe)
        and not (_custom_prefixes and "-" in exe and any(exe.startswith(p) for p in _custom_prefixes))
    ):
        return None

    args_lower = (sample.args or sample.comm).lower()
    is_interp = exe in _INTERPRETER_NAMES
    tokens: list[str] | None = _split_cmdline_tokens(args_lower) if (is_interp or exe == "cmd") else None
    if _is_self_process(exe, args_lower, tokens=tokens):
        return None
    interp_tokens = _parse_interp_tokens(tokens) if (is_interp and tokens is not None) else None
    is_gateway: bool | None = _is_gateway_daemon(args_lower, tokens=tokens) if (is_interp and "gateway" in args_lower) else (False if is_interp else None)
    is_codex_d: bool | None = _is_codex_daemon(args_lower, tokens=tokens) if (is_interp and any(s in args_lower for s in _CODEX_DAEMON_SUBCOMMANDS)) else (False if is_interp else None)

    for entry in entries_list:
        if _match_entry(
            sample, exe, args_lower, entry,
            tokens=tokens, interp_tokens=interp_tokens, is_gateway=is_gateway, is_codex_d=is_codex_d,
        ):
            if entry.agent_id == "antigravity" and _is_antigravity_acp(exe, args_lower):
                return entry.agent_id, entry.label, 3.5, False
            if _is_ide_cli_variant(entry.agent_id, exe, args_lower, interp_tokens=interp_tokens):
                return entry.agent_id, entry.label, 3.5, False
            threshold = 4.0 if (
                (entry.agent_id in ("antigravity", "windsurf") and _is_language_server(exe))
                or (entry.agent_id in _IDE_WORKER_SPECS and _is_ide_worker(entry.agent_id, exe, args_lower))
            ) else entry.cpu_active_threshold
            return entry.agent_id, entry.label, threshold, entry.is_ide_host

    for spec in specs_list:
        pat = (spec.pattern or "").strip().strip("\"'").lower().replace("\\", "/").removesuffix(".exe")
        if not pat:
            continue
        if exe == pat or exe.startswith(pat + "-"):
            return spec.agent_id, spec.label, 3.5, False
        if is_interp and interp_tokens:
            for tok_norm, token_base, stripped_base in interp_tokens:
                if token_base == pat or stripped_base == pat or token_base.startswith(pat + "-") or (
                    "/" in pat and (tok_norm == pat or tok_norm.endswith(f"/{pat}") or f"/{pat}/" in tok_norm)
                ):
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
        cand_exes, custom_prefixes = _match_candidates_for(enabled_entries, prefs.custom_agents)
        for sample in sample_list:
            children_by_ppid.setdefault(sample.ppid, []).append(sample)
            matched = match_process(
                sample, enabled_entries, prefs.custom_agents,
                _cand_exes=cand_exes, _custom_prefixes=custom_prefixes,
            )
            if matched is not None:
                matched_by_pid[sample.pid] = (sample, *matched)

        # Match python -I -c ... acp spawned directly by cmd.exe /c hermes.cmd acp, and drop the cmd wrapper.
        hermes_entry = AGENT_CATALOG_BY_ID.get("hermes")
        if hermes_entry is not None and hermes_entry in enabled_entries:
            for pid, (sample, aid, label, threshold, _) in list(matched_by_pid.items()):
                if aid != "hermes" or _normalize_exe_name(sample.comm) != "cmd":
                    continue
                for child in children_by_ppid.get(pid, ()):
                    c_exe = _normalize_exe_name(child.comm)
                    c_args = (child.args or child.comm).lower()
                    if c_exe in ("python", "python3") and "acp" in _split_cmdline_tokens(c_args) and not _is_gateway_daemon(c_args):
                        matched_by_pid[child.pid] = (child, aid, label, threshold, False)
                        matched_by_pid.pop(pid, None)
                        break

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
            visited_ancestors = {pid}
            while cur_ppid > 1 and cur_ppid not in visited_ancestors:
                visited_ancestors.add(cur_ppid)
                ancestor = matched_by_pid.get(cur_ppid)
                if ancestor is not None and ancestor[1] == agent_id:
                    anc_sample = ancestor[0]
                    anc_args = (anc_sample.args or anc_sample.comm).lower()
                    # Wrapper parent (npx/node/bun) launching the exact same subagent CLI should still deduplicate.
                    if is_explicit_sub and not _is_explicit_subagent_cli(agent_id, anc_args):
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

            host_app = _detect_host_app(pid, (sample.args or sample.comm).lower(), sample_by_pid)
            if is_sub:
                session_key = f"proc:{agent_id}:pid:{parent_pid}:sub:{pid}"
                candidate = AgentSession(
                    agent_id=agent_id, label=label, phase="running", source="process_active",
                    session_key=session_key, detail="子进程活跃", updated_at=now, pid=pid,
                    is_subagent=True, parent_session_id=f"pid:{parent_pid}",
                    subagent_id=f"pid:{pid}", subagent_type="CLI", host_app=host_app,
                )
            else:
                session_key = f"proc:{agent_id}" if is_ide_host else f"proc:{agent_id}:{pid}"
                candidate = AgentSession(
                    agent_id=agent_id, label=label, phase="running", source="process_active",
                    session_key=session_key, detail="进程活跃", updated_at=now, pid=pid, host_app=host_app,
                )
            existing = best_per_agent_key.get(session_key)
            if existing is None or state.ema_cpu > existing[1]:
                best_per_agent_key[session_key] = (candidate, state.ema_cpu)

        for stale_pid in list(self._pids):
            if stale_pid not in seen_matched_pids:
                del self._pids[stale_pid]

        return [pair[0] for pair in best_per_agent_key.values()], alive_pids
