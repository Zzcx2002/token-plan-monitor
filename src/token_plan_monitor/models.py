from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    # history.py imports this module at runtime, so the reverse edge stays
    # type-only: the annotation below is a string thanks to future annotations.
    from .history import HistoryEntry

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
WINDOW_ORDER = ("five_hour", "weekly", "monthly")

PROVIDER_VOLCENGINE = "volcengine"
PROVIDER_BAILIAN = "bailian"
PROVIDER_ANTIGRAVITY = "antigravity"
PROVIDER_IDS = (PROVIDER_VOLCENGINE, PROVIDER_BAILIAN, PROVIDER_ANTIGRAVITY)
PROVIDER_LABELS = {
    PROVIDER_VOLCENGINE: "火山方舟",
    PROVIDER_BAILIAN: "阿里云百炼",
    PROVIDER_ANTIGRAVITY: "Antigravity（本地）",
}
DEFAULT_PROVIDER = PROVIDER_VOLCENGINE
DEFAULT_REGION = "cn-beijing"
PLAN_TYPES = ("agent_plan", "coding_plan", "token_plan", "antigravity_plan")

# Regions each provider's control plane actually serves. None accepts any
# well-formed region. Kept here so Settings can validate without importing the
# provider registry (which depends on this module).
PROVIDER_REGIONS: dict[str, tuple[str, ...] | None] = {
    PROVIDER_VOLCENGINE: None,
    PROVIDER_BAILIAN: ("cn-beijing",),
    PROVIDER_ANTIGRAVITY: ("local",),
}

#: A model id safe to write into Claude Code config: the character set the
#: vendors actually use, bounded so a hostile server response cannot smuggle
#: control characters or unbounded text into a settings document. Shared by the
#: form validator and the online catalogue so both reject the same shapes.
MODEL_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+\-]{0,199}")

#: Substrings that mark a model id as heavy when it carries no explicit
#: `lightweight` flag. Advisory only -- it feeds the auto-mode classifier
#: warning copy, it never blocks a write. Shared by the form validator and the
#: online catalogue so a newly fetched model is judged by the same rule.
HEAVY_ID_MARKS = ("-max", "-pro", "preview")


class QueryError(Exception):
    """An expected failure with a message safe to show in the UI."""

    category = "query"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class ConfigurationError(QueryError):
    category = "configuration"


class AuthenticationError(QueryError):
    category = "authentication"


class NetworkError(QueryError):
    category = "network"


class TransientProviderError(QueryError):
    category = "transient_provider"


class ProviderError(QueryError):
    category = "provider"


class ParseError(QueryError):
    category = "parse"


class NoActivePlanError(QueryError):
    category = "no_active_plan"


class CacheError(QueryError):
    category = "cache"


# ----------------------------------------------------------------------
# Shared provider error helpers. The sanitization and status-mapping RULES
# live here once; the user-facing copy stays with each provider, whose
# wording differs deliberately.
# ----------------------------------------------------------------------

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def safe_error(code: str, message: str) -> str:
    """The last sanitization gate before provider error text reaches the UI.

    Control characters are stripped from the code and spaced out of the
    message; both are length-bounded so a hostile server response cannot
    smuggle terminal escapes or unbounded text into dialogs and logs.
    """
    code = _CONTROL_CHARS.sub("", code)[:80]
    message = _CONTROL_CHARS.sub(" ", message)[:240]
    return f"{code}: {message}" if code else message or "未知错误"


def is_auth_error(code: str, auth_parts: tuple[str, ...]) -> bool:
    """True when a provider error code marks an authentication failure.

    Each provider keeps its own marker list (they genuinely differ); the
    substring rule itself is shared.
    """
    lowered = code.lower()
    return any(part in lowered for part in auth_parts)


def classify_http_error(
    status: int, code: str = "", *, auth_parts: tuple[str, ...] = ()
) -> type[QueryError]:
    """The one HTTP-status -> error-category rule every provider ladder uses.

    401/403 or an auth-marked code -> AuthenticationError; 429/5xx ->
    TransientProviderError; anything else -> ProviderError. Callers raise the
    returned class with their own copy. One rule in one place is what keeps a
    missed ladder edit from misclassifying 401 as a generic interface error.
    """
    if status in (401, 403) or (code and is_auth_error(code, auth_parts)):
        return AuthenticationError
    if status == 429 or status >= 500:
        return TransientProviderError
    return ProviderError


def decode_json(response: Any, *, service: str, what: str, auth_hint: str) -> Any:
    """response.json() with the shared status ladder on decode failure.

    ``service`` names the provider in transient copy, ``what`` names the
    endpoint in parse/provider copy, ``auth_hint`` is the full credential
    advice line. A 2xx body that is not JSON is a ParseError. ValueError
    covers requests' JSONDecodeError too (it subclasses json.JSONDecodeError).
    """
    try:
        return response.json()
    except ValueError as exc:
        status = response.status_code
        category = classify_http_error(status)
        if category is AuthenticationError:
            raise AuthenticationError(auth_hint) from exc
        if category is TransientProviderError:
            raise TransientProviderError(f"{service}暂时不可用（HTTP {status}）") from exc
        if not 200 <= status < 300:
            raise ProviderError(f"{what}返回非 JSON 响应（HTTP {status}）") from exc
        raise ParseError(f"{what}成功响应不是有效 JSON") from exc


@dataclass(frozen=True)
class AlertSettings:
    """Low-quota alert choices, persisted inside Settings.

    ``from_dict`` never raises: a malformed alert sub-dict falls back field by
    field so one bad value cannot reset the whole settings document through
    ``Storage.load_settings``'s compatibility fallback.
    """

    enabled: bool = True
    threshold_percent: int = 10
    notify_on_reset: bool = False

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool or type(self.notify_on_reset) is not bool:
            raise ConfigurationError("告警开关必须是布尔值")
        if isinstance(self.threshold_percent, bool) or not isinstance(
            self.threshold_percent, int
        ):
            raise ConfigurationError("告警阈值必须是整数")
        if not 1 <= self.threshold_percent <= 99:
            raise ConfigurationError("告警阈值必须在 1–99 之间")

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "threshold_percent": self.threshold_percent,
            "notify_on_reset": self.notify_on_reset,
        }

    @classmethod
    def from_dict(cls, value: Any) -> AlertSettings:
        if not isinstance(value, dict):
            return cls()
        enabled = value.get("enabled", True)
        if type(enabled) is not bool:
            enabled = True
        threshold = value.get("threshold_percent", 10)
        if (
            isinstance(threshold, bool)
            or not isinstance(threshold, int)
            or not 1 <= threshold <= 99
        ):
            threshold = 10
        notify_on_reset = value.get("notify_on_reset", False)
        if type(notify_on_reset) is not bool:
            notify_on_reset = False
        return cls(
            enabled=enabled,
            threshold_percent=threshold,
            notify_on_reset=notify_on_reset,
        )


@dataclass(frozen=True)
class Settings:
    region: str = DEFAULT_REGION
    refresh_minutes: int = 15
    provider: str = DEFAULT_PROVIDER
    alert: AlertSettings = AlertSettings()

    def __post_init__(self) -> None:
        if not isinstance(self.alert, AlertSettings):
            raise ConfigurationError("告警配置格式无效")
        if not isinstance(self.provider, str):
            raise ConfigurationError("服务商必须是字符串")
        provider = self.provider.strip()
        if provider not in PROVIDER_IDS:
            raise ConfigurationError("未知的服务商")
        region = validate_region(provider, self.region)
        if isinstance(self.refresh_minutes, bool) or not isinstance(
            self.refresh_minutes, int
        ):
            raise ConfigurationError("刷新间隔必须是整数分钟")
        if not 5 <= self.refresh_minutes <= 1440:
            raise ConfigurationError("刷新间隔必须在 5–1440 分钟之间")
        object.__setattr__(self, "provider", provider)
        object.__setattr__(self, "region", region)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "region": self.region,
            "refresh_minutes": self.refresh_minutes,
            "alert": self.alert.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: Any) -> Settings:
        """Never raises: a malformed field defaults on its own, field by field.

        Mirrors ``AlertSettings.from_dict``. One bad value used to reset the
        whole document through ``Storage.load_settings``'s compatibility
        fallback -- the user only saw "the provider changed back by itself".
        The constructor stays strict for direct misuse.
        """
        if not isinstance(value, dict):
            logger.warning("Settings document is not a dict; using defaults")
            return cls()
        provider = value.get("provider", DEFAULT_PROVIDER)
        if isinstance(provider, str) and provider.strip() in PROVIDER_IDS:
            provider = provider.strip()
        else:
            logger.warning("Invalid provider in config; falling back to %s", DEFAULT_PROVIDER)
            provider = DEFAULT_PROVIDER
        region = value.get("region", DEFAULT_REGION)
        try:
            region = validate_region(provider, region)
        except ConfigurationError as exc:
            logger.warning(
                "Invalid region in config (%s); falling back to %s",
                exc.message, DEFAULT_REGION,
            )
            region = DEFAULT_REGION
        refresh = value.get("refresh_minutes", 15)
        if (
            isinstance(refresh, bool)
            or not isinstance(refresh, int)
            or not 5 <= refresh <= 1440
        ):
            logger.warning("Invalid refresh_minutes in config; falling back to 15")
            refresh = 15
        return cls(
            provider=provider,
            region=region,
            refresh_minutes=refresh,
            alert=AlertSettings.from_dict(value.get("alert")),
        )


def provider_label(provider: str) -> str:
    """Display name for a provider id; unknown ids fall back to the raw value."""
    return PROVIDER_LABELS.get(provider, provider)


REGION_PATTERN = re.compile(r"[a-z]{2}-[a-z0-9-]+")


def validate_region(provider: str, region: Any) -> str:
    """The one region rule every path shares: returns the stripped region.

    Previously locked inside ``Settings.__post_init__``, which left the Claude
    Code apply path validating nothing -- and that path interpolates the region
    straight into a base URL, so ``cn-beijing@evil.example.com/`` silently moved
    the request (and the inference key) to another host. Both the save path and
    the apply path call this now.

    It does not fill in a default for an empty value: callers decide that, and
    ``Settings`` has always rejected an empty region outright.
    """
    if not isinstance(region, str):
        raise ConfigurationError("Region 必须是字符串")
    normalized = region.strip()
    if provider == PROVIDER_ANTIGRAVITY and normalized == "local":
        return normalized
    if REGION_PATTERN.fullmatch(normalized) is None:
        raise ConfigurationError("Region 格式无效，例如 cn-beijing")
    # .get, not [...]: this is public now, and an unknown provider id must raise
    # the same "未知的服务商" style error the caller's own checks produce rather
    # than a KeyError from a rule helper.
    allowed = PROVIDER_REGIONS.get(provider)
    if allowed is not None and normalized not in allowed:
        raise ConfigurationError(
            f"{provider_label(provider)}只支持 {' / '.join(allowed)} 地域"
        )
    return normalized


@dataclass(frozen=True)
class ClaudeProviderPrefs:
    """Per-provider Claude Code hookup choices.

    Secrets never live here: the inference key is vault-only and this object is
    persisted to a plaintext JSON file next to the monitor config.
    """

    model: str = ""
    custom_model: str = ""
    base_url: str = ""
    #: Optional auto mode classifier choice; both empty = "do not write the key".
    auto_mode_model: str = ""
    auto_mode_custom_model: str = ""
    #: Optional explicit subagent choice; both empty = keep the tier rule
    #: (preserve an existing value, backfill the main model when absent).
    subagent_model: str = ""
    subagent_custom_model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "custom_model": self.custom_model,
            "base_url": self.base_url,
            "auto_mode_model": self.auto_mode_model,
            "auto_mode_custom_model": self.auto_mode_custom_model,
            "subagent_model": self.subagent_model,
            "subagent_custom_model": self.subagent_custom_model,
        }

    @classmethod
    def from_dict(cls, value: Any) -> ClaudeProviderPrefs:
        if not isinstance(value, dict):
            raise ValueError("Claude preferences must be an object")
        strings = {}
        for key in ("model", "custom_model", "base_url",
                    "auto_mode_model", "auto_mode_custom_model",
                    "subagent_model", "subagent_custom_model"):
            item = value.get(key, "")
            if not isinstance(item, str) or len(item) > 500:
                raise ValueError(f"Claude preference {key} must be a short string")
            strings[key] = item
        return cls(**strings)


CARD_DEFAULT_WIDTH = 384
CARD_DEFAULT_HEIGHT = 133
CARD_MIN_WIDTH = 320
CARD_MIN_HEIGHT = 133
CARD_MAX_DIMENSION = 10_000


@dataclass(frozen=True)
class WidgetPreferences:
    x: int | None = None
    y: int | None = None
    visible: bool = True
    topmost: bool = True
    desktop_mode: bool = False
    width: int = CARD_DEFAULT_WIDTH
    height: int = CARD_DEFAULT_HEIGHT

    def __post_init__(self) -> None:
        for coordinate in (self.x, self.y):
            if coordinate is not None and (
                isinstance(coordinate, bool)
                or not isinstance(coordinate, int)
                or abs(coordinate) > 1_000_000
            ):
                raise ValueError("Widget coordinates must be reasonable integers")
        if any(type(flag) is not bool for flag in (self.visible, self.topmost, self.desktop_mode)):
            raise ValueError("Widget visibility, topmost and desktop mode flags must be booleans")
        for dimension, minimum in ((self.width, CARD_MIN_WIDTH), (self.height, CARD_MIN_HEIGHT)):
            if (
                isinstance(dimension, bool)
                or not isinstance(dimension, int)
                or not minimum <= dimension <= CARD_MAX_DIMENSION
            ):
                raise ValueError("Widget dimensions must be reasonable integers")

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": self.x,
            "y": self.y,
            "visible": self.visible,
            "topmost": self.topmost,
            "desktop_mode": self.desktop_mode,
            "width": self.width,
            "height": self.height,
        }

    @classmethod
    def from_dict(cls, value: Any) -> WidgetPreferences:
        if not isinstance(value, dict):
            raise ValueError("Widget preferences must be an object")
        return cls(
            x=value.get("x"),
            y=value.get("y"),
            visible=value.get("visible", True),
            topmost=value.get("topmost", True),
            desktop_mode=value.get("desktop_mode", False),
            width=value.get("width", CARD_DEFAULT_WIDTH),
            height=value.get("height", CARD_DEFAULT_HEIGHT),
        )


@dataclass(frozen=True)
class Credentials:
    access_key_id: str
    secret_access_key: str = field(repr=False)

    def __post_init__(self) -> None:
        ak = self.access_key_id.strip()
        sk = self.secret_access_key.strip()
        if not ak or not sk:
            raise ConfigurationError("AccessKey ID 和 Secret AccessKey 均不能为空")
        object.__setattr__(self, "access_key_id", ak)
        object.__setattr__(self, "secret_access_key", sk)


@dataclass(frozen=True)
class QuotaWindow:
    kind: str
    used_percent: float
    reset_at: datetime | None = None
    quota: float | None = None
    used: float | None = None
    label: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in WINDOW_ORDER:
            raise ValueError(f"Unknown quota window: {self.kind}")
        values = (self.used_percent, self.quota, self.used)
        if any(value is not None and not math.isfinite(value) for value in values):
            raise ValueError("Quota values must be finite")
        if self.reset_at is not None and self.reset_at.tzinfo is None:
            raise ValueError("Reset time must be timezone-aware")
        if self.label is not None:
            cleaned = _CONTROL_CHARS.sub(" ", str(self.label)).strip()[:32]
            object.__setattr__(self, "label", cleaned or None)

    @property
    def remaining_percent(self) -> float:
        return 100.0 - self.used_percent

    @property
    def remaining_absolute(self) -> float | None:
        if self.quota is None or self.used is None:
            return None
        return self.quota - self.used

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "kind": self.kind,
            "used_percent": self.used_percent,
            "reset_at": datetime_to_iso(self.reset_at),
            "quota": self.quota,
            "used": self.used,
        }
        if self.label is not None:
            data["label"] = self.label
        return data

    @classmethod
    def from_dict(cls, value: Any) -> QuotaWindow:
        if not isinstance(value, dict):
            raise ValueError("Quota window must be an object")
        raw_label = value.get("label")
        label = raw_label.strip() if isinstance(raw_label, str) and raw_label.strip() else None
        return cls(
            kind=value["kind"],
            used_percent=_cache_number(value["used_percent"]),
            reset_at=datetime_from_iso(value.get("reset_at")),
            quota=_optional_cache_number(value.get("quota")),
            used=_optional_cache_number(value.get("used")),
            label=label,
        )


@dataclass(frozen=True)
class UsageSnapshot:
    plan_type: str
    queried_at: datetime
    windows: tuple[QuotaWindow, ...]
    plan_name: str | None = None

    def __post_init__(self) -> None:
        if self.plan_type not in PLAN_TYPES:
            raise ValueError(f"Unknown plan type: {self.plan_type}")
        if not isinstance(self.queried_at, datetime) or self.queried_at.tzinfo is None:
            raise ValueError("Query time must be timezone-aware")
        if not self.windows:
            raise ValueError("A snapshot must contain at least one quota window")

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_type": self.plan_type,
            "plan_name": self.plan_name,
            "queried_at": datetime_to_iso(self.queried_at),
            "windows": [window.to_dict() for window in self.windows],
        }

    @classmethod
    def from_dict(cls, value: Any) -> UsageSnapshot:
        if not isinstance(value, dict):
            raise ValueError("Snapshot must be an object")
        windows = value.get("windows")
        if not isinstance(windows, list):
            raise ValueError("Snapshot windows must be a list")
        return cls(
            plan_type=value["plan_type"],
            plan_name=value.get("plan_name"),
            queried_at=datetime_from_iso(value["queried_at"]),
            windows=tuple(QuotaWindow.from_dict(item) for item in windows),
        )


@dataclass(frozen=True)
class WindowTrend:
    """Consumption trend for one quota window within its current cycle.

    Every number is derived from values the provider API already reported;
    percent-only plans get percent rates and an estimated exhaustion time,
    never a fabricated absolute amount. ``None`` fields mean "not enough
    evidence", which the presentation layer says out loud.
    """

    kind: str
    sample_count: int
    span_seconds: float
    percent_per_hour: float | None = None
    exhausted_at: datetime | None = None
    resets_before_exhaustion: bool | None = None
    absolute_per_hour: float | None = None


@dataclass(frozen=True)
class MonitorViewState:
    status: str = "empty"
    snapshot: UsageSnapshot | None = None
    is_refreshing: bool = False
    error: str | None = None
    last_attempt_at: datetime | None = None
    revision: int = 0
    error_category: str | None = None
    provider: str = DEFAULT_PROVIDER
    #: The configured low-quota threshold, carried in the state so every
    #: surface (tray, card, details) compares against the same number without
    #: reaching back into storage. Default keeps legacy states at 10%.
    alert_threshold_percent: int = 10
    #: Per-window trends computed by the monitor after each successful refresh
    #: (one history read per cycle, so UI rendering stays IO-free). Empty until
    #: the first successful refresh; retained across failed refreshes.
    trends: tuple[WindowTrend, ...] = ()
    #: The same history read carried as raw rows so the history window can
    #: build chart geometry without touching disk. Current account only;
    #: seeded at startup, refreshed with trends, retained across failed
    #: refreshes, cleared on account/provider change. Both shells feed this
    #: into the shared history_chart geometry builder.
    history: tuple[HistoryEntry, ...] = ()
    region: str = DEFAULT_REGION
    unassigned_history: int = 0
    snapshot_from_cache: bool = False
    # Counts completed queries for this monitor. Together with revision this
    # lets the account form distinguish its result from an earlier attempt.
    attempt_id: int = 0

    @property
    def provider_label(self) -> str:
        return provider_label(self.provider)


def datetime_to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def datetime_from_iso(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Datetime must be a non-empty ISO string")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Datetime must include a timezone")
    return parsed.astimezone(UTC)


def parse_reset_time(value: Any) -> datetime | None:
    """Normalize a provider reset timestamp shared by every provider client.

    Accepts epoch seconds or milliseconds and ISO-8601 strings; providers use
    all three shapes. Returns None for "no reset scheduled".
    """
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    if isinstance(value, str):
        text = value.strip()
        try:
            numeric = float(text)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ParseError("重置时间格式无效") from exc
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC)
    elif isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ParseError("重置时间格式无效")
    else:
        numeric = float(value)

    if not math.isfinite(numeric):
        raise ParseError("重置时间不是有限数值")
    if numeric <= 0:
        return None
    seconds = numeric / 1000.0 if numeric >= 100_000_000_000 else numeric
    try:
        return datetime.fromtimestamp(seconds, UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise ParseError("重置时间超出有效范围") from exc


def _cache_number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Cached quota value must be numeric")
    return float(value)


def _optional_cache_number(value: Any) -> float | None:
    if value is None:
        return None
    return _cache_number(value)
