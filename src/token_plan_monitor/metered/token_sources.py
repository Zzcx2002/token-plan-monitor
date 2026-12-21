"""Token usage source keys, labels, and cross-filter helpers."""
from __future__ import annotations

from .log_sources import LOG_SOURCE_BY_ACCOUNT_ID, LOG_SOURCES
from .models import MeteredLedgerEvent

TOKEN_SOURCE_KEYS: tuple[str, ...] = (
    "all",
    *(spec.source_key for spec in LOG_SOURCES),
    "orca",
    "local_proxy",
    "official_bill",
)

TOKEN_SOURCE_LABELS: dict[str, str] = {
    "all": "全部来源",
    **{spec.source_key: spec.label for spec in LOG_SOURCES},
    "orca": "Orca",
    "local_proxy": "本地代理",
    "official_bill": "官方账单",
}


def classify_event_source(event: MeteredLedgerEvent) -> str:
    """Classify a ``MeteredLedgerEvent`` into a canonical ``TOKEN_SOURCE_KEYS`` key."""
    spec = LOG_SOURCE_BY_ACCOUNT_ID.get(event.account_id)
    return spec.source_key if spec is not None else "local_proxy"


def entry_matches_source(source: str, host: str | None, source_filter: str) -> bool:
    """Return True when an aggregated entry matches the selected source filter."""
    if source_filter == "all":
        return True
    if source_filter == "orca":
        return host == "orca"
    return source == source_filter
