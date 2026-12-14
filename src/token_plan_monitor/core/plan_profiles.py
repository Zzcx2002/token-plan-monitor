"""Multi-plan account profile models and pure target-resolution helpers.

Stdlib-only by design so ``core.models`` can import ``PlanAccountConfig``
without creating an import cycle.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .provider_constants import (
    CONTROL_CHARS as _CONTROL_CHARS,
)
from .provider_constants import (
    PROVIDER_DEFAULT_REGIONS as _PROVIDER_DEFAULT_REGIONS,
)
from .provider_constants import (
    PROVIDER_IDS as _PROVIDER_IDS,
)
from .provider_constants import (
    PROVIDER_PLAN_SCOPES as _PROVIDER_PLAN_SCOPES,
)
from .provider_constants import (
    validate_provider_region as _validate_profile_region,
)

logger = logging.getLogger(__name__)

PLAN_SCOPES = ("all", "agent_plan", "coding_plan", "token_plan", "antigravity_plan", "codex_plan")
PLAN_SCOPE_LABELS: dict[str, str] = {
    "all": "全部套餐",
    "agent_plan": "仅 Agent Plan",
    "coding_plan": "仅 Coding Plan",
    "token_plan": "仅 Token Plan",
    "antigravity_plan": "Antigravity",
    "codex_plan": "Codex",
}
OVERVIEW_MODES = ("all", "single")

ACCOUNT_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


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
        try:
            region = _validate_profile_region(provider, region_raw)
        except ValueError as exc:
            logger.warning(
                "Invalid region %r for plan account %s (%s): %s; falling back to %s",
                region_raw, account_id, provider, exc, default_region,
            )
            region = default_region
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


def active_plan_index(multi_state: MultiPlanViewState | None) -> int:
    """Return 0-based index of the active target inside ``multi_state.items``."""
    items = getattr(multi_state, "items", ())
    if not items:
        return 0
    active_state = multi_state.active_state if multi_state is not None else None
    active_id = (
        active_state.target_id
        if active_state is not None
        else getattr(multi_state, "active_target_id", "")
    )
    for idx, item in enumerate(items):
        if getattr(item, "target_id", "") == active_id:
            return idx
    return 0


def next_plan_target_id(multi_state: MultiPlanViewState | None, delta: int) -> str | None:
    """Return the next ``target_id`` wrapping around ``multi_state.items``."""
    if multi_state is None or len(multi_state.items) <= 1:
        return None
    items = multi_state.items
    idx = active_plan_index(multi_state)
    return getattr(items[(idx + delta) % len(items)], "target_id", None)


def wrap_multi_state(
    monitor: Any,
    fallback_state: Any,
    *,
    default_overview_mode: str = "single",
) -> MultiPlanViewState:
    """Read ``monitor.get_multi_state()`` or wrap a legacy single-state monitor cleanly."""
    getter = getattr(monitor, "get_multi_state", None)
    if callable(getter):
        try:
            multi = getter()
            if isinstance(multi, MultiPlanViewState) and multi.items:
                return multi
        except Exception:
            pass
    tid = getattr(fallback_state, "target_id", "") or getattr(fallback_state, "account_id", "")
    return MultiPlanViewState(
        items=(fallback_state,),
        active_target_id=tid,
        revision=getattr(fallback_state, "revision", 0),
        is_refreshing=getattr(fallback_state, "is_refreshing", False),
        overview_mode=default_overview_mode,
    )


def sync_multi_state_with_single(
    multi_state: MultiPlanViewState | None,
    state: Any,
    *,
    default_overview_mode: str = "single",
) -> MultiPlanViewState:
    """Keep a cached ``MultiPlanViewState`` coherent when single-state updates arrive."""
    if multi_state is None or len(multi_state.items) <= 1:
        tid = getattr(state, "target_id", "") or getattr(state, "account_id", "")
        return MultiPlanViewState(
            items=(state,),
            accounts=multi_state.accounts if multi_state is not None else (),
            active_target_id=tid,
            revision=getattr(state, "revision", 0),
            is_refreshing=getattr(state, "is_refreshing", False),
            overview_mode=multi_state.overview_mode if multi_state is not None else default_overview_mode,
        )
    target_id = getattr(state, "target_id", "") or multi_state.active_target_id
    replaced = False
    next_items: list[Any] = []
    for item in multi_state.items:
        if getattr(item, "target_id", "") == target_id and not replaced:
            next_items.append(state)
            replaced = True
        else:
            next_items.append(item)
    if not replaced:
        next_items[0] = state
    return replace(
        multi_state,
        items=tuple(next_items),
        active_target_id=target_id,
        revision=max(multi_state.revision, getattr(state, "revision", 0)),
        is_refreshing=any(getattr(item, "is_refreshing", False) for item in next_items),
    )
