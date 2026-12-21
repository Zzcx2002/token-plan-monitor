"""Declarative multi-CLI hookup target registry, capabilities, and prefs model."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .errors import ConfigurationError
from .provider_constants import PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO

HOOKUP_TARGET_ORDER: tuple[str, ...] = ("claude", "codex", "hermes", "openclaw")
GENERIC_HOOKUP_TARGET_IDS: tuple[str, ...] = ("hermes", "openclaw")
SUPPORTED_GENERIC_PROVIDERS: tuple[str, ...] = (
    PROVIDER_VOLCENGINE,
    PROVIDER_BAILIAN,
    PROVIDER_XIAOMI_MIMO,
)

_MANAGED_SLUGS: dict[str, dict[str, str]] = {
    "hermes": {
        PROVIDER_VOLCENGINE: "tpm-volcengine",
        PROVIDER_BAILIAN: "tpm-bailian",
        PROVIDER_XIAOMI_MIMO: "tpm-mimo",
    },
    "openclaw": {
        PROVIDER_VOLCENGINE: "tpm-volcengine",
        PROVIDER_BAILIAN: "tpm-bailian",
        PROVIDER_XIAOMI_MIMO: "tpm-mimo",
    },
}


class HookupWriterProtocol(Protocol):
    """Protocol implemented by target-specific CLI configuration writers."""

    def resolve_path(self, environ: Mapping[str, str], home: Path) -> Any: ...

    def read_current(self, target_path: Any) -> tuple[dict[str, Any], str]: ...

    def plan_patch(self, target_path: Any, request: Any) -> tuple[Any, tuple[str, ...]]: ...

    def apply(
        self, target_path: Any, request: Any, *, expected_version: str | None = None
    ) -> Any: ...

    def restore_default(
        self, target_path: Any, *, expected_version: str | None = None
    ) -> Any: ...


@dataclass(frozen=True)
class GenericHookupPrefs:
    """Non-secret hookup preferences for declarative CLI targets (Hermes / OpenClaw)."""

    model: str = ""
    custom_model: str = ""
    base_url: str = ""
    api_mode: str = ""
    auth_style: str = "api_key"
    env_key: str = ""
    reasoning_effort: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "custom_model": self.custom_model,
            "base_url": self.base_url,
            "api_mode": self.api_mode,
            "auth_style": self.auth_style,
            "env_key": self.env_key,
            "reasoning_effort": self.reasoning_effort,
        }

    @classmethod
    def from_dict(cls, value: Any) -> GenericHookupPrefs:
        if not isinstance(value, dict):
            raise ValueError("Hookup preferences must be an object")
        strings: dict[str, str] = {}
        for key in (
            "model",
            "custom_model",
            "base_url",
            "api_mode",
            "auth_style",
            "env_key",
            "reasoning_effort",
        ):
            default = "api_key" if key == "auth_style" else ""
            item = value.get(key, default)
            if not isinstance(item, str) or len(item) > 500:
                raise ValueError(f"Hookup preference {key} must be a short string")
            strings[key] = item
        if strings["auth_style"] not in ("api_key", "env_key"):
            strings["auth_style"] = "api_key"
        if strings["reasoning_effort"] not in ("", "low", "medium", "high"):
            strings["reasoning_effort"] = ""
        return cls(**strings)


@dataclass(frozen=True)
class HookupTargetSpec:
    """Declarative specification driving shared hookup state and dual-platform UI."""

    id: str
    display_name: str
    brand_icon: str
    catalog_scope: str
    supported_providers: tuple[str, ...]
    api_modes: tuple[tuple[str, str], ...] = ()
    default_api_mode: str = ""
    auth_styles: tuple[tuple[str, str], ...] = ()
    default_auth_style: str = "api_key"
    supports_reasoning_effort: bool = False
    supports_local_proxy: bool = True
    supports_restore_default: bool = True
    reload_hint: str = ""
    subtitle: str = ""
    apply_button_title: str = ""
    restore_button_title: str = ""

    def is_anthropic_mode(self, api_mode: str = "") -> bool:
        mode = (api_mode or self.default_api_mode).strip()
        return mode in ("anthropic_messages", "anthropic-messages")

    def catalog_scope_for(self, api_mode: str = "") -> str:
        if self.id in ("claude", "codex"):
            return self.catalog_scope
        return "anthropic" if self.is_anthropic_mode(api_mode) else "openai"

    def managed_provider_id(self, provider: str) -> str:
        mapping = _MANAGED_SLUGS.get(self.id)
        if mapping is None:
            return provider
        return mapping.get(provider, "tpm-custom")


HOOKUP_TARGETS: dict[str, HookupTargetSpec] = {
    "claude": HookupTargetSpec(
        id="claude",
        display_name="Claude Code",
        brand_icon="claude_code",
        catalog_scope="claude",
        supported_providers=SUPPORTED_GENERIC_PROVIDERS,
        supports_restore_default=False,
        subtitle="选择模型后写入 Claude Code 本地配置",
        apply_button_title="写入 Claude 配置",
    ),
    "codex": HookupTargetSpec(
        id="codex",
        display_name="Codex",
        brand_icon="codex",
        catalog_scope="codex",
        supported_providers=SUPPORTED_GENERIC_PROVIDERS,
        supports_reasoning_effort=True,
        subtitle="写入 config.toml，不修改 ~/.codex/auth.json",
        apply_button_title="写入 Codex 配置",
        restore_button_title="恢复 OpenAI 默认",
    ),
    "hermes": HookupTargetSpec(
        id="hermes",
        display_name="Hermes",
        brand_icon="hermes",
        catalog_scope="openai",
        supported_providers=SUPPORTED_GENERIC_PROVIDERS,
        api_modes=(
            ("chat_completions", "Chat Completions（OpenAI 兼容）"),
            ("codex_responses", "Codex Responses"),
            ("anthropic_messages", "Anthropic Messages"),
        ),
        default_api_mode="chat_completions",
        auth_styles=(
            ("api_key", "直写 API Key (0o600)"),
            ("env_key", "环境变量 key_env"),
        ),
        default_auth_style="api_key",
        supports_reasoning_effort=True,
        supports_local_proxy=True,
        supports_restore_default=True,
        reload_hint="写入 Rung-3 具名 providers.<slug>，不修改 .env；新开 Hermes 会话生效",
        subtitle="写入 config.yaml 的具名 providers.<slug>，保留注释与 .env",
        apply_button_title="写入 Hermes 配置",
        restore_button_title="恢复 Hermes 默认",
    ),
    "openclaw": HookupTargetSpec(
        id="openclaw",
        display_name="OpenClaw",
        brand_icon="openclaw",
        catalog_scope="openai",
        supported_providers=SUPPORTED_GENERIC_PROVIDERS,
        api_modes=(
            ("openai-completions", "OpenAI Completions"),
            ("openai-responses", "OpenAI Responses"),
            ("anthropic-messages", "Anthropic Messages"),
        ),
        default_api_mode="openai-completions",
        auth_styles=(
            ("api_key", "直写 API Key (0o600)"),
            ("env_key", "环境变量 SecretRef"),
        ),
        default_auth_style="api_key",
        supports_reasoning_effort=False,
        supports_local_proxy=True,
        supports_restore_default=True,
        reload_hint="默认热加载，若当前会话未切换请新建会话或重载 Gateway",
        subtitle="安全合并 openclaw.json（保留 models.mode=merge 与 OAuth 凭据）",
        apply_button_title="写入 OpenClaw 配置",
        restore_button_title="恢复 OpenClaw 默认",
    ),
}


def get_hookup_target(target_id: str) -> HookupTargetSpec:
    spec = HOOKUP_TARGETS.get(target_id)
    if spec is None:
        raise ConfigurationError(f"未知的接入目标：{target_id}")
    return spec
