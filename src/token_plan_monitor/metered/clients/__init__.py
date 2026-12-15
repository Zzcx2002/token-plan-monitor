"""Factory for pay-as-you-go provider control-plane clients."""
from __future__ import annotations

from typing import Any

from ...core.models import ConfigurationError, Credentials
from ..models import (
    METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_XIAOMI_MIMO,
    MeteredAccountConfig,
)
from .bailian_metered import BailianMeteredClient
from .deepseek import DeepSeekClient
from .generic_openai import GenericOpenAIMeteredClient
from .mimo import XiaomiMiMoClient
from .volcengine_metered import VolcengineMeteredClient


def create_metered_client(
    config: MeteredAccountConfig,
    *,
    api_key: str | None = None,
    credentials: Credentials | None = None,
    session: Any = None,
    timeout: float = 15.0,
    clock: Any = None,
    respect_env_proxy: bool = False,
):
    kwargs: dict[str, Any] = {"timeout": timeout}
    if session is not None:
        kwargs["session"] = session
    if clock is not None:
        kwargs["clock"] = clock

    if config.provider == METERED_PROVIDER_DEEPSEEK:
        return DeepSeekClient(config, api_key or "", **kwargs)
    if config.provider == METERED_PROVIDER_XIAOMI_MIMO:
        return XiaomiMiMoClient(config, api_key or "", **kwargs)
    if config.provider == METERED_PROVIDER_VOLCENGINE:
        if credentials is None:
            raise ConfigurationError("火山方舟按量监控需要 AK/SK 凭据（或启用复用套餐凭据）")
        return VolcengineMeteredClient(config, credentials, **kwargs)
    if config.provider == METERED_PROVIDER_BAILIAN:
        if credentials is None:
            raise ConfigurationError("阿里云百炼按量监控需要 AK/SK 凭据（或启用复用套餐凭据）")
        return BailianMeteredClient(config, credentials, **kwargs)
    if config.provider == METERED_PROVIDER_OPENAI_COMPAT:
        return GenericOpenAIMeteredClient(
            config,
            api_key or "",
            respect_env_proxy=respect_env_proxy,
            **kwargs,
        )
    raise ConfigurationError(f"未知的按量服务商：{config.provider}")
