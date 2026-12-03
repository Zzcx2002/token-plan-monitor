"""Pure domain models for pay-as-you-go (metered) API monitoring.

All monetary values use ``Decimal`` (serialized as exact strings) so summation
and billing reconciliation never lose precision. All models are immutable and
platform-agnostic so macOS AppKit, Windows Tk, and background collectors share
the exact same contracts.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from .models import ConfigurationError, datetime_from_iso, datetime_to_iso

logger = logging.getLogger(__name__)

METERED_SCHEMA_VERSION = 1

METERED_PROVIDER_VOLCENGINE = "volcengine_metered"
METERED_PROVIDER_BAILIAN = "bailian_metered"
METERED_PROVIDER_DEEPSEEK = "deepseek"
METERED_PROVIDER_XIAOMI_MIMO = "xiaomi_mimo"
METERED_PROVIDER_OPENAI_COMPAT = "openai_compatible"

METERED_PROVIDER_IDS = (
    METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_XIAOMI_MIMO,
    METERED_PROVIDER_OPENAI_COMPAT,
)

PROXY_BIND_HOST = "127.0.0.1"
DEFAULT_PROXY_PORT = 18765
METERED_LEDGER_VERSION = 1
METERED_RETENTION_DAYS = 90
METERED_MAX_EVENTS_PER_MONTH_FILE = 50_000

ACCOUNT_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}")
CURRENCY_PATTERN = re.compile(r"[A-Z]{3,6}")

CURRENCY_SYMBOLS = {
    "CNY": "¥",
    "RMB": "¥",
    "USD": "$",
    "EUR": "€",
    "HKD": "HK$",
    "JPY": "¥",
}


def parse_decimal(value: Any, *, field_name: str = "amount") -> Decimal:
    """Parse an int/float/str/Decimal into a finite ``Decimal``."""
    if isinstance(value, bool):
        raise ValueError(f"{field_name} cannot be boolean")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{field_name} must be finite")
        dec = Decimal(str(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{field_name} cannot be empty")
        try:
            dec = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"{field_name} is not a valid decimal: {value!r}") from exc
    else:
        raise ValueError(f"{field_name} must be numeric or string")
    if not dec.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return dec


def optional_decimal(value: Any, *, field_name: str = "amount") -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return parse_decimal(value, field_name=field_name)


def decimal_to_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def normalize_currency(value: Any, default: str = "CNY") -> str:
    if not isinstance(value, str) or not value.strip():
        return default
    upper = value.strip().upper()
    if upper == "RMB":
        return "CNY"
    if CURRENCY_PATTERN.fullmatch(upper) is None:
        return default
    return upper


def _non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


@dataclass(frozen=True)
class PointsBalance:
    """Non-cash balance bucket: points, credits, vouchers, or free quotas."""

    label: str
    remaining: Decimal
    total: Decimal | None = None
    unit: str = "积分"
    expires_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("PointsBalance label must be non-empty")
        if not isinstance(self.unit, str) or not self.unit.strip():
            raise ValueError("PointsBalance unit must be non-empty")
        rem = parse_decimal(self.remaining, field_name="remaining")
        tot = optional_decimal(self.total, field_name="total")
        if self.expires_at is not None and self.expires_at.tzinfo is None:
            raise ValueError("PointsBalance expires_at must be timezone-aware")
        object.__setattr__(self, "label", self.label.strip()[:48])
        object.__setattr__(self, "unit", self.unit.strip()[:16])
        object.__setattr__(self, "remaining", rem)
        object.__setattr__(self, "total", tot)

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "remaining": decimal_to_str(self.remaining),
            "total": decimal_to_str(self.total),
            "unit": self.unit,
            "expires_at": datetime_to_iso(self.expires_at),
        }

    @classmethod
    def from_dict(cls, value: Any) -> PointsBalance:
        if not isinstance(value, dict):
            raise ValueError("PointsBalance must be an object")
        return cls(
            label=str(value["label"]),
            remaining=parse_decimal(value["remaining"], field_name="remaining"),
            total=optional_decimal(value.get("total"), field_name="total"),
            unit=str(value.get("unit") or "积分"),
            expires_at=datetime_from_iso(value.get("expires_at")),
        )


@dataclass(frozen=True)
class MeteredBalance:
    """Account balance snapshot reported by an official control-plane API."""

    currency: str
    total_available: Decimal | None = None
    cash_balance: Decimal | None = None
    granted_balance: Decimal | None = None
    credit_balance: Decimal | None = None
    frozen_balance: Decimal | None = None
    points: tuple[PointsBalance, ...] = ()
    queried_at: datetime | None = None
    is_available: bool | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        for attr in (
            "total_available",
            "cash_balance",
            "granted_balance",
            "credit_balance",
            "frozen_balance",
        ):
            object.__setattr__(
                self, attr, optional_decimal(getattr(self, attr), field_name=attr)
            )
        if self.queried_at is not None and self.queried_at.tzinfo is None:
            raise ValueError("Balance queried_at must be timezone-aware")

    @property
    def effective_available(self) -> Decimal | None:
        if self.total_available is not None:
            return self.total_available
        parts = [
            p for p in (self.cash_balance, self.granted_balance, self.credit_balance)
            if p is not None
        ]
        if not parts:
            return None
        return sum(parts, Decimal("0"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "currency": self.currency,
            "total_available": decimal_to_str(self.total_available),
            "cash_balance": decimal_to_str(self.cash_balance),
            "granted_balance": decimal_to_str(self.granted_balance),
            "credit_balance": decimal_to_str(self.credit_balance),
            "frozen_balance": decimal_to_str(self.frozen_balance),
            "points": [item.to_dict() for item in self.points],
            "queried_at": datetime_to_iso(self.queried_at),
            "is_available": self.is_available,
        }

    @classmethod
    def from_dict(cls, value: Any) -> MeteredBalance:
        if not isinstance(value, dict):
            raise ValueError("MeteredBalance must be an object")
        raw_points = value.get("points") or ()
        points = tuple(PointsBalance.from_dict(item) for item in raw_points)
        return cls(
            currency=str(value.get("currency") or "CNY"),
            total_available=optional_decimal(value.get("total_available")),
            cash_balance=optional_decimal(value.get("cash_balance")),
            granted_balance=optional_decimal(value.get("granted_balance")),
            credit_balance=optional_decimal(value.get("credit_balance")),
            frozen_balance=optional_decimal(value.get("frozen_balance")),
            points=points,
            queried_at=datetime_from_iso(value.get("queried_at")),
            is_available=value.get("is_available")
            if isinstance(value.get("is_available"), bool)
            else None,
        )


@dataclass(frozen=True)
class TokenUsageBreakdown:
    """Normalized token counts across OpenAI, Anthropic, DeepSeek, MiMo, etc."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    requests: int = 0

    def __post_init__(self) -> None:
        for attr in (
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "reasoning_tokens",
            "requests",
        ):
            _non_negative_int(getattr(self, attr), attr)

    def __add__(self, other: TokenUsageBreakdown) -> TokenUsageBreakdown:
        if not isinstance(other, TokenUsageBreakdown):
            return NotImplemented
        return TokenUsageBreakdown(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
            requests=self.requests + other.requests,
        )

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )

    @property
    def cache_hit_ratio(self) -> float | None:
        denom = self.input_tokens + self.cache_read_tokens
        if denom <= 0:
            return None
        return self.cache_read_tokens / denom

    def to_dict(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "requests": self.requests,
        }

    @classmethod
    def from_dict(cls, value: Any) -> TokenUsageBreakdown:
        if not isinstance(value, dict):
            return cls()
        return cls(
            input_tokens=_coerce_non_neg_int(value.get("input_tokens", 0)),
            output_tokens=_coerce_non_neg_int(value.get("output_tokens", 0)),
            cache_read_tokens=_coerce_non_neg_int(value.get("cache_read_tokens", 0)),
            cache_write_tokens=_coerce_non_neg_int(value.get("cache_write_tokens", 0)),
            reasoning_tokens=_coerce_non_neg_int(value.get("reasoning_tokens", 0)),
            requests=_coerce_non_neg_int(value.get("requests", 0)),
        )


def _coerce_non_neg_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


@dataclass(frozen=True)
class MeteredAccountConfig:
    """User configuration for one pay-as-you-go API account (secrets live in keyring)."""

    account_id: str
    provider: str
    label: str
    enabled: bool = True
    region: str = "cn-beijing"
    base_url: str = ""
    reuse_plan_credentials: bool = False
    currency: str = "CNY"
    daily_budget: Decimal | None = None
    monthly_budget: Decimal | None = None
    balance_alert_threshold: Decimal | None = None
    spike_10m_threshold: Decimal | None = None
    proxy_inject_key: bool = False
    refresh_minutes: int = 15

    def __post_init__(self) -> None:
        if not isinstance(self.account_id, str) or ACCOUNT_ID_PATTERN.fullmatch(self.account_id) is None:
            raise ConfigurationError("账号 ID 必须为小写字母/数字开头，仅含 a-z 0-9 . _ -（≤40 位）")
        if self.provider not in METERED_PROVIDER_IDS:
            raise ConfigurationError(f"未知的按量服务商：{self.provider}")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ConfigurationError("账号名称不能为空")
        if type(self.enabled) is not bool:
            raise ConfigurationError("启用状态必须是布尔值")
        if type(self.reuse_plan_credentials) is not bool or type(self.proxy_inject_key) is not bool:
            raise ConfigurationError("凭据复用与密钥注入开关必须是布尔值")
        if isinstance(self.refresh_minutes, bool) or not isinstance(self.refresh_minutes, int):
            raise ConfigurationError("刷新间隔必须是整数分钟")
        if not 1 <= self.refresh_minutes <= 1440:
            raise ConfigurationError("按量刷新间隔必须在 1–1440 分钟之间")
        object.__setattr__(self, "label", self.label.strip()[:48])
        object.__setattr__(self, "region", (self.region or "cn-beijing").strip() or "cn-beijing")
        object.__setattr__(self, "base_url", (self.base_url or "").strip())
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        for attr in ("daily_budget", "monthly_budget", "balance_alert_threshold", "spike_10m_threshold"):
            dec = optional_decimal(getattr(self, attr), field_name=attr)
            if dec is not None and dec < Decimal("0"):
                raise ConfigurationError(f"{attr} 不能为负数")
            object.__setattr__(self, attr, dec)

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "provider": self.provider,
            "label": self.label,
            "enabled": self.enabled,
            "region": self.region,
            "base_url": self.base_url,
            "reuse_plan_credentials": self.reuse_plan_credentials,
            "currency": self.currency,
            "daily_budget": decimal_to_str(self.daily_budget),
            "monthly_budget": decimal_to_str(self.monthly_budget),
            "balance_alert_threshold": decimal_to_str(self.balance_alert_threshold),
            "spike_10m_threshold": decimal_to_str(self.spike_10m_threshold),
            "proxy_inject_key": self.proxy_inject_key,
            "refresh_minutes": self.refresh_minutes,
        }

    @classmethod
    def from_dict(cls, value: Any) -> MeteredAccountConfig:
        if not isinstance(value, dict):
            raise ValueError("MeteredAccountConfig must be an object")
        return cls(
            account_id=str(value["account_id"]).strip(),
            provider=str(value["provider"]).strip(),
            label=str(value["label"]).strip(),
            enabled=bool(value.get("enabled", True)),
            region=str(value.get("region") or "cn-beijing"),
            base_url=str(value.get("base_url") or ""),
            reuse_plan_credentials=bool(value.get("reuse_plan_credentials", False)),
            currency=str(value.get("currency") or "CNY"),
            daily_budget=optional_decimal(value.get("daily_budget")),
            monthly_budget=optional_decimal(value.get("monthly_budget")),
            balance_alert_threshold=optional_decimal(value.get("balance_alert_threshold")),
            spike_10m_threshold=optional_decimal(value.get("spike_10m_threshold")),
            proxy_inject_key=bool(value.get("proxy_inject_key", False)),
            refresh_minutes=int(value.get("refresh_minutes", 15)),
        )


@dataclass(frozen=True)
class MeteredProxyConfig:
    """Local loopback proxy settings (default OFF, strictly bound to 127.0.0.1)."""

    enabled: bool = False
    port: int = DEFAULT_PROXY_PORT
    inject_stream_usage: bool = True

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool or type(self.inject_stream_usage) is not bool:
            raise ConfigurationError("代理开关必须是布尔值")
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not 1024 <= self.port <= 65535:
            raise ConfigurationError("本地代理端口必须在 1024–65535 之间")

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "port": self.port,
            "inject_stream_usage": self.inject_stream_usage,
        }

    @classmethod
    def from_dict(cls, value: Any) -> MeteredProxyConfig:
        if not isinstance(value, dict):
            return cls()
        enabled = value.get("enabled", False)
        if type(enabled) is not bool:
            enabled = False
        port = value.get("port", DEFAULT_PROXY_PORT)
        if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
            port = DEFAULT_PROXY_PORT
        inject = value.get("inject_stream_usage", True)
        if type(inject) is not bool:
            inject = True
        return cls(enabled=enabled, port=port, inject_stream_usage=inject)


@dataclass(frozen=True)
class MeteredLogReaderConfig:
    """Passive read-only local agent session log parsing preferences."""

    enabled: bool = False
    claude_enabled: bool = True
    codex_enabled: bool = True
    antigravity_enabled: bool = True

    def __post_init__(self) -> None:
        if any(
            type(v) is not bool
            for v in (self.enabled, self.claude_enabled, self.codex_enabled, self.antigravity_enabled)
        ):
            raise ConfigurationError("日志读取配置必须是布尔值")

    def to_dict(self) -> dict[str, bool]:
        return {
            "enabled": self.enabled,
            "claude_enabled": self.claude_enabled,
            "codex_enabled": self.codex_enabled,
            "antigravity_enabled": self.antigravity_enabled,
        }

    @classmethod
    def from_dict(cls, value: Any) -> MeteredLogReaderConfig:
        if not isinstance(value, dict):
            return cls()
        return cls(
            enabled=value.get("enabled") if type(value.get("enabled")) is bool else False,
            claude_enabled=value.get("claude_enabled") if type(value.get("claude_enabled")) is bool else True,
            codex_enabled=value.get("codex_enabled") if type(value.get("codex_enabled")) is bool else True,
            antigravity_enabled=(
                value.get("antigravity_enabled")
                if type(value.get("antigravity_enabled")) is bool
                else True
            ),
        )


@dataclass(frozen=True)
class FxConversionConfig:
    """Optional manual reference FX rates for cross-currency totals (displayed with ≈)."""

    enabled: bool = False
    target_currency: str = "CNY"
    rates: tuple[tuple[str, Decimal], ...] = (("USD", Decimal("7.25")),)

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise ConfigurationError("参考汇率开关必须是布尔值")
        target = normalize_currency(self.target_currency, "CNY")
        cleaned: list[tuple[str, Decimal]] = []
        seen: set[str] = set()
        for pair in self.rates:
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                continue
            code = normalize_currency(pair[0], "")
            if not code or code == target or code in seen:
                continue
            rate = parse_decimal(pair[1], field_name=f"fx_rate.{code}")
            if rate <= Decimal("0"):
                raise ConfigurationError(f"{code} 参考汇率必须大于 0")
            seen.add(code)
            cleaned.append((code, rate))
        object.__setattr__(self, "target_currency", target)
        object.__setattr__(self, "rates", tuple(cleaned))

    def rate_map(self) -> dict[str, Decimal]:
        return dict(self.rates)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "target_currency": self.target_currency,
            "rates": {code: decimal_to_str(rate) for code, rate in self.rates},
        }

    @classmethod
    def from_dict(cls, value: Any) -> FxConversionConfig:
        if not isinstance(value, dict):
            return cls()
        enabled = value.get("enabled") if type(value.get("enabled")) is bool else False
        target = normalize_currency(value.get("target_currency"), "CNY")
        raw_rates = value.get("rates")
        pairs: list[tuple[str, Decimal]] = []
        if isinstance(raw_rates, dict):
            for k, v in raw_rates.items():
                try:
                    rate = parse_decimal(v, field_name=str(k))
                    if rate > Decimal("0"):
                        pairs.append((str(k), rate))
                except ValueError:
                    continue
        if not pairs:
            pairs = [("USD", Decimal("7.25"))]
        try:
            return cls(enabled=enabled, target_currency=target, rates=tuple(pairs))
        except ConfigurationError:
            return cls()


@dataclass(frozen=True)
class MeteredPreferences:
    """Root persisted configuration for pay-as-you-go API monitoring."""

    accounts: tuple[MeteredAccountConfig, ...] = ()
    proxy: MeteredProxyConfig = field(default_factory=MeteredProxyConfig)
    log_reader: MeteredLogReaderConfig = field(default_factory=MeteredLogReaderConfig)
    fx: FxConversionConfig = field(default_factory=FxConversionConfig)
    alert_enabled: bool = True

    def __post_init__(self) -> None:
        seen_ids: set[str] = set()
        for acct in self.accounts:
            if acct.account_id in seen_ids:
                raise ConfigurationError(f"重复的按量账号 ID：{acct.account_id}")
            seen_ids.add(acct.account_id)
        if type(self.alert_enabled) is not bool:
            raise ConfigurationError("按量告警开关必须是布尔值")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": METERED_SCHEMA_VERSION,
            "accounts": [acct.to_dict() for acct in self.accounts],
            "proxy": self.proxy.to_dict(),
            "log_reader": self.log_reader.to_dict(),
            "fx": self.fx.to_dict(),
            "alert_enabled": self.alert_enabled,
        }

    @classmethod
    def from_dict(cls, value: Any) -> MeteredPreferences:
        if not isinstance(value, dict):
            return cls()
        accounts: list[MeteredAccountConfig] = []
        seen: set[str] = set()
        raw_accounts = value.get("accounts")
        if isinstance(raw_accounts, list):
            for item in raw_accounts:
                try:
                    acct = MeteredAccountConfig.from_dict(item)
                except (KeyError, TypeError, ValueError, ConfigurationError) as exc:
                    logger.warning("Skipping invalid metered account entry: %s", exc)
                    continue
                if acct.account_id not in seen:
                    seen.add(acct.account_id)
                    accounts.append(acct)
        alert_enabled = value.get("alert_enabled", True)
        if type(alert_enabled) is not bool:
            alert_enabled = True
        return cls(
            accounts=tuple(accounts),
            proxy=MeteredProxyConfig.from_dict(value.get("proxy")),
            log_reader=MeteredLogReaderConfig.from_dict(value.get("log_reader")),
            fx=FxConversionConfig.from_dict(value.get("fx")),
            alert_enabled=alert_enabled,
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

    def to_line(self) -> str:
        import json

        return json.dumps(
            {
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
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )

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
class MeteredViewState:
    """Complete read-only state published by ``MeteredMonitor`` to UI shells."""

    revision: int = 0
    accounts: tuple[MeteredAccountState, ...] = ()
    daily_buckets: tuple[DailyCostBucket, ...] = ()
    events: tuple[MeteredLedgerEvent, ...] = ()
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
