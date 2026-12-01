"""DeepSeek Official balance client (GET https://api.deepseek.com/user/balance)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from ..metered_models import (
    MeteredAccountConfig,
    MeteredBalance,
    OfficialDailyBill,
    PointsBalance,
    normalize_currency,
    optional_decimal,
)
from ..models import ConfigurationError, ParseError
from .base import BaseHttpMeteredClient, require_dict

DEEPSEEK_BALANCE_URL = "https://api.deepseek.com/user/balance"


class DeepSeekClient(BaseHttpMeteredClient):
    service_name = "DeepSeek 官方"

    def __init__(self, config: MeteredAccountConfig, api_key: str, **kwargs) -> None:
        super().__init__(config, **kwargs)
        clean = (api_key or "").strip()
        if not clean:
            raise ConfigurationError("DeepSeek API Key 未配置")
        self._api_key = clean

    def fetch_balance(self) -> MeteredBalance:
        body = require_dict(
            self._request_json(
                "GET",
                DEEPSEEK_BALANCE_URL,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Accept": "application/json",
                },
                auth_hint="DeepSeek API Key 无效或已过期",
            ),
            "DeepSeek 余额",
        )
        is_available = body.get("is_available")
        infos = body.get("balance_infos")
        if not isinstance(infos, list) or not infos:
            raise ParseError("DeepSeek 余额响应缺少 balance_infos")

        preferred = normalize_currency(self.config.currency, "CNY")
        chosen = None
        for item in infos:
            if isinstance(item, dict) and normalize_currency(item.get("currency"), "") == preferred:
                chosen = item
                break
        if chosen is None:
            chosen = infos[0]
        if not isinstance(chosen, dict):
            raise ParseError("DeepSeek balance_infos 条目格式无效")

        currency = normalize_currency(chosen.get("currency"), preferred)
        total = optional_decimal(chosen.get("total_balance"), field_name="total_balance")
        granted = optional_decimal(chosen.get("granted_balance"), field_name="granted_balance")
        topped_up = optional_decimal(chosen.get("topped_up_balance"), field_name="topped_up_balance")

        points: list[PointsBalance] = []
        if granted is not None and granted > Decimal("0"):
            points.append(PointsBalance(label="赠金余额", remaining=granted, unit=currency))

        # Additional non-primary currency buckets are surfaced as secondary points/credit buckets
        for item in infos:
            if not isinstance(item, dict) or item is chosen:
                continue
            other_curr = normalize_currency(item.get("currency"), "")
            other_total = optional_decimal(item.get("total_balance"))
            if other_curr and other_total is not None and other_total > Decimal("0"):
                points.append(
                    PointsBalance(label=f"{other_curr} 余额", remaining=other_total, unit=other_curr)
                )

        return MeteredBalance(
            currency=currency,
            total_available=total,
            cash_balance=topped_up,
            granted_balance=granted,
            points=tuple(points),
            queried_at=self.clock(),
            is_available=bool(is_available) if isinstance(is_available, bool) else None,
        )

    def fetch_daily_bills(self, start_date: date, end_date: date) -> tuple[OfficialDailyBill, ...]:
        # DeepSeek does not expose a daily billing API; Track B handles usage & estimates.
        return ()

    def test_connection(self) -> str:
        bal = self.fetch_balance()
        avail = bal.effective_available
        return f"连接正常 · 余额 {bal.currency} {avail if avail is not None else '—'}"
