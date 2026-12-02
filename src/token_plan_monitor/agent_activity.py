"""Pure domain models, preferences, state fusion, and notification rules for AI agents.

This module is platform-agnostic and side-effect-free so both macOS AppKit and
Windows Tk shells share identical agent catalogs, hysteresis, and notification
cooldown behavior.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Iterable

logger = logging.getLogger(__name__)

AGENT_PHASES = ("waiting_approval", "running", "completed", "idle")
PHASE_PRIORITY = {
    "waiting_approval": 0,
    "running": 1,
    "completed": 2,
    "idle": 3,
}
ACTIVE_PHASES = frozenset(("waiting_approval", "running", "completed"))

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE = re.compile(r"\s+")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
_SAFE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+\- ]{0,39}$")


@dataclass(frozen=True)
class AgentCatalogEntry:
    """Built-in descriptor for a supported local AI coding agent."""

    agent_id: str
    label: str
    short_label: str
    sf_symbol: str
    default_enabled: bool = False
    supports_claude_hook: bool = False
    process_names: tuple[str, ...] = ()
    arg_markers: tuple[str, ...] = ()
    cpu_active_threshold: float = 3.5
    is_ide_host: bool = False


AGENT_CATALOG: tuple[AgentCatalogEntry, ...] = (
    AgentCatalogEntry(
        agent_id="claude_code",
        label="Claude Code",
        short_label="Claude",
        sf_symbol="terminal.fill",
        default_enabled=True,
        supports_claude_hook=True,
        process_names=("claude", "claude-code"),
        arg_markers=("@anthropic-ai/claude-code", "/.bin/claude", "/claude.js", "/claude.mjs", "/claude.cjs", "\\claude.exe"),
        cpu_active_threshold=3.5,
        is_ide_host=False,
    ),
    AgentCatalogEntry(
        agent_id="codex",
        label="Codex",
        short_label="Codex",
        sf_symbol="chevron.left.forwardslash.chevron.right",
        default_enabled=True,
        supports_claude_hook=False,
        process_names=("codex",),
        arg_markers=("@openai/codex", "/.bin/codex", "/codex.js", "/codex.mjs", "/codex.cjs", "\\codex.exe"),
        cpu_active_threshold=3.5,
        is_ide_host=False,
    ),
    AgentCatalogEntry(
        agent_id="antigravity",
        label="Antigravity",
        short_label="Antigravity",
        sf_symbol="sparkles",
        default_enabled=True,
        supports_claude_hook=False,
        process_names=(
            "antigravity",
            "agy",
            "language_server",
            "language_server_macos_arm",
            "language_server_macos_x64",
            "language_server_windows_x64",
        ),
        arg_markers=("antigravity.app", "antigravity", "agy"),
        cpu_active_threshold=12.0,
        is_ide_host=True,
    ),
    AgentCatalogEntry(
        agent_id="cursor",
        label="Cursor",
        short_label="Cursor",
        sf_symbol="cursorarrow.rays",
        default_enabled=False,
        supports_claude_hook=False,
        process_names=("cursor", "cursor-agent"),
        arg_markers=("cursor.app", "cursor-agent"),
        cpu_active_threshold=12.0,
        is_ide_host=True,
    ),
    AgentCatalogEntry(
        agent_id="opencode",
        label="OpenCode",
        short_label="OpenCode",
        sf_symbol="command",
        default_enabled=False,
        supports_claude_hook=False,
        process_names=("opencode",),
        arg_markers=("@opencode-ai/", "/.bin/opencode", "/opencode.js", "/opencode.mjs"),
        cpu_active_threshold=3.5,
        is_ide_host=False,
    ),
    AgentCatalogEntry(
        agent_id="gemini_cli",
        label="Gemini CLI",
        short_label="Gemini",
        sf_symbol="wand.and.stars",
        default_enabled=False,
        supports_claude_hook=False,
        process_names=("gemini",),
        arg_markers=("@google/gemini-cli", "/.bin/gemini", "/gemini.js", "/gemini.mjs"),
        cpu_active_threshold=3.5,
        is_ide_host=False,
    ),
)

AGENT_CATALOG_BY_ID: dict[str, AgentCatalogEntry] = {
    entry.agent_id: entry for entry in AGENT_CATALOG
}
DEFAULT_ENABLED_AGENTS: tuple[str, ...] = tuple(
    entry.agent_id for entry in AGENT_CATALOG if entry.default_enabled
)


def sanitize_detail(text: Any, *, max_length: int = 60) -> str:
    """Strip control characters, collapse whitespace, and bound detail text."""
    if not isinstance(text, str):
        return ""
    cleaned = _CONTROL_CHARS.sub(" ", text)
    cleaned = _WHITESPACE.sub(" ", cleaned).strip()
    if len(cleaned) > max_length:
        return cleaned[: max(1, max_length - 1)].rstrip() + "…"
    return cleaned


def catalog_entry_for(agent_id: str) -> AgentCatalogEntry | None:
    return AGENT_CATALOG_BY_ID.get(agent_id)


def agent_display_label(agent_id: str, *, short: bool = False) -> str:
    entry = AGENT_CATALOG_BY_ID.get(agent_id)
    if entry is not None:
        return entry.short_label if short else entry.label
    if agent_id.startswith("custom:"):
        raw = agent_id.split(":", 1)[1]
        return raw[:14] if short and len(raw) > 14 else raw
    return agent_id


def agent_sf_symbol(agent_id: str) -> str:
    entry = AGENT_CATALOG_BY_ID.get(agent_id)
    return entry.sf_symbol if entry is not None else "cpu"


@dataclass(frozen=True)
class CustomAgentSpec:
    """User-defined process keyword matcher."""

    agent_id: str
    label: str
    pattern: str

    def __post_init__(self) -> None:
        if not isinstance(self.agent_id, str) or not _SAFE_ID.fullmatch(
            self.agent_id.removeprefix("custom:")
        ):
            raise ValueError("自定义 Agent ID 格式无效")
        label = sanitize_detail(self.label, max_length=40)
        pattern = sanitize_detail(self.pattern, max_length=40)
        if not label or not pattern or _SAFE_PATTERN.fullmatch(pattern) is None:
            raise ValueError("自定义 Agent 进程关键字只能包含字母、数字和常见分隔符（长度不超过 40）")
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "pattern", pattern)

    def to_dict(self) -> dict[str, str]:
        return {
            "agent_id": self.agent_id,
            "label": self.label,
            "pattern": self.pattern,
        }

    @classmethod
    def from_dict(cls, value: Any) -> CustomAgentSpec | None:
        if not isinstance(value, dict):
            return None
        try:
            return cls(
                agent_id=str(value.get("agent_id", "")).strip(),
                label=str(value.get("label", "")).strip(),
                pattern=str(value.get("pattern", "")).strip(),
            )
        except ValueError:
            return None


def parse_custom_patterns(text: str) -> tuple[CustomAgentSpec, ...]:
    """Parse comma-separated process keywords into validated ``CustomAgentSpec``s."""
    raw = (text or "").strip()
    if not raw:
        return ()
    specs: list[CustomAgentSpec] = []
    seen: set[str] = set()
    for part in re.split(r"[,，\n]+", raw):
        token = part.strip()
        if not token:
            continue
        if len(token) > 40 or _SAFE_PATTERN.fullmatch(token) is None:
            raise ValueError(
                f"自定义进程关键字 {token!r} 无效：仅支持字母、数字、点、横线和下划线（不超过 40 字符）"
            )
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", token.lower()).strip("-") or "custom"
        slug = slug[:32]
        if slug in seen:
            continue
        seen.add(slug)
        specs.append(
            CustomAgentSpec(
                agent_id=f"custom:{slug}",
                label=token,
                pattern=token.lower(),
            )
        )
    return tuple(specs)


def format_custom_patterns(specs: Iterable[CustomAgentSpec]) -> str:
    return ", ".join(spec.label for spec in specs)


def _clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(minimum, min(maximum, value))


def _coord_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        return None
    if abs(value) > 1_000_000:
        return None
    return value


@dataclass(frozen=True)
class AgentPreferences:
    """User preferences for local AI agent activity monitoring."""

    enabled: bool = True
    show_on_card: bool = True
    show_floating_island: bool = True
    island_show_idle: bool = False
    island_x: int | None = None
    island_y: int | None = None
    notify_on_complete: bool = True
    notify_on_subagent_complete: bool = False
    notify_on_approval: bool = True
    notify_cooldown_seconds: int = 30
    enabled_agents: tuple[str, ...] = DEFAULT_ENABLED_AGENTS
    custom_agents: tuple[CustomAgentSpec, ...] = ()

    def __post_init__(self) -> None:
        for flag_name in (
            "enabled",
            "show_on_card",
            "show_floating_island",
            "island_show_idle",
            "notify_on_complete",
            "notify_on_subagent_complete",
            "notify_on_approval",
        ):
            if type(getattr(self, flag_name)) is not bool:
                raise ValueError(f"{flag_name} must be a boolean")
        cooldown = _clamp_int(self.notify_cooldown_seconds, -1, 5, 600)
        if cooldown < 0:
            raise ValueError("notify_cooldown_seconds must be an integer")
        object.__setattr__(self, "notify_cooldown_seconds", cooldown)
        valid_ids = tuple(
            dict.fromkeys(
                agent_id for agent_id in self.enabled_agents if agent_id in AGENT_CATALOG_BY_ID
            )
        )
        object.__setattr__(self, "enabled_agents", valid_ids)
        object.__setattr__(self, "custom_agents", tuple(self.custom_agents))

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "show_on_card": self.show_on_card,
            "show_floating_island": self.show_floating_island,
            "island_show_idle": self.island_show_idle,
            "island_x": self.island_x,
            "island_y": self.island_y,
            "notify_on_complete": self.notify_on_complete,
            "notify_on_subagent_complete": self.notify_on_subagent_complete,
            "notify_on_approval": self.notify_on_approval,
            "notify_cooldown_seconds": self.notify_cooldown_seconds,
            "enabled_agents": list(self.enabled_agents),
            "custom_agents": [spec.to_dict() for spec in self.custom_agents],
        }

    @classmethod
    def from_dict(cls, value: Any) -> AgentPreferences:
        """Defensive field-by-field parser: never raises on corrupt config."""
        if not isinstance(value, dict):
            return cls()

        def flag(key: str, default: bool) -> bool:
            raw = value.get(key, default)
            return raw if type(raw) is bool else default

        raw_agents = value.get("enabled_agents")
        if isinstance(raw_agents, list):
            enabled_agents = tuple(
                dict.fromkeys(
                    item for item in raw_agents
                    if isinstance(item, str) and item in AGENT_CATALOG_BY_ID
                )
            )
        else:
            enabled_agents = DEFAULT_ENABLED_AGENTS

        raw_custom = value.get("custom_agents")
        custom_specs: list[CustomAgentSpec] = []
        if isinstance(raw_custom, list):
            for item in raw_custom:
                parsed = CustomAgentSpec.from_dict(item)
                if parsed is not None:
                    custom_specs.append(parsed)

        return cls(
            enabled=flag("enabled", True),
            show_on_card=flag("show_on_card", True),
            show_floating_island=flag("show_floating_island", True),
            island_show_idle=flag("island_show_idle", False),
            island_x=_coord_or_none(value.get("island_x")),
            island_y=_coord_or_none(value.get("island_y")),
            notify_on_complete=flag("notify_on_complete", True),
            notify_on_subagent_complete=flag("notify_on_subagent_complete", False),
            notify_on_approval=flag("notify_on_approval", True),
            notify_cooldown_seconds=_clamp_int(value.get("notify_cooldown_seconds"), 30, 5, 600),
            enabled_agents=enabled_agents,
            custom_agents=tuple(custom_specs),
        )


@dataclass(frozen=True)
class AgentSession:
    """One detected local AI agent session."""

    agent_id: str
    label: str
    phase: str
    source: str
    session_key: str
    detail: str = ""
    started_at: datetime | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    pid: int | None = None
    is_subagent: bool = False
    parent_session_id: str | None = None
    subagent_id: str | None = None
    subagent_type: str = ""

    def __post_init__(self) -> None:
        if self.phase not in AGENT_PHASES:
            raise ValueError(f"Unknown agent phase: {self.phase}")
        if self.source not in ("hook", "state_file", "session_log", "process_active", "process"):
            raise ValueError(f"Unknown agent source: {self.source}")
        object.__setattr__(self, "label", sanitize_detail(self.label, max_length=40) or self.agent_id)
        object.__setattr__(self, "detail", sanitize_detail(self.detail, max_length=60))
        object.__setattr__(self, "is_subagent", bool(self.is_subagent))
        parent_sid = (
            sanitize_detail(self.parent_session_id, max_length=64) or None
            if self.parent_session_id is not None
            else None
        )
        sub_id = (
            sanitize_detail(self.subagent_id, max_length=64) or None
            if self.subagent_id is not None
            else None
        )
        object.__setattr__(self, "parent_session_id", parent_sid)
        object.__setattr__(self, "subagent_id", sub_id)
        object.__setattr__(self, "subagent_type", sanitize_detail(self.subagent_type, max_length=28))
        updated = self.updated_at.astimezone(UTC) if self.updated_at.tzinfo else self.updated_at.replace(tzinfo=UTC)
        object.__setattr__(self, "updated_at", updated)
        if self.started_at is not None:
            started = self.started_at.astimezone(UTC) if self.started_at.tzinfo else self.started_at.replace(tzinfo=UTC)
            object.__setattr__(self, "started_at", started)


@dataclass(frozen=True)
class AgentActivitySnapshot:
    """Immutable view of currently detected local AI agents."""

    sessions: tuple[AgentSession, ...] = ()
    observed_at: datetime | None = None

    @property
    def main_sessions(self) -> tuple[AgentSession, ...]:
        return tuple(s for s in self.sessions if not s.is_subagent)

    @property
    def subagent_sessions(self) -> tuple[AgentSession, ...]:
        return tuple(s for s in self.sessions if s.is_subagent)

    @property
    def active_main_sessions(self) -> tuple[AgentSession, ...]:
        return tuple(s for s in self.sessions if not s.is_subagent and s.phase in ACTIVE_PHASES)

    @property
    def active_subagent_sessions(self) -> tuple[AgentSession, ...]:
        return tuple(s for s in self.sessions if s.is_subagent and s.phase in ACTIVE_PHASES)

    @property
    def active_sessions(self) -> tuple[AgentSession, ...]:
        return tuple(s for s in self.sessions if s.phase in ACTIVE_PHASES)

    @property
    def waiting_sessions(self) -> tuple[AgentSession, ...]:
        return tuple(s for s in self.sessions if s.phase == "waiting_approval")

    @property
    def running_sessions(self) -> tuple[AgentSession, ...]:
        return tuple(s for s in self.sessions if s.phase == "running")

    @property
    def idle_sessions(self) -> tuple[AgentSession, ...]:
        return tuple(s for s in self.sessions if s.phase == "idle")

    @property
    def has_live_activity(self) -> bool:
        return any(s.phase in ("waiting_approval", "running") for s in self.sessions)

    @property
    def primary_phase(self) -> str:
        if not self.sessions:
            return "none"
        ordered = sorted(self.sessions, key=lambda s: PHASE_PRIORITY.get(s.phase, 99))
        return ordered[0].phase

    @property
    def tray_activity(self) -> str:
        """Compact tray badge state: waiting_approval > running > none."""
        if self.waiting_sessions:
            return "waiting_approval"
        if self.running_sessions:
            return "running"
        return "none"

    def structural_key(self) -> tuple:
        """Identity key ignoring pure observation timestamps so UI avoids redundant redraws."""
        return tuple(
            (
                s.agent_id,
                s.phase,
                s.source,
                s.session_key,
                s.detail,
                s.pid,
                s.is_subagent,
                s.parent_session_id,
                s.subagent_id,
                s.subagent_type,
            )
            for s in self.sessions
        )


@dataclass(frozen=True)
class AgentNotificationEvent:
    """Notification trigger emitted when an agent enters waiting_approval or completed."""

    category: str  # "agent_completed" | "agent_waiting_approval"
    agent_id: str
    label: str
    session_key: str
    detail: str = ""
    is_subagent: bool = False
    subagent_type: str = ""


def _is_enabled(agent_id: str, prefs: AgentPreferences) -> bool:
    if not prefs.enabled:
        return False
    if agent_id in prefs.enabled_agents:
        return True
    return any(spec.agent_id == agent_id for spec in prefs.custom_agents)


def _session_sort_key(session: AgentSession) -> tuple[int, int, float, str, str]:
    return (
        PHASE_PRIORITY.get(session.phase, 99),
        1 if session.is_subagent else 0,
        -session.updated_at.timestamp(),
        session.label.lower(),
        session.session_key,
    )


def _clone_session(
    session: AgentSession,
    *,
    phase: str | None = None,
    source: str | None = None,
    detail: str | None = None,
    started_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> AgentSession:
    return AgentSession(
        agent_id=session.agent_id,
        label=session.label,
        phase=phase if phase is not None else session.phase,
        source=source if source is not None else session.source,
        session_key=session.session_key,
        detail=detail if detail is not None else session.detail,
        started_at=started_at,
        updated_at=updated_at if updated_at is not None else session.updated_at,
        pid=session.pid,
        is_subagent=session.is_subagent,
        parent_session_id=session.parent_session_id,
        subagent_id=session.subagent_id,
        subagent_type=session.subagent_type,
    )


def _merge_hook_sessions(
    hooks: list[AgentSession],
    prev_by_key: dict[str, AgentSession],
) -> dict[str, AgentSession]:
    merged: dict[str, AgentSession] = {}
    for session in hooks:
        prev = prev_by_key.get(session.session_key)
        started_at = session.started_at
        if started_at is None:
            if prev is not None and prev.started_at is not None and prev.phase in ("running", "waiting_approval"):
                started_at = prev.started_at
            elif session.phase in ("running", "waiting_approval"):
                started_at = session.updated_at
        merged[session.session_key] = _clone_session(session, started_at=started_at)
    return merged


def _merge_log_sessions(
    logs: list[AgentSession],
    hook_by_sid: dict[tuple[str, str], AgentSession],
    hook_by_sub_id: dict[tuple[str, str], AgentSession],
    hook_main_working_agents: set[str],
    hook_main_completed_agents: set[str],
    hook_has_default_sid: set[str],
    prev_by_key: dict[str, AgentSession],
    merged: dict[str, AgentSession],
) -> None:
    for session in logs:
        if session.is_subagent:
            matched_sub_hook = (
                hook_by_sub_id.get((session.agent_id, session.subagent_id))
                if session.subagent_id
                else None
            )
            if matched_sub_hook is not None:
                if matched_sub_hook.phase in ("running", "waiting_approval"):
                    continue
                if session.phase == "completed" or session.updated_at <= matched_sub_hook.updated_at:
                    continue
        else:
            sid = session.session_key.rsplit(":", 1)[-1]
            matched_hook = hook_by_sid.get((session.agent_id, sid))
            if matched_hook is not None:
                if matched_hook.phase in ("running", "waiting_approval"):
                    continue
                if session.phase == "completed" or session.updated_at <= matched_hook.updated_at:
                    continue
            elif session.agent_id in hook_main_working_agents and (
                session.agent_id in hook_has_default_sid or session.phase == "completed"
            ):
                continue
            elif session.phase == "completed" and session.agent_id in hook_main_completed_agents:
                continue

        prev = prev_by_key.get(session.session_key)
        started_at = session.started_at
        updated_at = session.updated_at
        if session.phase in ("running", "waiting_approval"):
            if prev is not None and prev.started_at is not None and prev.phase in ("running", "waiting_approval"):
                started_at = prev.started_at
            elif started_at is None:
                started_at = session.updated_at
        elif session.phase == "completed" and prev is not None:
            if prev.started_at is not None:
                started_at = prev.started_at
            if prev.phase == "completed":
                updated_at = prev.updated_at
        merged[session.session_key] = _clone_session(
            session, started_at=started_at, updated_at=updated_at,
        )


def _merge_process_sessions(
    procs: list[AgentSession],
    hook_pids: set[int],
    authoritative_working_agents: set[str],
    authoritative_completed_agents: set[str],
    merged_subagent_pids: set[tuple[str, int]],
    prev_by_key: dict[str, AgentSession],
    merged: dict[str, AgentSession],
    now_utc: datetime,
    completed_dwell_seconds: float,
) -> None:
    for session in procs:
        if session.pid is not None and session.pid in hook_pids:
            continue
        if session.is_subagent:
            if session.pid is not None and (session.agent_id, session.pid) in merged_subagent_pids:
                continue
        else:
            if session.agent_id in authoritative_working_agents and session.phase in ("idle", "running"):
                continue
            if session.agent_id in authoritative_completed_agents and session.phase == "idle":
                continue

        prev = prev_by_key.get(session.session_key)
        phase = session.phase
        detail = session.detail
        started_at = session.started_at

        if phase in ("running", "waiting_approval"):
            if prev is not None and prev.started_at is not None and prev.phase in ("running", "waiting_approval"):
                started_at = prev.started_at
            elif started_at is None:
                started_at = now_utc
        elif phase == "idle" and prev is not None:
            if prev.phase == "completed":
                age = (now_utc - prev.updated_at).total_seconds()
                if age < completed_dwell_seconds:
                    merged[session.session_key] = _clone_session(
                        session,
                        phase="completed",
                        source=prev.source,
                        detail=prev.detail or "已完成",
                        started_at=prev.started_at,
                        updated_at=prev.updated_at,
                    )
                    continue
            elif prev.phase == "running" and prev.started_at is not None:
                active_duration = (now_utc - prev.started_at).total_seconds()
                if active_duration >= 8.0:
                    merged[session.session_key] = _clone_session(
                        session,
                        phase="completed",
                        source="process_active",
                        detail="运行已结束",
                        started_at=prev.started_at,
                        updated_at=now_utc,
                    )
                    continue

        merged[session.session_key] = _clone_session(
            session, phase=phase, detail=detail, started_at=started_at,
        )


def _carry_forward_vanished(
    prev_sessions: tuple[AgentSession, ...],
    prefs: AgentPreferences,
    merged: dict[str, AgentSession],
    hook_main_active_agents: set[str],
    hook_by_sub_id: dict[tuple[str, str], AgentSession],
    authoritative_active_agents: set[str],
    merged_subagent_pids: set[tuple[str, int]],
    now_utc: datetime,
    completed_dwell_seconds: float,
    exit_grace_seconds: float,
) -> None:
    """Carry forward brief exit grace or completed dwell for sessions that vanished."""
    for prev in prev_sessions:
        if prev.session_key in merged or not _is_enabled(prev.agent_id, prefs):
            continue
        if prev.source == "session_log":
            if not prev.is_subagent and prev.agent_id in hook_main_active_agents:
                continue
            if prev.is_subagent and prev.subagent_id and (prev.agent_id, prev.subagent_id) in hook_by_sub_id:
                continue
        if prev.source in ("process", "process_active"):
            if not prev.is_subagent and prev.agent_id in authoritative_active_agents:
                continue
            if prev.is_subagent and prev.pid is not None and (prev.agent_id, prev.pid) in merged_subagent_pids:
                continue
        age = (now_utc - prev.updated_at).total_seconds()
        if prev.phase == "completed" and age < completed_dwell_seconds:
            merged[prev.session_key] = prev
        elif prev.phase == "running":
            if prev.source == "process_active" and prev.started_at is not None:
                active_duration = (now_utc - prev.started_at).total_seconds()
                if active_duration >= 8.0:
                    merged[prev.session_key] = _clone_session(
                        prev,
                        phase="completed",
                        source="process_active",
                        detail="子代理已结束" if prev.is_subagent else "任务已结束",
                        started_at=prev.started_at,
                        updated_at=now_utc,
                    )
                    continue
            if age < exit_grace_seconds:
                merged[prev.session_key] = prev


def merge_agent_signals(
    hook_sessions: Iterable[AgentSession],
    process_sessions: Iterable[AgentSession],
    prefs: AgentPreferences,
    previous: AgentActivitySnapshot | None,
    now: datetime,
    *,
    log_sessions: Iterable[AgentSession] = (),
    completed_dwell_seconds: float = 8.0,
    exit_grace_seconds: float = 2.5,
) -> AgentActivitySnapshot:
    """Fuse hook/state-file, session-log, and process signals with hysteresis and dwell."""
    now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    if not prefs.enabled:
        return AgentActivitySnapshot(sessions=(), observed_at=now_utc)

    prev_sessions = previous.sessions if previous is not None else ()
    prev_by_key: dict[str, AgentSession] = {s.session_key: s for s in prev_sessions}

    hooks = [s for s in hook_sessions if _is_enabled(s.agent_id, prefs)]
    logs = [s for s in log_sessions if _is_enabled(s.agent_id, prefs)]
    procs = [s for s in process_sessions if _is_enabled(s.agent_id, prefs)]

    hook_pids = {s.pid for s in hooks if s.pid is not None}
    hook_main_working_agents = {
        s.agent_id for s in hooks if not s.is_subagent and s.phase in ("running", "waiting_approval")
    }
    hook_main_completed_agents = {
        s.agent_id for s in hooks if not s.is_subagent and s.phase == "completed"
    }
    hook_main_active_agents = hook_main_working_agents | hook_main_completed_agents
    hook_by_sid = {
        (s.agent_id, s.session_key.rsplit(":", 1)[-1]): s
        for s in hooks
        if not s.is_subagent and s.phase in ACTIVE_PHASES
    }
    hook_has_default_sid = {s_agent for (s_agent, sid) in hook_by_sid if sid == "default"}
    hook_by_sub_id = {
        (s.agent_id, s.subagent_id): s
        for s in hooks
        if s.is_subagent and s.subagent_id and s.phase in ACTIVE_PHASES
    }

    merged = _merge_hook_sessions(hooks, prev_by_key)
    _merge_log_sessions(
        logs,
        hook_by_sid,
        hook_by_sub_id,
        hook_main_working_agents,
        hook_main_completed_agents,
        hook_has_default_sid,
        prev_by_key,
        merged,
    )

    authoritative_working_agents = hook_main_working_agents | {
        s.agent_id
        for s in merged.values()
        if not s.is_subagent and s.phase in ("running", "waiting_approval")
    }
    authoritative_completed_agents = hook_main_completed_agents | {
        s.agent_id
        for s in merged.values()
        if not s.is_subagent and s.phase == "completed"
    }
    authoritative_active_agents = authoritative_working_agents | authoritative_completed_agents
    merged_subagent_pids = {
        (s.agent_id, s.pid) for s in merged.values() if s.is_subagent and s.pid is not None
    }

    _merge_process_sessions(
        procs,
        hook_pids,
        authoritative_working_agents,
        authoritative_completed_agents,
        merged_subagent_pids,
        prev_by_key,
        merged,
        now_utc,
        completed_dwell_seconds,
    )
    _carry_forward_vanished(
        prev_sessions,
        prefs,
        merged,
        hook_main_active_agents,
        hook_by_sub_id,
        authoritative_active_agents,
        merged_subagent_pids,
        now_utc,
        completed_dwell_seconds,
        exit_grace_seconds,
    )

    ordered = tuple(sorted(merged.values(), key=_session_sort_key))
    return AgentActivitySnapshot(sessions=ordered, observed_at=now_utc)


def evaluate_agent_notifications(
    previous: AgentActivitySnapshot | None,
    current: AgentActivitySnapshot,
    prefs: AgentPreferences,
    cooldowns: dict[tuple[str, str], datetime],
    now: datetime,
) -> tuple[list[AgentNotificationEvent], dict[tuple[str, str], datetime]]:
    """Return (events, updated cooldowns) without mutating ``cooldowns``."""
    next_cooldowns = dict(cooldowns)
    if not prefs.enabled:
        return [], next_cooldowns

    now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    cooldown_delta = timedelta(seconds=prefs.notify_cooldown_seconds)
    prev_by_key = {s.session_key: s for s in (previous.sessions if previous else ())}
    events: list[AgentNotificationEvent] = []

    for session in current.sessions:
        prev = prev_by_key.get(session.session_key)
        prev_phase = prev.phase if prev is not None else None

        category: str | None = None
        if (
            session.phase == "waiting_approval"
            and prev_phase != "waiting_approval"
            and prefs.notify_on_approval
        ):
            category = "agent_waiting_approval"
        elif (
            session.phase == "completed"
            and prev_phase != "completed"
            and prefs.notify_on_complete
            and (not session.is_subagent or prefs.notify_on_subagent_complete)
        ):
            category = "agent_completed"

        if category is None:
            continue

        cooldown_scope = (
            f"{session.agent_id}:sub:{session.subagent_id or session.session_key}"
            if session.is_subagent
            else session.agent_id
        )
        key = (cooldown_scope, category)
        last_sent = next_cooldowns.get(key)
        if last_sent is not None and (now_utc - last_sent) < cooldown_delta:
            continue

        events.append(
            AgentNotificationEvent(
                category=category,
                agent_id=session.agent_id,
                label=session.label,
                session_key=session.session_key,
                detail=session.detail,
                is_subagent=session.is_subagent,
                subagent_type=session.subagent_type,
            )
        )
        next_cooldowns[key] = now_utc

    return events, next_cooldowns
