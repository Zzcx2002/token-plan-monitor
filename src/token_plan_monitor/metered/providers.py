"""Registry and SSRF-safe URL validation for pay-as-you-go API providers."""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlsplit, urlunsplit

from ..core.models import ConfigurationError
from .models import (
    METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_XIAOMI_MIMO,
)


@dataclass(frozen=True)
class MeteredProviderSpec:
    """Capability descriptor for one pay-as-you-go API provider."""

    id: str
    label: str
    short_label: str
    sf_symbol: str
    auth_kind: str  # "ak_sk" | "api_key" | "optional_api_key"
    default_currency: str
    default_region: str
    default_upstream_url: str
    default_anthropic_url: str = ""
    official_hosts: tuple[str, ...] = ()
    supports_balance: bool = False
    supports_daily_bill: bool = False
    supports_points: bool = False
    supports_reuse_plan_credentials: bool = False
    key_hint: str = ""
    help_text: str = ""
    brand_icon: str = ""


METERED_PROVIDERS: tuple[MeteredProviderSpec, ...] = (
    MeteredProviderSpec(
        id=METERED_PROVIDER_VOLCENGINE,
        label="火山方舟 · 按量",
        short_label="火山按量",
        sf_symbol="flame.fill",
        auth_kind="ak_sk",
        default_currency="CNY",
        default_region="cn-beijing",
        default_upstream_url="https://ark.cn-beijing.volces.com/api/v3",
        default_anthropic_url="https://ark.cn-beijing.volces.com/api/compatible",
        official_hosts=("open.volcengineapi.com", "ark.cn-beijing.volces.com"),
        supports_balance=True,
        supports_daily_bill=True,
        supports_points=True,
        supports_reuse_plan_credentials=True,
        key_hint="使用火山引擎控制面 AK/SK（可一键复用套餐凭据）",
        help_text=(
            "通过火山引擎计费中心查询账户现金/赠金/信用余额与 T+1 拆账明细；"
            "开启本地代理后可实时统计每笔推理 Token 与估算花费。"
        ),
        brand_icon="volcengine",
    ),
    MeteredProviderSpec(
        id=METERED_PROVIDER_BAILIAN,
        label="阿里云百炼 · 按量",
        short_label="百炼按量",
        sf_symbol="cloud.fill",
        auth_kind="ak_sk",
        default_currency="CNY",
        default_region="cn-beijing",
        default_upstream_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_anthropic_url="https://dashscope.aliyuncs.com/apps/anthropic",
        official_hosts=("business.aliyuncs.com", "dashscope.aliyuncs.com"),
        supports_balance=True,
        supports_daily_bill=True,
        supports_points=True,
        supports_reuse_plan_credentials=True,
        key_hint="使用阿里云 AK/SK（需 AliyunBSSReadOnlyAccess 只读策略）",
        help_text=(
            "通过阿里云 BSS OpenAPI 查询账号余额、代金券与百炼实例账单；"
            "可一键复用已有百炼套餐 AK/SK。"
        ),
        brand_icon="bailian",
    ),
    MeteredProviderSpec(
        id=METERED_PROVIDER_DEEPSEEK,
        label="DeepSeek 官方",
        short_label="DeepSeek",
        sf_symbol="sparkle.magnifyingglass",
        auth_kind="api_key",
        default_currency="CNY",
        default_region="cn",
        default_upstream_url="https://api.deepseek.com",
        default_anthropic_url="https://api.deepseek.com/anthropic",
        official_hosts=("api.deepseek.com",),
        supports_balance=True,
        supports_daily_bill=False,
        supports_points=True,
        supports_reuse_plan_credentials=False,
        key_hint="填写 DeepSeek API Key（sk-…），用于只读查询 /user/balance",
        help_text=(
            "直连官方 /user/balance 查询现金与赠金余额；"
            "结合本地代理或日志计算 Disk Cache Hit/Miss 与峰谷 5 折优惠。"
        ),
        brand_icon="deepseek",
    ),
    MeteredProviderSpec(
        id=METERED_PROVIDER_XIAOMI_MIMO,
        label="小米 MiMo 官方",
        short_label="小米 MiMo",
        sf_symbol="cpu.fill",
        auth_kind="api_key",
        default_currency="CNY",
        default_region="cn",
        default_upstream_url="https://api.xiaomimimo.com/v1",
        default_anthropic_url="https://api.xiaomimimo.com/anthropic",
        official_hosts=("api.xiaomimimo.com",),
        supports_balance=True,
        supports_daily_bill=True,
        supports_points=True,
        supports_reuse_plan_credentials=False,
        key_hint="填写小米 MiMo 按量 API Key（sk-…，非 tp- 套餐 Key）",
        help_text=(
            "直连官方 /v1/platform/balance 与 /v1/platform/billing/daily，"
            "完整展示现金、赠金、授信额度与每日原价/折扣/实付拆账。"
        ),
        brand_icon="xiaomi_mimo",
    ),
    MeteredProviderSpec(
        id=METERED_PROVIDER_OPENAI_COMPAT,
        label="通用 OpenAI / Anthropic 兼容",
        short_label="通用按量",
        sf_symbol="network",
        auth_kind="optional_api_key",
        default_currency="USD",
        default_region="global",
        default_upstream_url="",
        default_anthropic_url="",
        official_hosts=(),
        supports_balance=False,
        supports_daily_bill=False,
        supports_points=True,
        supports_reuse_plan_credentials=False,
        key_hint="填写上游 HTTPS Base URL（及可选 API Key），通过本地代理实时计量",
        help_text=(
            "适用于 OpenAI、Anthropic、OpenRouter 或任意兼容服务；"
            "严格要求 HTTPS 上游并拒绝内网地址跳转。"
        ),
    ),
)

_BY_ID = {spec.id: spec for spec in METERED_PROVIDERS}


def get_metered_provider(provider: str) -> MeteredProviderSpec:
    spec = _BY_ID.get(provider)
    if spec is None:
        raise ConfigurationError(f"未知的按量服务商：{provider}")
    return spec


def _is_forbidden_host(host: str) -> bool:
    lowered = host.strip().lower().rstrip(".")
    if not lowered:
        return True
    if (
        lowered in ("localhost", "ip6-localhost", "ip6-loopback")
        or lowered.endswith(".localhost")
        or lowered.endswith(".local")
    ):
        return True
    # Strip IPv6 brackets if present
    candidate = lowered[1:-1] if lowered.startswith("[") and lowered.endswith("]") else lowered
    try:
        ip: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.ip_address(candidate)
    except ValueError:
        try:
            packed = socket.inet_aton(candidate)
        except OSError:
            return False
        ip = ipaddress.IPv4Address(packed)
        if str(ip) != candidate:
            return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_upstream_url(url: str) -> str:
    """Validate an upstream inference Base URL with strict anti-SSRF guards."""
    if not isinstance(url, str) or not url.strip():
        raise ConfigurationError("上游 Base URL 不能为空")
    text = url.strip().rstrip("/")
    parsed = urlsplit(text)
    if parsed.scheme.lower() != "https":
        raise ConfigurationError("上游 Base URL 必须使用 https:// 协议")
    if parsed.username or parsed.password:
        raise ConfigurationError("上游 Base URL 不允许包含用户名或密码")
    host = parsed.hostname or ""
    if _is_forbidden_host(host):
        raise ConfigurationError("上游 Base URL 不允许指向本机或内网地址")
    if parsed.query or parsed.fragment:
        raise ConfigurationError("上游 Base URL 不允许包含查询参数或锚点")
    return text


def validate_resolved_host(
    host: str,
    *,
    resolver: Callable[..., Any] | None = None,
    respect_env_proxy: bool = True,
) -> list[str]:
    """Validate that a target upstream hostname does not resolve to local/private IPs.

    Returns the list of validated resolved IP strings (or ``[]`` when an explicit
    outbound corporate proxy handles DNS). Fails closed on DNS resolution errors.
    """
    clean = (host or "").strip()
    if _is_forbidden_host(clean):
        raise ConfigurationError("上游 Base URL 不允许指向本机或内网地址")
    # Respect explicit outbound corporate proxy when using the system resolver,
    # unless NO_PROXY routes this host directly.
    active_resolver = resolver if resolver is not None else socket.getaddrinfo
    if (
        respect_env_proxy
        and resolver is None
        and any(os.environ.get(var) for var in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"))
        # typeshed omits urllib.request.proxy_bypass_environment; cast only
        # widens the module for mypy and changes nothing at runtime.
        and not cast(Any, urllib.request).proxy_bypass_environment(clean)
    ):
        return []
    try:
        infos = active_resolver(clean, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ConfigurationError(f"上游域名 DNS 解析失败：{clean}") from exc
    resolved_ips: list[str] = []
    for info in infos:
        sockaddr = info[4] if len(info) > 4 else ()
        addr = str(sockaddr[0]) if sockaddr else ""
        if not addr:
            continue
        if _is_forbidden_host(addr):
            raise ConfigurationError("上游域名解析指向本机或内网地址")
        if addr not in resolved_ips:
            resolved_ips.append(addr)
    if not resolved_ips:
        raise ConfigurationError(f"上游域名 DNS 解析无结果：{clean}")
    return resolved_ips


def _map_custom_anthropic_url(provider: str, validated_url: str) -> str:
    """Map custom Bailian/Volcengine OpenAI-compatible URLs to their Anthropic endpoint."""
    parsed = urlsplit(validated_url)
    path = parsed.path or ""
    if provider == METERED_PROVIDER_BAILIAN:
        if "/apps/anthropic" in path:
            return validated_url
        if "/compatible-mode" in path:
            new_path = re.sub(r"/compatible-mode(/v\d+)?", "/apps/anthropic", path).rstrip("/")
            return validate_upstream_url(urlunsplit((parsed.scheme, parsed.netloc, new_path, "", "")))
        host = (parsed.hostname or "").lower()
        if path in ("", "/") and any(part in host for part in ("dashscope", "maas.aliyuncs.com", "token-plan")):
            return validate_upstream_url(urlunsplit((parsed.scheme, parsed.netloc, "/apps/anthropic", "", "")))
    elif provider == METERED_PROVIDER_VOLCENGINE:
        if "/api/compatible" in path or path.rstrip("/").endswith("/anthropic"):
            return validated_url
        trimmed_path = path.rstrip("/")
        if trimmed_path == "/api/v3" or trimmed_path.endswith("/api/v3"):
            new_path = re.sub(r"/api/v3$", "/api/compatible", trimmed_path)
            return validate_upstream_url(urlunsplit((parsed.scheme, parsed.netloc, new_path, "", "")))
        host = (parsed.hostname or "").lower()
        if path in ("", "/") and ("volces.com" in host or "volcengine" in host):
            return validate_upstream_url(urlunsplit((parsed.scheme, parsed.netloc, "/api/compatible", "", "")))
    return validated_url


def resolve_account_upstream_url(
    provider: str,
    custom_base_url: str = "",
    *,
    anthropic: bool = False,
) -> str:
    """Resolve and SSRF-validate the upstream Base URL for an account."""
    spec = get_metered_provider(provider)
    candidate = (custom_base_url or "").strip()
    if candidate:
        validated = validate_upstream_url(candidate)
        return _map_custom_anthropic_url(provider, validated) if anthropic else validated
    default_url = spec.default_anthropic_url if anthropic and spec.default_anthropic_url else spec.default_upstream_url
    if not default_url:
        raise ConfigurationError(f"{spec.label} 必须填写上游 Base URL")
    return validate_upstream_url(default_url)
