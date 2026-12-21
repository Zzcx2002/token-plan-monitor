"""Generic OpenAI / Anthropic compatible metered client (plus OpenRouter credits probe)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from ...core.model_catalog import ModelCatalogError, resolve_catalog_endpoint
from ...core.models import QueryError
from ..models import (
    MeteredAccountConfig,
    MeteredBalance,
    OfficialDailyBill,
    PointsBalance,
    optional_decimal,
)
from ..providers import validate_resolved_host, validate_upstream_url
from ..proxy_transport import _build_pooled_session, pinned_dns_target, resolve_safe_env_proxies
from .base import BaseHttpMeteredClient

_ANTHROPIC_VERSION = "2023-06-01"


class GenericOpenAIMeteredClient(BaseHttpMeteredClient):
    service_name = "兼容推理网关"

    def __init__(
        self,
        config: MeteredAccountConfig,
        api_key: str = "",
        *,
        respect_env_proxy: bool = False,
        **kwargs,
    ) -> None:
        custom_session = kwargs.get("session")
        super().__init__(config, **kwargs)
        if custom_session is None:
            try:
                self.session.close()
            except Exception:
                # Session teardown best-effort before rebuilding pooled session.
                pass
            self.session = _build_pooled_session()
        self._upstream_url = validate_upstream_url(config.base_url)
        self._api_key = (api_key or "").strip()
        self._respect_env_proxy = bool(respect_env_proxy)

    def _is_anthropic_upstream(self) -> bool:
        parsed = urlsplit(self._upstream_url)
        host = (parsed.hostname or "").lower()
        path = parsed.path.lower().rstrip("/")
        return (
            host == "api.anthropic.com"
            or host.endswith(".anthropic.com")
            or path == "/anthropic"
            or path.endswith("/anthropic")
            or "/anthropic/" in path
            or path.endswith("/apps/anthropic")
            or path.endswith("/api/compatible")
        )

    def _headers(self, *, anthropic: bool | None = None) -> dict[str, str]:
        is_anthropic = self._is_anthropic_upstream() if anthropic is None else anthropic
        headers = {"Accept": "application/json"}
        if is_anthropic:
            headers["anthropic-version"] = _ANTHROPIC_VERSION
            if self._api_key:
                headers["x-api-key"] = self._api_key
        elif self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def fetch_balance(self) -> MeteredBalance | None:
        host = (urlsplit(self._upstream_url).hostname or "").lower()
        if host == "openrouter.ai" and self._api_key:
            credits_url = "https://openrouter.ai/api/v1/credits"
            proxies = resolve_safe_env_proxies(
                credits_url,
                listen_port=None,
                respect_env_proxy=self._respect_env_proxy,
            )
            body = self._request_json(
                "GET",
                credits_url,
                headers=self._headers(anthropic=False),
                proxies=proxies or None,
                auth_hint="OpenRouter API Key 无效",
            )
            raw_data = body.get("data") if isinstance(body, dict) else None
            data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
            total_credits = optional_decimal(data.get("total_credits"))
            total_usage = optional_decimal(data.get("total_usage"))
            if total_credits is not None and total_usage is not None:
                rem = total_credits - total_usage
                return MeteredBalance(
                    currency="USD",
                    total_available=rem,
                    points=(
                        PointsBalance(
                            label="OpenRouter Credits",
                            remaining=rem,
                            total=total_credits,
                            unit="USD",
                        ),
                    ),
                    queried_at=self.clock(),
                    is_available=rem > Decimal("0"),
                )
        return None

    def fetch_daily_bills(self, start_date: date, end_date: date) -> tuple[OfficialDailyBill, ...]:
        return ()

    def test_connection(self) -> str:
        host = urlsplit(self._upstream_url).hostname or ""
        resolved_ips = validate_resolved_host(host, respect_env_proxy=self._respect_env_proxy)
        is_anthropic_upstream = self._is_anthropic_upstream()
        try:
            ep = resolve_catalog_endpoint(self._upstream_url, scope="codex")
            url = ep.models_url
            use_anthropic_headers = ep.protocol == "anthropic"
        except ModelCatalogError:
            base = self._upstream_url.rstrip("/")
            if is_anthropic_upstream:
                url = f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"
            else:
                url = base if base.endswith("/models") else f"{base}/models"
            use_anthropic_headers = is_anthropic_upstream
        proxies = resolve_safe_env_proxies(
            url,
            listen_port=None,
            respect_env_proxy=self._respect_env_proxy,
        )
        try:
            with pinned_dns_target(host, resolved_ips):
                self._request_json(
                    "GET",
                    url,
                    headers=self._headers(anthropic=use_anthropic_headers),
                    proxies=proxies or None,
                    auth_hint="上游 API Key 鉴权失败",
                )
            return (
                "上游网关连通正常（已校验 Anthropic /v1/models）"
                if use_anthropic_headers
                else "上游网关连通正常（已校验 /models）"
            )
        except QueryError:
            with pinned_dns_target(host, resolved_ips):
                bal = self.fetch_balance()
            if bal is not None:
                return f"Credits 连接正常 · 剩余 {bal.currency} {bal.effective_available}"
            raise
