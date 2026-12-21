"""Pure domain models, catalog, and preferences for local AI agents."""
from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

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
    brand_icon: str = ""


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
        brand_icon="claude_code",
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
        brand_icon="codex",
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
        brand_icon="antigravity",
    ),
    AgentCatalogEntry(
        agent_id="mimo_code",
        label="MiMo Code",
        short_label="MiMo",
        sf_symbol="terminal",
        default_enabled=True,
        supports_claude_hook=False,
        process_names=("mimocode", "mimo-code"),
        arg_markers=("mimocode", "mimo-code"),
        cpu_active_threshold=3.5,
        is_ide_host=False,
        brand_icon="xiaomi_mimo",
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
        brand_icon="cursor",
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
        brand_icon="opencode",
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
        brand_icon="gemini_cli",
    ),
    AgentCatalogEntry(
        agent_id="hermes",
        label="Hermes",
        short_label="Hermes",
        sf_symbol="bolt.horizontal.fill",
        default_enabled=True,
        supports_claude_hook=False,
        process_names=("hermes", "hermes-acp", "hermes-agent"),
        arg_markers=(
            "hermes-acp",
            "hermes-agent",
            "hermes_cli",
            "/.bin/hermes",
            "/bin/hermes",
            "\\hermes.exe",
            "\\hermes-acp.exe",
        ),
        cpu_active_threshold=3.5,
        is_ide_host=False,
        brand_icon="hermes",
    ),
    AgentCatalogEntry(
        agent_id="trae",
        label="Trae",
        short_label="Trae",
        sf_symbol="sparkles.rectangle.stack",
        default_enabled=True,
        supports_claude_hook=False,
        process_names=("trae", "trae cn", "traex", "traex-code-mode-host", "trae-cli", "traecli", "trae-agent"),
        arg_markers=("trae.app", "trae cn.app", "traecli", "traex", "trae-cli", "trae-agent"),
        cpu_active_threshold=12.0,
        is_ide_host=True,
        brand_icon="trae",
    ),
    AgentCatalogEntry(
        agent_id="qoder",
        label="Qoder",
        short_label="Qoder",
        sf_symbol="chevron.left.forwardslash.chevron.right",
        default_enabled=True,
        supports_claude_hook=False,
        process_names=("qoder", "qoder cn", "qodercli", "qoderclicn"),
        arg_markers=("qoder.app", "qoder cn.app", "qodercli", "qoderclicn", "@qoder/"),
        cpu_active_threshold=12.0,
        is_ide_host=True,
        brand_icon="qoder",
    ),
    AgentCatalogEntry(
        agent_id="openclaw",
        label="OpenClaw",
        short_label="OpenClaw",
        sf_symbol="terminal",
        default_enabled=True,
        supports_claude_hook=False,
        process_names=("openclaw", "openclaw-gateway"),
        arg_markers=("openclaw", "@openclaw/", "/.bin/openclaw", "\\openclaw.ps1"),
        cpu_active_threshold=3.5,
        is_ide_host=False,
        brand_icon="openclaw",
    ),
    AgentCatalogEntry(
        agent_id="windsurf",
        label="Windsurf",
        short_label="Windsurf",
        sf_symbol="wind",
        default_enabled=False,
        supports_claude_hook=False,
        process_names=(
            "windsurf",
            "language_server",
            "language_server_macos_arm",
            "language_server_macos_x64",
            "language_server_windows_x64",
        ),
        arg_markers=("windsurf.app", "windsurf", "codeium"),
        cpu_active_threshold=12.0,
        is_ide_host=True,
        brand_icon="windsurf",
    ),
    AgentCatalogEntry(
        agent_id="kiro",
        label="Kiro",
        short_label="Kiro",
        sf_symbol="sparkle",
        default_enabled=False,
        supports_claude_hook=False,
        process_names=("kiro", "kiro-cli"),
        arg_markers=("kiro.app", "kiro-cli", "kiro"),
        cpu_active_threshold=12.0,
        is_ide_host=True,
        brand_icon="kiro",
    ),
    AgentCatalogEntry(
        agent_id="qwen_code",
        label="Qwen Code",
        short_label="Qwen",
        sf_symbol="terminal",
        default_enabled=False,
        supports_claude_hook=False,
        process_names=("qwen", "qwen-code"),
        arg_markers=("@qwen-code/qwen-code", "/.bin/qwen", "/qwen.js", "/qwen.mjs", "\\qwen.exe"),
        cpu_active_threshold=3.5,
        is_ide_host=False,
        brand_icon="qwen",
    ),
)

AGENT_CATALOG_BY_ID: dict[str, AgentCatalogEntry] = {
    entry.agent_id: entry for entry in AGENT_CATALOG
}
DEFAULT_ENABLED_AGENTS: tuple[str, ...] = tuple(
    entry.agent_id for entry in AGENT_CATALOG if entry.default_enabled
)
AGENT_CATALOG_VERSION = 2
V2_AUTO_ENABLED_AGENTS: tuple[str, ...] = ("hermes", "trae", "qoder", "openclaw")


def sanitize_detail(text: Any, *, max_length: int = 60) -> str:
    """Strip control characters, collapse whitespace, and bound detail text."""
    if not isinstance(text, str):
        return ""
    cleaned = _CONTROL_CHARS.sub(" ", text)
    cleaned = _WHITESPACE.sub(" ", cleaned).strip()
    if len(cleaned) > max_length:
        return cleaned[: max(1, max_length - 1)].rstrip() + "…"
    return cleaned


def sanitize_id(text: Any, *, max_length: int = 64) -> str:
    """Strip control characters and bound an identifier without appending an ellipsis."""
    if not isinstance(text, str):
        return ""
    cleaned = _CONTROL_CHARS.sub(" ", text)
    cleaned = _WHITESPACE.sub(" ", cleaned).strip()
    if len(cleaned) > max_length:
        return cleaned[:max_length].rstrip()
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


def agent_brand_icon_id(agent_id: str) -> str:
    """Return canonical official brand icon ID for a built-in agent, or ``""``."""
    entry = AGENT_CATALOG_BY_ID.get(agent_id)
    return entry.brand_icon if entry is not None else ""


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
    island_display: str | None = None
    island_follow_active_space: bool = True
    island_hide_in_fullscreen: bool = False
    island_x: int | None = None
    island_y: int | None = None
    notify_on_complete: bool = True
    notify_on_subagent_complete: bool = False
    notify_on_approval: bool = True
    notify_cooldown_seconds: int = 30
    monitor_orca_sessions: bool = True
    enabled_agents: tuple[str, ...] = DEFAULT_ENABLED_AGENTS
    custom_agents: tuple[CustomAgentSpec, ...] = ()
    catalog_version: int = AGENT_CATALOG_VERSION

    def __post_init__(self) -> None:
        for flag_name in (
            "enabled",
            "show_on_card",
            "show_floating_island",
            "island_show_idle",
            "island_follow_active_space",
            "island_hide_in_fullscreen",
            "notify_on_complete",
            "notify_on_subagent_complete",
            "notify_on_approval",
            "monitor_orca_sessions",
        ):
            if type(getattr(self, flag_name)) is not bool:
                raise ValueError(f"{flag_name} must be a boolean")
        if self.island_display is not None:
            if not isinstance(self.island_display, str):
                raise ValueError("island_display must be a string or None")
            cleaned_display = self.island_display.strip()
            object.__setattr__(self, "island_display", cleaned_display or None)
        cooldown = _clamp_int(self.notify_cooldown_seconds, -1, 5, 600)
        if cooldown < 0:
            raise ValueError("notify_cooldown_seconds must be an integer")
        object.__setattr__(self, "notify_cooldown_seconds", cooldown)
        if (
            not isinstance(self.catalog_version, int)
            or isinstance(self.catalog_version, bool)
            or self.catalog_version < 1
        ):
            raise ValueError("catalog_version must be a positive integer")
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
            "island_display": self.island_display,
            "island_follow_active_space": self.island_follow_active_space,
            "island_hide_in_fullscreen": self.island_hide_in_fullscreen,
            "island_x": self.island_x,
            "island_y": self.island_y,
            "notify_on_complete": self.notify_on_complete,
            "notify_on_subagent_complete": self.notify_on_subagent_complete,
            "notify_on_approval": self.notify_on_approval,
            "notify_cooldown_seconds": self.notify_cooldown_seconds,
            "monitor_orca_sessions": self.monitor_orca_sessions,
            "enabled_agents": list(self.enabled_agents),
            "custom_agents": [spec.to_dict() for spec in self.custom_agents],
            "catalog_version": self.catalog_version,
        }

    @classmethod
    def from_dict(cls, value: Any) -> AgentPreferences:
        """Defensive field-by-field parser: never raises on corrupt config."""
        if not isinstance(value, dict):
            return cls()

        def flag(key: str, default: bool) -> bool:
            raw = value.get(key, default)
            return raw if type(raw) is bool else default

        raw_ver = value.get("catalog_version")
        stored_ver = (
            raw_ver
            if (isinstance(raw_ver, int) and not isinstance(raw_ver, bool) and raw_ver >= 1)
            else 1
        )

        raw_agents = value.get("enabled_agents")
        if isinstance(raw_agents, list):
            enabled_list = [
                item for item in raw_agents
                if isinstance(item, str) and item in AGENT_CATALOG_BY_ID
            ]
            if (
                "monitor_orca_sessions" not in value
                and {"claude_code", "codex", "antigravity"}.issubset(enabled_list)
                and "mimo_code" not in enabled_list
            ):
                enabled_list.append("mimo_code")
            if (
                stored_ver < 2
                and {"claude_code", "codex", "antigravity"}.issubset(enabled_list)
            ):
                for agent_id in V2_AUTO_ENABLED_AGENTS:
                    if agent_id not in enabled_list:
                        enabled_list.append(agent_id)
            enabled_agents = tuple(dict.fromkeys(enabled_list))
        else:
            enabled_agents = DEFAULT_ENABLED_AGENTS

        raw_custom = value.get("custom_agents")
        custom_specs: list[CustomAgentSpec] = []
        if isinstance(raw_custom, list):
            for item in raw_custom:
                parsed = CustomAgentSpec.from_dict(item)
                if parsed is not None:
                    custom_specs.append(parsed)

        raw_display = value.get("island_display")
        island_display: str | None = None
        if isinstance(raw_display, str):
            stripped_display = raw_display.strip()
            if stripped_display and len(stripped_display) <= 256:
                island_display = stripped_display

        return cls(
            enabled=flag("enabled", True),
            show_on_card=flag("show_on_card", True),
            show_floating_island=flag("show_floating_island", True),
            island_show_idle=flag("island_show_idle", False),
            island_display=island_display,
            island_follow_active_space=flag("island_follow_active_space", True),
            island_hide_in_fullscreen=flag("island_hide_in_fullscreen", False),
            island_x=_coord_or_none(value.get("island_x")),
            island_y=_coord_or_none(value.get("island_y")),
            notify_on_complete=flag("notify_on_complete", True),
            notify_on_subagent_complete=flag("notify_on_subagent_complete", False),
            notify_on_approval=flag("notify_on_approval", True),
            notify_cooldown_seconds=_clamp_int(value.get("notify_cooldown_seconds"), 30, 5, 600),
            monitor_orca_sessions=flag("monitor_orca_sessions", True),
            enabled_agents=enabled_agents,
            custom_agents=tuple(custom_specs),
            catalog_version=max(stored_ver, AGENT_CATALOG_VERSION),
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
    host_app: str = ""
    workspace_label: str = ""

    def __post_init__(self) -> None:
        if self.phase not in AGENT_PHASES:
            raise ValueError(f"Unknown agent phase: {self.phase}")
        if self.source not in ("hook", "state_file", "session_log", "orca_session", "process_active", "process"):
            raise ValueError(f"Unknown agent source: {self.source}")
        object.__setattr__(self, "label", sanitize_detail(self.label, max_length=40) or self.agent_id)
        object.__setattr__(self, "detail", sanitize_detail(self.detail, max_length=60))
        object.__setattr__(self, "is_subagent", bool(self.is_subagent))
        parent_sid = (
            sanitize_id(self.parent_session_id, max_length=64) or None
            if self.parent_session_id is not None
            else None
        )
        sub_id = (
            sanitize_id(self.subagent_id, max_length=64) or None
            if self.subagent_id is not None
            else None
        )
        object.__setattr__(self, "parent_session_id", parent_sid)
        object.__setattr__(self, "subagent_id", sub_id)
        object.__setattr__(self, "subagent_type", sanitize_detail(self.subagent_type, max_length=28))
        object.__setattr__(self, "host_app", sanitize_id(self.host_app, max_length=24).lower())
        object.__setattr__(self, "workspace_label", sanitize_detail(self.workspace_label, max_length=32))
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
                s.host_app,
                s.workspace_label,
                int(s.started_at.timestamp()) if s.started_at is not None else None,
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
    host_app: str = ""
    workspace_label: str = ""
