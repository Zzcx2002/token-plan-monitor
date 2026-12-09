"""Multi-plan account profile models and pure target-resolution helpers.

Stdlib-only by design so ``core.models`` can import ``PlanAccountConfig``
without creating an import cycle.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

PLAN_SCOPES = ("all", "agent_plan", "coding_plan", "token_plan", "antigravity_plan")
PLAN_SCOPE_LABELS: dict[str, str] = {
    "all": "全部套餐",
    "agent_plan": "仅 Agent Plan",
    "coding_plan": "仅 Coding Plan",
    "token_plan": "仅 Token Plan",
    "antigravity_plan": "Antigravity",
}
OVERVIEW_MODES = ("all", "single")

ACCOUNT_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_REGION_PATTERN = re.compile(r"[a-z]{2}-[a-z0-9-]+")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

_PROVIDER_IDS = ("volcengine", "bailian", "antigravity")
_PROVIDER_DEFAULT_REGIONS: dict[str, str] = {
    "volcengine": "cn-beijing",
    "bailian": "cn-beijing",
    "antigravity": "local",
}
_PROVIDER_REGIONS: dict[str, tuple[str, ...] | None] = {
    "volcengine": None,
    "bailian": ("cn-beijing",),
    "antigravity": ("local",),
}
_PROVIDER_PLAN_SCOPES: dict[str, tuple[str, ...]] = {
    "volcengine": ("all", "agent_plan", "coding_plan"),
    "bailian": ("all", "token_plan", "coding_plan"),
    "antigravity": ("all", "antigravity_plan"),
}


def provider_plan_scopes(provider: str) -> tuple[str, ...]:
    """Return allowed ``plan_scope`` values for a provider id."""
    scopes = _PROVIDER_PLAN_SCOPES.get(provider)
    if scopes is None:
        raise ValueError(f"Unknown provider: {provider}")
    return scopes


def validate_plan_scope(provider: str, scope: Any) -> str:
    """Validate and return a normalized ``plan_scope`` for ``provider``."""
    if not isinstance(scope, str):
        raise ValueError("套餐范围必须是字符串")
    normalized = scope.strip()
    allowed = provider_plan_scopes(provider)
    if normalized not in allowed:
        raise ValueError(f"服务商 {provider} 不支持套餐范围 {normalized or '(空)'}")
    return normalized


def validate_account_id(account_id: Any) -> str:
    """Validate a plan account identifier safe for JSON and keyring slots."""
    if not isinstance(account_id, str):
        raise ValueError("账号 ID 必须是字符串")
    cleaned = account_id.strip()
    if ACCOUNT_ID_PATTERN.fullmatch(cleaned) is None:
        raise ValueError("账号 ID 格式无效")
    return cleaned


def default_account_id(provider: str) -> str:
    """Deterministic id for the implicit legacy single-account profile."""
    cleaned = (provider or "").strip()
    if cleaned not in _PROVIDER_IDS:
        raise ValueError(f"Unknown provider: {provider}")
    return f"default_{cleaned}"


def make_unique_account_id(
    provider: str,
    label: str = "",
    existing_ids: Collection[str] = (),
) -> str:
    """Generate a unique, keyring-safe account_id matching ``ACCOUNT_ID_PATTERN``."""
    cleaned_provider = (provider or "").strip()
    if cleaned_provider not in _PROVIDER_IDS:
        raise ValueError(f"Unknown provider: {provider}")
    existing = set(existing_ids)
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", (label or "").strip().lower()).strip("_-")
    base = f"{cleaned_provider}_{slug}"[:48] if slug else cleaned_provider
    if base not in existing and ACCOUNT_ID_PATTERN.fullmatch(base) is not None:
        return base
    index = 2
    while True:
        candidate = f"{base[:56]}_{index}"
        if candidate not in existing:
            return candidate
        index += 1


def target_id_for(account_id: str, plan_type: str | None = None) -> str:
    """Build a stable UI/monitor target id for an account or account+plan pair."""
    if plan_type:
        return f"{account_id}:{plan_type}"
    return account_id


def split_target_id(target_id: str) -> tuple[str, str | None]:
    """Split a target id into ``(account_id, plan_type_or_none)``."""
    if ":" in target_id:
        account_id, plan_type = target_id.split(":", 1)
        return account_id, (plan_type or None)
    return target_id, None


def _validate_profile_region(provider: str, region: Any) -> str:
    if not isinstance(region, str):
        raise ValueError("Region 必须是字符串")
    normalized = region.strip()
    if provider == "antigravity" and normalized == "local":
        return normalized
    if _REGION_PATTERN.fullmatch(normalized) is None:
        raise ValueError("Region 格式无效，例如 cn-beijing")
    allowed = _PROVIDER_REGIONS.get(provider)
    if allowed is not None and normalized not in allowed:
        raise ValueError(f"服务商 {provider} 只支持 {' / '.join(allowed)} 地域")
    return normalized


@dataclass(frozen=True)
class PlanAccountConfig:
    """One configured subscription-plan account monitored by ``UsageMonitor``."""

    account_id: str
    provider: str
    region: str = "cn-beijing"
    label: str = ""
    enabled: bool = True
    plan_scope: str = "all"

    def __post_init__(self) -> None:
        account_id = validate_account_id(self.account_id)
        if not isinstance(self.provider, str):
            raise ValueError("服务商必须是字符串")
        provider = self.provider.strip()
        if provider not in _PROVIDER_IDS:
            raise ValueError(f"未知的服务商：{self.provider}")
        region = _validate_profile_region(provider, self.region)
        if not isinstance(self.label, str):
            raise ValueError("账号备注必须是字符串")
        label = _CONTROL_CHARS.sub(" ", self.label).strip()[:32]
        if type(self.enabled) is not bool:
            raise ValueError("启用开关必须是布尔值")
        scope = validate_plan_scope(provider, self.plan_scope)
        object.__setattr__(self, "account_id", account_id)
        object.__setattr__(self, "provider", provider)
        object.__setattr__(self, "region", region)
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "plan_scope", scope)

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "provider": self.provider,
            "region": self.region,
            "label": self.label,
            "enabled": self.enabled,
            "plan_scope": self.plan_scope,
        }

    @classmethod
    def from_dict(cls, value: Any) -> PlanAccountConfig:
        if not isinstance(value, dict):
            raise ValueError("Plan account entry must be an object")
        provider_raw = value.get("provider")
        if not isinstance(provider_raw, str) or provider_raw.strip() not in _PROVIDER_IDS:
            raise ValueError("Invalid provider in plan account entry")
        provider = provider_raw.strip()
        account_id = validate_account_id(value.get("account_id"))
        default_region = _PROVIDER_DEFAULT_REGIONS[provider]
        region_raw = value.get("region", default_region)
        region = _validate_profile_region(provider, region_raw)
        label_raw = value.get("label", "")
        label = label_raw if isinstance(label_raw, str) else ""
        enabled_raw = value.get("enabled", True)
        enabled = enabled_raw if type(enabled_raw) is bool else True
        scope_raw = value.get("plan_scope", "all")
        try:
            plan_scope = validate_plan_scope(provider, scope_raw)
        except ValueError:
            plan_scope = "all"
        return cls(
            account_id=account_id,
            provider=provider,
            region=region,
            label=label,
            enabled=enabled,
            plan_scope=plan_scope,
        )


def default_account_for(provider: str, region: str) -> PlanAccountConfig:
    """Build the implicit single-account config for legacy settings."""
    return PlanAccountConfig(
        account_id=default_account_id(provider),
        provider=provider,
        region=region,
        label="",
        enabled=True,
        plan_scope="all",
    )


def normalize_accounts_tuple(accounts: Any) -> tuple[PlanAccountConfig, ...]:
    """Validate an explicit ``Settings.accounts`` collection and ensure unique ids."""
    if not isinstance(accounts, (tuple, list)):
        raise ValueError("账号列表格式无效")
    seen: set[str] = set()
    normalized: list[PlanAccountConfig] = []
    for acct in accounts:
        if not isinstance(acct, PlanAccountConfig):
            raise ValueError("账号配置项格式无效")
        if acct.account_id in seen:
            raise ValueError(f"账号 ID 重复：{acct.account_id}")
        seen.add(acct.account_id)
        normalized.append(acct)
    return tuple(normalized)


def parse_accounts_list(raw: Any) -> tuple[PlanAccountConfig, ...]:
    """Leniently parse a config ``accounts`` list, skipping malformed/duplicate entries."""
    if not isinstance(raw, list):
        return ()
    parsed: list[PlanAccountConfig] = []
    seen: set[str] = set()
    for item in raw:
        try:
            acct = PlanAccountConfig.from_dict(item)
        except (TypeError, ValueError) as exc:
            logger.warning("Skipping malformed plan account entry (%s)", exc)
            continue
        if acct.account_id in seen:
            logger.warning("Skipping duplicate plan account_id %s", acct.account_id)
            continue
        seen.add(acct.account_id)
        parsed.append(acct)
    return tuple(parsed)


def resolve_active_target(items: Sequence[Any], active_target_id: str) -> Any | None:
    """Select the active ``MonitorViewState`` from ``items`` with graceful fallback."""
    if not items:
        return None
    if active_target_id:
        for item in items:
            if getattr(item, "target_id", "") == active_target_id:
                return item
        active_account_id, _ = split_target_id(active_target_id)
        if active_account_id:
            for item in items:
                if getattr(item, "account_id", "") == active_account_id:
                    return item
    return items[0]


@dataclass(frozen=True)
class MultiPlanViewState:
    """Aggregated read-only view across all monitored plan targets."""

    items: tuple[Any, ...] = ()
    accounts: tuple[PlanAccountConfig, ...] = ()
    active_target_id: str = ""
    revision: int = 0
    is_refreshing: bool = False
    overview_mode: str = "all"

    @property
    def active_state(self) -> Any:
        return resolve_active_target(self.items, self.active_target_id)

    @property
    def has_multiple(self) -> bool:
        return len(self.items) > 1

    @property
    def item_count(self) -> int:
        return len(self.items)

    @property
    def enabled_count(self) -> int:
        return sum(1 for account in self.accounts if account.enabled)

    def find_item(self, target_id: str) -> Any | None:
        for item in self.items:
            if getattr(item, "target_id", "") == target_id:
                return item
        return None
