"""Xiaomi MiMo Official balance and daily billing client."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from ..metered_models import (
    MeteredAccountConfig,
    MeteredBalance,
    OfficialDailyBill,
    PointsBalance,
    TokenUsageBreakdown,
    normalize_currency,
    optional_decimal,
    parse_decimal,
)
from ..models import ConfigurationError, ParseError
from .base import BaseHttpMeteredClient, require_dict

MIMO_BALANCE_URL = "https://api.xiaomimimo.com/v1/platform/balance"
MIMO_DAILY_BILL_URL = "https://api.xiaomimimo.com/v1/platform/billing/daily"
MAX_DAILY_SPAN_DAYS = 31


class XiaomiMiMoClient(BaseHttpMeteredClient):
    service_name = "小米 MiMo 官方"

    def __init__(self, config: MeteredAccountConfig, api_key: str, **kwargs) -> None:
        super().__init__(config, **kwargs)
        clean = (api_key or "").strip()
        if not clean:
            raise ConfigurationError("小米 MiMo 按量 API Key 未配置")
        self._api_key = clean

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
        }

    def fetch_balance(self) -> MeteredBalance:
        raw = require_dict(
            self._request_json(
                "GET",
                MIMO_BALANCE_URL,
                headers=self._headers(),
                auth_hint="小米 MiMo API Key 无效（请确认使用 sk- 按量 Key，而非 tp- 套餐 Key）",
            ),
            "小米 MiMo 余额",
        )
        data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
        currency = normalize_currency(data.get("currency"), "CNY")
        total = optional_decimal(
            data.get("total_available", data.get("available_balance", data.get("total_balance")))
        )
        cash = optional_decimal(data.get("cash_balance", data.get("cash")))
        granted = optional_decimal(data.get("granted_balance", data.get("grant_balance", data.get("voucher_balance"))))
        credit = optional_decimal(data.get("credit_balance", data.get("credit_limit")))
        frozen = optional_decimal(data.get("frozen_balance", data.get("frozen")))

        points: list[PointsBalance] = []
        if granted is not None and granted > Decimal("0"):
            points.append(PointsBalance(label="赠金余额", remaining=granted, unit=currency))
        if credit is not None and credit > Decimal("0"):
            points.append(PointsBalance(label="授信额度", remaining=credit, unit=currency))
        raw_points = optional_decimal(data.get("points", data.get("point_balance")))
        if raw_points is not None and raw_points > Decimal("0"):
            points.append(PointsBalance(label="平台积分", remaining=raw_points, unit="积分"))

        return MeteredBalance(
            currency=currency,
            total_available=total,
            cash_balance=cash,
            granted_balance=granted,
            credit_balance=credit,
            frozen_balance=frozen,
            points=tuple(points),
            queried_at=self.clock(),
            is_available=(total > Decimal("0")) if total is not None else None,
        )

    def fetch_daily_bills(self, start_date: date, end_date: date) -> tuple[OfficialDailyBill, ...]:
        if end_date < start_date:
            return ()
        bills: list[OfficialDailyBill] = []
        cursor = start_date
        while cursor <= end_date:
            chunk_end = min(end_date, cursor + timedelta(days=MAX_DAILY_SPAN_DAYS - 1))
            raw = require_dict(
                self._request_json(
                    "GET",
                    MIMO_DAILY_BILL_URL,
                    headers=self._headers(),
                    params={
                        "start_date": cursor.isoformat(),
                        "end_date": chunk_end.isoformat(),
                    },
                    auth_hint="小米 MiMo 日账单查询鉴权失败",
                ),
                "小米 MiMo 日账单",
            )
            bills.extend(_parse_mimo_daily_rows(raw, self.config.account_id))
            cursor = chunk_end + timedelta(days=1)
        return tuple(bills)

    def test_connection(self) -> str:
        bal = self.fetch_balance()
        avail = bal.effective_available
        return f"连接正常 · 可用余额 {bal.currency} {avail if avail is not None else '—'}"


def _parse_mimo_daily_rows(body: dict[str, Any], account_id: str) -> list[OfficialDailyBill]:
    container = body.get("data") if isinstance(body.get("data"), (dict, list)) else body
    if isinstance(container, list):
        items = container
    elif isinstance(container, dict):
        items = (
            container.get("items")
            or container.get("records")
            or container.get("list")
            or container.get("daily_bills")
            or []
        )
    else:
        raise ParseError("小米 MiMo 日账单结构无效")
    if not isinstance(items, list):
        raise ParseError("小米 MiMo 日账单列表必须是数组")

    rows: list[OfficialDailyBill] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_date = str(item.get("date") or item.get("bill_date") or item.get("day") or "")[:10]
        if len(raw_date) != 10:
            continue
        model = str(item.get("model") or item.get("model_name") or item.get("product") or "all")
        currency = normalize_currency(item.get("currency"), "CNY")
        actual = optional_decimal(
            item.get("actual_amount", item.get("payable_amount", item.get("real_amount", item.get("amount"))))
        )
        if actual is None:
            actual = Decimal("0")
        original = optional_decimal(item.get("original_amount", item.get("total_amount")))
        discount = optional_decimal(item.get("discount_amount", item.get("deduct_amount")))
        grant = optional_decimal(item.get("grant_amount", item.get("voucher_amount", item.get("granted_amount"))))

        usage = TokenUsageBreakdown(
            input_tokens=_int_field(item, "input_tokens", "prompt_tokens"),
            output_tokens=_int_field(item, "output_tokens", "completion_tokens"),
            cache_read_tokens=_int_field(item, "cache_read_tokens", "cached_tokens", "cache_hit_tokens"),
            cache_write_tokens=_int_field(item, "cache_write_tokens"),
            reasoning_tokens=_int_field(item, "reasoning_tokens"),
            requests=_int_field(item, "requests", "request_count", "calls"),
        )
        rows.append(
            OfficialDailyBill(
                date=raw_date,
                account_id=account_id,
                model=model,
                usage=usage,
                actual_cost=parse_decimal(actual, field_name="actual_cost"),
                currency=currency,
                original_cost=original,
                discount_cost=discount,
                grant_offset=grant,
                source="mimo_daily_bill",
            )
        )
    return rows


def _int_field(item: dict[str, Any], *keys: str) -> int:
    for key in keys:
        val = item.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            return val
        if isinstance(val, str) and val.strip().isdigit():
            return int(val.strip())
    return 0
