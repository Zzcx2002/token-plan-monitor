"""Single declarative catalog of passive local agent token-log sources."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LogSourceSpec:
    """Metadata for one passive read-only local agent log source."""

    source_key: str
    account_id: str
    label: str
    short_source_hint: str
    config_flag: str
    brand_icon: str
    reader_kind: str

    @property
    def flag_stem(self) -> str:
        """Short identifier stem derived from ``config_flag`` (e.g. ``'hermes'``)."""
        return self.config_flag.removesuffix("_enabled")

    @property
    def form_field(self) -> str:
        """Field name on ``MeteredSettingsFormInput`` (e.g. ``'log_hermes'``)."""
        return f"log_{self.flag_stem}"

    @property
    def tk_var_attr(self) -> str:
        """BooleanVar attribute name on Windows Tk ``MeteredSettingsPanel``."""
        return f"log_{self.flag_stem}_var"

    @property
    def macos_btn_attr(self) -> str:
        """Checkbox attribute name on macOS ``MeteredSettingsController`` UI."""
        return f"metered_log_{self.flag_stem}_btn"

    @property
    def synthetic_account_label(self) -> str:
        """Display label for the synthetic metered account representing this log source."""
        return f"{self.label} 本地日志"


CLAUDE_LOG_ACCOUNT_ID = "local_claude_log"
CODEX_LOG_ACCOUNT_ID = "local_codex_log"
ANTIGRAVITY_LOG_ACCOUNT_ID = "local_antigravity_log"
MIMOCODE_LOG_ACCOUNT_ID = "local_mimocode_log"
OPENCODE_LOG_ACCOUNT_ID = "local_opencode_log"
HERMES_LOG_ACCOUNT_ID = "local_hermes_log"
OPENCLAW_LOG_ACCOUNT_ID = "local_openclaw_log"

LOG_SOURCES: tuple[LogSourceSpec, ...] = (
    LogSourceSpec(
        source_key="claude_code",
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        label="Claude Code",
        short_source_hint="projects/*.jsonl",
        config_flag="claude_enabled",
        brand_icon="claude_code",
        reader_kind="jsonl",
    ),
    LogSourceSpec(
        source_key="codex",
        account_id=CODEX_LOG_ACCOUNT_ID,
        label="Codex",
        short_source_hint="sessions/*.jsonl",
        config_flag="codex_enabled",
        brand_icon="codex",
        reader_kind="jsonl",
    ),
    LogSourceSpec(
        source_key="antigravity",
        account_id=ANTIGRAVITY_LOG_ACCOUNT_ID,
        label="Antigravity",
        short_source_hint="transcript.jsonl",
        config_flag="antigravity_enabled",
        brand_icon="antigravity",
        reader_kind="jsonl",
    ),
    LogSourceSpec(
        source_key="mimo_code",
        account_id=MIMOCODE_LOG_ACCOUNT_ID,
        label="MiMo Code",
        short_source_hint="mimocode.db",
        config_flag="mimocode_enabled",
        brand_icon="xiaomi_mimo",
        reader_kind="sqlite",
    ),
    LogSourceSpec(
        source_key="opencode",
        account_id=OPENCODE_LOG_ACCOUNT_ID,
        label="OpenCode",
        short_source_hint="opencode.db",
        config_flag="opencode_enabled",
        brand_icon="opencode",
        reader_kind="sqlite",
    ),
    LogSourceSpec(
        source_key="hermes",
        account_id=HERMES_LOG_ACCOUNT_ID,
        label="Hermes",
        short_source_hint="state.db",
        config_flag="hermes_enabled",
        brand_icon="hermes",
        reader_kind="hermes_sqlite",
    ),
    LogSourceSpec(
        source_key="openclaw",
        account_id=OPENCLAW_LOG_ACCOUNT_ID,
        label="OpenClaw",
        short_source_hint="sessions/*.jsonl",
        config_flag="openclaw_enabled",
        brand_icon="openclaw",
        reader_kind="jsonl",
    ),
)

LOCAL_LOG_ACCOUNT_IDS: frozenset[str] = frozenset(spec.account_id for spec in LOG_SOURCES)
LOG_SOURCE_BY_KEY: dict[str, LogSourceSpec] = {spec.source_key: spec for spec in LOG_SOURCES}
LOG_SOURCE_BY_ACCOUNT_ID: dict[str, LogSourceSpec] = {spec.account_id: spec for spec in LOG_SOURCES}
