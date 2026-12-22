"""Pure domain models, catalog, and preferences for local AI agents."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from ..core.agent_prefs import AGENT_CATALOG as AGENT_CATALOG
from ..core.agent_prefs import AGENT_CATALOG_BY_ID as AGENT_CATALOG_BY_ID
from ..core.agent_prefs import AGENT_CATALOG_VERSION as AGENT_CATALOG_VERSION
from ..core.agent_prefs import DEFAULT_ENABLED_AGENTS as DEFAULT_ENABLED_AGENTS
from ..core.agent_prefs import V2_AUTO_ENABLED_AGENTS as V2_AUTO_ENABLED_AGENTS
from ..core.agent_prefs import AgentCatalogEntry as AgentCatalogEntry
from ..core.agent_prefs import AgentPreferences as AgentPreferences
from ..core.agent_prefs import CustomAgentSpec as CustomAgentSpec
from ..core.agent_prefs import agent_brand_icon_id as agent_brand_icon_id
from ..core.agent_prefs import agent_display_label as agent_display_label
from ..core.agent_prefs import agent_sf_symbol as agent_sf_symbol
from ..core.agent_prefs import catalog_entry_for as catalog_entry_for
from ..core.agent_prefs import format_custom_patterns as format_custom_patterns
from ..core.agent_prefs import parse_custom_patterns as parse_custom_patterns
from ..core.agent_prefs import sanitize_detail as sanitize_detail
from ..core.agent_prefs import sanitize_id as sanitize_id

logger = logging.getLogger(__name__)

AGENT_PHASES = ("waiting_approval", "running", "completed", "waiting", "idle")
PHASE_PRIORITY = {
    "waiting_approval": 0,
    "running": 1,
    "completed": 2,
    "waiting": 3,
    "idle": 4,
}
ACTIVE_PHASES = frozenset(("waiting_approval", "running", "completed", "waiting"))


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
    orca_session_id: str | None = None
    parent_orca_session_id: str | None = None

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
        orca_sid = (
            sanitize_id(self.orca_session_id, max_length=64) or None
            if self.orca_session_id is not None
            else None
        )
        parent_orca_sid = (
            sanitize_id(self.parent_orca_session_id, max_length=64) or None
            if self.parent_orca_session_id is not None
            else None
        )
        object.__setattr__(self, "orca_session_id", orca_sid)
        object.__setattr__(self, "parent_orca_session_id", parent_orca_sid)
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
    def standby_sessions(self) -> tuple[AgentSession, ...]:
        return tuple(s for s in self.sessions if s.phase == "waiting")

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
                s.orca_session_id,
                s.parent_orca_session_id,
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
    orca_session_id: str | None = None
    parent_orca_session_id: str | None = None
