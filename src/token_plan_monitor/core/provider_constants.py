"""Shared provider identifiers, region allowlists, and validation helpers.

Stdlib-only so both ``core.plan_profiles`` and ``core.models`` can import
from here without creating an import cycle.
"""
from __future__ import annotations

import re
from typing import Any

PROVIDER_VOLCENGINE = "volcengine"
PROVIDER_BAILIAN = "bailian"
PROVIDER_ANTIGRAVITY = "antigravity"
PROVIDER_XIAOMI_MIMO = "xiaomi_mimo"
PROVIDER_CODEX = "codex"
PROVIDER_IDS = (
    PROVIDER_VOLCENGINE,
    PROVIDER_BAILIAN,
    PROVIDER_ANTIGRAVITY,
    PROVIDER_XIAOMI_MIMO,
    PROVIDER_CODEX,
)

PROVIDER_LABELS: dict[str, str] = {
    PROVIDER_VOLCENGINE: "火山方舟",
    PROVIDER_BAILIAN: "阿里云百炼",
    PROVIDER_ANTIGRAVITY: "Antigravity（本地）",
    PROVIDER_XIAOMI_MIMO: "小米 MiMo",
    PROVIDER_CODEX: "Codex（本地）",
}

DEFAULT_PROVIDER = PROVIDER_VOLCENGINE
DEFAULT_REGION = "cn-beijing"

PROVIDER_DEFAULT_REGIONS: dict[str, str] = {
    PROVIDER_VOLCENGINE: "cn-beijing",
    PROVIDER_BAILIAN: "cn-beijing",
    PROVIDER_ANTIGRAVITY: "local",
    PROVIDER_XIAOMI_MIMO: "cn",
    PROVIDER_CODEX: "local",
}

# Regions each provider's control plane actually serves. None accepts any
# well-formed region.
PROVIDER_REGIONS: dict[str, tuple[str, ...] | None] = {
    PROVIDER_VOLCENGINE: None,
    PROVIDER_BAILIAN: ("cn-beijing",),
    PROVIDER_ANTIGRAVITY: ("local",),
    PROVIDER_XIAOMI_MIMO: ("cn", "sgp", "ams"),
    PROVIDER_CODEX: ("local",),
}

PROVIDER_PLAN_SCOPES: dict[str, tuple[str, ...]] = {
    PROVIDER_VOLCENGINE: ("all", "agent_plan", "coding_plan"),
    PROVIDER_BAILIAN: ("all", "token_plan", "coding_plan"),
    PROVIDER_ANTIGRAVITY: ("all", "antigravity_plan"),
    PROVIDER_XIAOMI_MIMO: ("all", "token_plan"),
    PROVIDER_CODEX: ("all", "codex_plan"),
}

KEYLESS_AUTH_MODES = frozenset(("local_ls", "local_cli"))


def is_keyless_auth_mode(auth_mode: str) -> bool:
    """Return True when ``auth_mode`` requires no user-supplied API credentials."""
    return auth_mode in KEYLESS_AUTH_MODES

REGION_PATTERN = re.compile(r"[a-z]{2}-[a-z0-9-]+")
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def validate_provider_region(provider: str, region: Any) -> str:
    """Validate and normalize a provider region string."""
    if not isinstance(region, str):
        raise ValueError("Region 必须是字符串")
    normalized = region.strip()
    if PROVIDER_REGIONS.get(provider) == ("local",):
        if normalized != "local":
            raise ValueError(f"服务商 {provider} 只支持 local 地域")
        return normalized
    if provider == PROVIDER_XIAOMI_MIMO:
        allowed = PROVIDER_REGIONS[PROVIDER_XIAOMI_MIMO]
        if allowed is not None and normalized not in allowed:
            raise ValueError(f"服务商 {provider} 只支持 {' / '.join(allowed)} 地域")
        return normalized
    if REGION_PATTERN.fullmatch(normalized) is None:
        raise ValueError("Region 格式无效，例如 cn-beijing")
    allowed = PROVIDER_REGIONS.get(provider)
    if allowed is not None and normalized not in allowed:
        raise ValueError(f"服务商 {provider} 只支持 {' / '.join(allowed)} 地域")
    return normalized
