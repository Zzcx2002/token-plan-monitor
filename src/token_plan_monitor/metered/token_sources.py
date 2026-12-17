"""Token usage source keys, labels, and cross-filter helpers."""
from __future__ import annotations

from .log_line_parsers import (
    ANTIGRAVITY_LOG_ACCOUNT_ID,
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
    MIMOCODE_LOG_ACCOUNT_ID,
    OPENCODE_LOG_ACCOUNT_ID,
)
from .models import MeteredLedgerEvent

TOKEN_SOURCE_KEYS = (
    "all",
    "claude_code",
    "codex",
    "antigravity",
    "mimo_code",
    "opencode",
    "orca",
    "local_proxy",
    "official_bill",
)

TOKEN_SOURCE_LABELS: dict[str, str] = {
    "all": "全部来源",
    "claude_code": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "mimo_code": "MiMo Code",
    "opencode": "OpenCode",
    "orca": "Orca",
    "local_proxy": "本地代理",
    "official_bill": "官方账单",
}


def classify_event_source(event: MeteredLedgerEvent) -> str:
    """Classify a ``MeteredLedgerEvent`` into a canonical ``TOKEN_SOURCE_KEYS`` key."""
    if event.account_id == CLAUDE_LOG_ACCOUNT_ID:
        return "claude_code"
    if event.account_id == CODEX_LOG_ACCOUNT_ID:
        return "codex"
    if event.account_id == ANTIGRAVITY_LOG_ACCOUNT_ID:
        return "antigravity"
    if event.account_id == MIMOCODE_LOG_ACCOUNT_ID:
        return "mimo_code"
    if event.account_id == OPENCODE_LOG_ACCOUNT_ID:
        return "opencode"
    return "local_proxy"


def entry_matches_source(source: str, host: str | None, source_filter: str) -> bool:
    """Return True when an aggregated entry matches the selected source filter."""
    if source_filter == "all":
        return True
    if source_filter == "orca":
        return host == "orca"
    return source == source_filter
