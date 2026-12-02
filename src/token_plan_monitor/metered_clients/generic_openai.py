"""Generic OpenAI / Anthropic compatible metered client (plus OpenRouter credits probe)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from urllib.parse import urlsplit

from ..metered_models import (
    MeteredAccountConfig,
    MeteredBalance,
    OfficialDailyBill,
    PointsBalance,
    optional_decimal,
)
from ..metered_providers import validate_resolved_host, validate_upstream_url
from ..models import QueryError
from .base import BaseHttpMeteredClient


class GenericOpenAIMeteredClient(BaseHttpMeteredClient):
    service_name = "兼容推理网关"

    def __init__(self, config: MeteredAccountConfig, api_key: str = "", **kwargs) -> None:
        super().__init__(config, **kwargs)
        self._upstream_url = validate_upstream_url(config.base_url)
        self._api_key = (api_key or "").strip()

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def fetch_balance(self) -> MeteredBalance | None:
        host = (urlsplit(self._upstream_url).hostname or "").lower()
        if host == "openrouter.ai" and self._api_key:
            body = self._request_json(
                "GET",
                "https://openrouter.ai/api/v1/credits",
                headers=self._headers(),
                auth_hint="OpenRouter API Key 无效",
            )
            data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else {}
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
        validate_resolved_host(urlsplit(self._upstream_url).hostname or "")
        url = f"{self._upstream_url}/models"
        try:
            self._request_json(
                "GET",
                url,
                headers=self._headers(),
                auth_hint="上游 API Key 鉴权失败",
            )
            return "上游网关连通正常（已校验 /models）"
        except QueryError:
            bal = self.fetch_balance()
            if bal is not None:
                return f"Credits 连接正常 · 剩余 {bal.currency} {bal.effective_available}"
            raise
