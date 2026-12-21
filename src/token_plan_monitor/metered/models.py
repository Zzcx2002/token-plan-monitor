"""Ledger events, official bills, and reconciled view-state models for metered tracking."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from ..core.models import datetime_from_iso, datetime_to_iso
from .types import (
    ACCOUNT_ID_PATTERN as ACCOUNT_ID_PATTERN,
)
from .types import (
    CURRENCY_SYMBOLS as CURRENCY_SYMBOLS,
)
from .types import (
    DEFAULT_PROXY_PORT as DEFAULT_PROXY_PORT,
)
from .types import (
    METERED_LEDGER_VERSION as METERED_LEDGER_VERSION,
)
from .types import (
    METERED_MAX_EVENTS_PER_MONTH_FILE as METERED_MAX_EVENTS_PER_MONTH_FILE,
)
from .types import (
    METERED_PROVIDER_BAILIAN as METERED_PROVIDER_BAILIAN,
)
from .types import (
    METERED_PROVIDER_DEEPSEEK as METERED_PROVIDER_DEEPSEEK,
)
from .types import (
    METERED_PROVIDER_OPENAI_COMPAT as METERED_PROVIDER_OPENAI_COMPAT,
)
from .types import (
    METERED_PROVIDER_VOLCENGINE as METERED_PROVIDER_VOLCENGINE,
)
from .types import (
    METERED_PROVIDER_XIAOMI_MIMO as METERED_PROVIDER_XIAOMI_MIMO,
)
from .types import (
    METERED_RETENTION_DAYS as METERED_RETENTION_DAYS,
)
from .types import (
    METERED_SCHEMA_VERSION as METERED_SCHEMA_VERSION,
)
from .types import (
    PROXY_BIND_HOST as PROXY_BIND_HOST,
)
from .types import (
    FxConversionConfig as FxConversionConfig,
)
from .types import (
    MeteredAccountConfig as MeteredAccountConfig,
)
from .types import (
    MeteredBalance as MeteredBalance,
)
from .types import (
    MeteredLogReaderConfig as MeteredLogReaderConfig,
)
from .types import (
    MeteredPreferences as MeteredPreferences,
)
from .types import (
    MeteredProxyConfig as MeteredProxyConfig,
)
from .types import (
    PointsBalance as PointsBalance,
)
from .types import (
    TokenUsageBreakdown as TokenUsageBreakdown,
)
from .types import (
    decimal_to_str as decimal_to_str,
)
from .types import (
    normalize_currency as normalize_currency,
)
from .types import (
    optional_decimal as optional_decimal,
)
from .types import (
    parse_decimal as parse_decimal,
)

EVENT_SOURCES = ("local_proxy", "local_log")


@dataclass(frozen=True)
class MeteredLedgerEvent:
    """Single real-time captured usage event (zero prompt/completion payload)."""

    event_id: str
    timestamp: datetime
    account_id: str
    provider: str
    model: str
    usage: TokenUsageBreakdown
    estimated_cost: Decimal | None
    cache_saved_cost: Decimal | None
    currency: str
    pricing_rule_id: str | None = None
    status_code: int = 200
    latency_ms: int = 0
    source: str = "local_proxy"
    # Upstream request identifier used to associate proxy- and log-observed calls.
    # Optional so cached ledger lines written before this field keep loading.
    request_id: str | None = None
    host: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.event_id, str) or not self.event_id.strip():
            raise ValueError("event_id must be non-empty")
        if not isinstance(self.timestamp, datetime) or self.timestamp.tzinfo is None:
            raise ValueError("timestamp must be timezone-aware")
        if self.source not in EVENT_SOURCES:
            raise ValueError(f"Unknown event source: {self.source}")
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        object.__setattr__(self, "estimated_cost", optional_decimal(self.estimated_cost))
        object.__setattr__(self, "cache_saved_cost", optional_decimal(self.cache_saved_cost))
        object.__setattr__(self, "model", (self.model or "unknown").strip()[:120])
        request_id = self.request_id
        if isinstance(request_id, str):
            request_id = request_id.strip()[:128] or None
        else:
            request_id = None
        object.__setattr__(self, "request_id", request_id)
        host = self.host
        if isinstance(host, str):
            host = host.strip().lower()[:32] or None
        else:
            host = None
        object.__setattr__(self, "host", host)

    def to_line(self) -> str:
        import json

        payload: dict[str, Any] = {
            "v": METERED_LEDGER_VERSION,
            "id": self.event_id,
            "t": datetime_to_iso(self.timestamp),
            "account_id": self.account_id,
            "provider": self.provider,
            "model": self.model,
            "usage": self.usage.to_dict(),
            "estimated_cost": decimal_to_str(self.estimated_cost),
            "cache_saved_cost": decimal_to_str(self.cache_saved_cost),
            "currency": self.currency,
            "pricing_rule_id": self.pricing_rule_id,
            "status_code": self.status_code,
            "latency_ms": self.latency_ms,
            "source": self.source,
            "rid": self.request_id,
        }
        if self.host is not None:
            payload["host"] = self.host
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_line(cls, line: str) -> MeteredLedgerEvent | None:
        import json

        try:
            raw = json.loads(line)
            if not isinstance(raw, dict) or raw.get("v") != METERED_LEDGER_VERSION:
                return None
            ts = datetime_from_iso(raw["t"])
            if ts is None:
                return None
            return cls(
                event_id=str(raw["id"]),
                timestamp=ts,
                account_id=str(raw["account_id"]),
                provider=str(raw["provider"]),
                model=str(raw.get("model") or "unknown"),
                usage=TokenUsageBreakdown.from_dict(raw.get("usage")),
                estimated_cost=optional_decimal(raw.get("estimated_cost")),
                cache_saved_cost=optional_decimal(raw.get("cache_saved_cost")),
                currency=str(raw.get("currency") or "CNY"),
                pricing_rule_id=raw.get("pricing_rule_id"),
                status_code=int(raw.get("status_code", 200)),
                latency_ms=max(0, int(raw.get("latency_ms", 0))),
                source=str(raw.get("source") or "local_proxy"),
                request_id=raw.get("rid"),
                host=raw.get("host"),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass(frozen=True)
class OfficialDailyBill:
    """One official daily billing line returned by a provider control plane."""

    date: str  # YYYY-MM-DD
    account_id: str
    model: str
    usage: TokenUsageBreakdown
    actual_cost: Decimal
    currency: str = "CNY"
    original_cost: Decimal | None = None
    discount_cost: Decimal | None = None
    grant_offset: Decimal | None = None
    source: str = "official_bill"

    def __post_init__(self) -> None:
        if not isinstance(self.date, str) or len(self.date) != 10:
            raise ValueError("OfficialDailyBill date must be YYYY-MM-DD")
        try:
            date.fromisoformat(self.date)
        except ValueError as exc:
            raise ValueError("OfficialDailyBill date must be YYYY-MM-DD") from exc
        object.__setattr__(self, "actual_cost", parse_decimal(self.actual_cost, field_name="actual_cost"))
        object.__setattr__(self, "original_cost", optional_decimal(self.original_cost))
        object.__setattr__(self, "discount_cost", optional_decimal(self.discount_cost))
        object.__setattr__(self, "grant_offset", optional_decimal(self.grant_offset))
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        object.__setattr__(self, "model", (self.model or "all").strip()[:120])

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "account_id": self.account_id,
            "model": self.model,
            "usage": self.usage.to_dict(),
            "actual_cost": decimal_to_str(self.actual_cost),
            "currency": self.currency,
            "original_cost": decimal_to_str(self.original_cost),
            "discount_cost": decimal_to_str(self.discount_cost),
            "grant_offset": decimal_to_str(self.grant_offset),
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, value: Any) -> OfficialDailyBill:
        if not isinstance(value, dict):
            raise ValueError("OfficialDailyBill must be an object")
        return cls(
            date=str(value["date"]),
            account_id=str(value["account_id"]),
            model=str(value.get("model") or "all"),
            usage=TokenUsageBreakdown.from_dict(value.get("usage")),
            actual_cost=parse_decimal(value["actual_cost"], field_name="actual_cost"),
            currency=str(value.get("currency") or "CNY"),
            original_cost=optional_decimal(value.get("original_cost")),
            discount_cost=optional_decimal(value.get("discount_cost")),
            grant_offset=optional_decimal(value.get("grant_offset")),
            source=str(value.get("source") or "official_bill"),
        )


@dataclass(frozen=True)
class DailyCostBucket:
    """Reconciled daily summary combining Track A official bills and Track B estimates."""

    date: str  # YYYY-MM-DD
    account_id: str
    currency: str
    official_cost: Decimal | None = None
    estimated_cost: Decimal | None = None
    primary_cost: Decimal = Decimal("0")
    cache_saved_cost: Decimal = Decimal("0")
    status: str = "estimated"  # "official" | "reconciled" | "estimated"
    usage: TokenUsageBreakdown = field(default_factory=TokenUsageBreakdown)


@dataclass(frozen=True)
class ModelCostSummary:
    """Per-model aggregated cost & token summary for one account or aggregate view."""

    model: str
    currency: str
    cost: Decimal
    usage: TokenUsageBreakdown
    is_other: bool = False
    has_unpriced: bool = False


@dataclass(frozen=True)
class MeteredAccountState:
    """Live reconciled snapshot for one configured pay-as-you-go account."""

    config: MeteredAccountConfig
    status: str = "empty"  # "ok" | "error" | "stale" | "unconfigured" | "empty" | "disabled"
    balance: MeteredBalance | None = None
    today_cost: Decimal = Decimal("0")
    today_status: str = "estimated"
    month_cost: Decimal = Decimal("0")
    month_status: str = "estimated"
    month_usage: TokenUsageBreakdown = field(default_factory=TokenUsageBreakdown)
    today_usage: TokenUsageBreakdown = field(default_factory=TokenUsageBreakdown)
    cache_saved_month: Decimal = Decimal("0")
    model_breakdown: tuple[ModelCostSummary, ...] = ()
    daily_buckets: tuple[DailyCostBucket, ...] = ()
    last_synced_at: datetime | None = None
    error: str | None = None
    error_category: str | None = None
    bills_truncated: bool = False
    display_currency: str = ""

    def __post_init__(self) -> None:
        if not self.display_currency:
            fallback = self.balance.currency if self.balance is not None else self.config.currency
            object.__setattr__(self, "display_currency", normalize_currency(fallback))
        else:
            object.__setattr__(self, "display_currency", normalize_currency(self.display_currency))


@dataclass(frozen=True)
class TokenIslandModelRow:
    model: str
    short_label: str
    total_tokens: int
    input_tokens: int
    output_tokens: int
    cache_tokens: int
    is_active: bool
    recent_delta: int


@dataclass(frozen=True)
class TokenIslandSummary:
    today_total: int
    session_total: int
    live_tokens_per_min: int
    recent_delta: int
    active_model: str | None
    active_model_short: str
    cache_hit_ratio: float
    is_live: bool
    has_data: bool
    top_models: tuple[TokenIslandModelRow, ...] = ()


@dataclass(frozen=True)
class MeteredViewState:
    """Complete read-only state published by ``MeteredMonitor`` to UI shells."""

    revision: int = 0
    accounts: tuple[MeteredAccountState, ...] = ()
    daily_buckets: tuple[DailyCostBucket, ...] = ()
    events: tuple[MeteredLedgerEvent, ...] = ()
    official_token_bills: tuple[OfficialDailyBill, ...] = ()
    model_summaries: tuple[ModelCostSummary, ...] = ()
    totals_today: tuple[tuple[str, Decimal], ...] = ()
    totals_month: tuple[tuple[str, Decimal], ...] = ()
    approx_today: tuple[str, Decimal] | None = None
    approx_month: tuple[str, Decimal] | None = None
    cache_saved_month: tuple[tuple[str, Decimal], ...] = ()
    total_tokens_month: int = 0
    proxy_running: bool = False
    proxy_port: int = DEFAULT_PROXY_PORT
    proxy_error: str | None = None
    log_reader_active: bool = False
    live_tokens_per_min: int = 0
    updated_at: datetime | None = None
    fx_config: FxConversionConfig = field(default_factory=FxConversionConfig)
    is_refreshing: bool = False
    proxy_token: str | None = field(default=None, repr=False)
    island_summary: TokenIslandSummary | None = None
