"""Volcengine Ark pay-as-you-go balance and split billing client."""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from ...core.models import (
    AuthenticationError,
    Credentials,
    ProviderError,
    TransientProviderError,
    classify_http_error,
    safe_error,
)
from ...providers.volcengine_signer import OPENAPI_HOST, sign_request
from ..models import (
    MeteredAccountConfig,
    MeteredBalance,
    OfficialDailyBill,
    PointsBalance,
    TokenUsageBreakdown,
    normalize_currency,
    optional_decimal,
)
from .base import BaseHttpMeteredClient, require_dict

logger = logging.getLogger(__name__)

BILLING_SERVICE = "billing"
BILLING_VERSION = "2022-01-01"
ARK_PRODUCT_KEYWORDS = ("ark", "方舟", "doubao", "豆包", "maas")
MAX_BILL_PAGES = 50


class VolcengineMeteredClient(BaseHttpMeteredClient):
    service_name = "火山方舟计费"

    def __init__(self, config: MeteredAccountConfig, credentials: Credentials, **kwargs) -> None:
        super().__init__(config, **kwargs)
        self.credentials = credentials
        self.last_bills_truncated = False

    def _call_billing(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload else b""
        signed = sign_request(
            self.credentials.access_key_id,
            self.credentials.secret_access_key,
            action,
            self.config.region,
            now=self.clock(),
            service=BILLING_SERVICE,
            version=BILLING_VERSION,
            body=body_bytes,
        )
        if not signed.url.startswith(f"https://{OPENAPI_HOST}/"):
            raise ProviderError("拒绝访问非官方火山引擎地址")
        body = require_dict(
            self._request_json(
                signed.method,
                signed.url,
                headers=signed.headers,
                data=signed.body,
                auth_hint="火山引擎 AK/SK 鉴权失败，请检查凭据与计费只读权限",
            ),
            f"火山引擎 {action}",
        )
        metadata = body.get("ResponseMetadata")
        err = metadata.get("Error") if isinstance(metadata, dict) else None
        if isinstance(err, dict):
            code = str(err.get("Code") or "")
            msg = str(err.get("Message") or "")
            detail = safe_error(code, msg)
            cat = classify_http_error(400, code, auth_parts=("auth", "denied", "signature", "forbidden"))
            if cat is AuthenticationError:
                raise AuthenticationError(f"AK/SK 鉴权失败：{detail}")
            if cat is TransientProviderError:
                raise TransientProviderError(f"火山引擎计费暂时不可用：{detail}")
            raise ProviderError(f"火山引擎计费错误：{detail}")
        return body

    def fetch_balance(self) -> MeteredBalance:
        body = self._call_billing("QueryBalanceAcct")
        result = body.get("Result") if isinstance(body.get("Result"), dict) else body
        currency = normalize_currency(result.get("Currency"), "CNY")
        available = optional_decimal(result.get("AvailableBalance"))
        cash = optional_decimal(result.get("CashBalance"))
        credit = optional_decimal(result.get("CreditLimit"))
        freeze = optional_decimal(result.get("FreezeAmount"))
        coupon = optional_decimal(result.get("CouponAmount", result.get("VoucherAmount")))

        points: list[PointsBalance] = []
        if coupon is not None and coupon > Decimal("0"):
            points.append(PointsBalance(label="代金券/赠金", remaining=coupon, unit=currency))
        if credit is not None and credit > Decimal("0"):
            points.append(PointsBalance(label="信用额度", remaining=credit, unit=currency))

        return MeteredBalance(
            currency=currency,
            total_available=available,
            cash_balance=cash,
            granted_balance=coupon,
            credit_balance=credit,
            frozen_balance=freeze,
            points=tuple(points),
            queried_at=self.clock(),
            is_available=(available > Decimal("0")) if available is not None else None,
        )

    def fetch_daily_bills(self, start_date: date, end_date: date) -> tuple[OfficialDailyBill, ...]:
        self.last_bills_truncated = False
        if end_date < start_date:
            return ()
        periods: list[str] = []
        y, m = start_date.year, start_date.month
        while (y, m) <= (end_date.year, end_date.month):
            periods.append(f"{y:04d}-{m:02d}")
            m += 1
            if m > 12:
                m = 1
                y += 1

        grouped_cost: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))
        grouped_orig: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))
        grouped_disc: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))
        grouped_grant: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))

        for period in periods:
            offset = 0
            limit = 100
            for page_idx in range(MAX_BILL_PAGES):
                req_payload: dict[str, Any] = {
                    "BillPeriod": period,
                    "Limit": limit,
                    "Offset": offset,
                }
                if start_date == end_date:
                    req_payload["ExpenseDate"] = start_date.isoformat()
                body = self._call_billing("ListSplitBillDetail", req_payload)
                result = body.get("Result") if isinstance(body.get("Result"), dict) else {}
                items = result.get("List") or result.get("Items") or []
                if not isinstance(items, list) or not items:
                    break
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    if not _is_ark_bill_item(item):
                        continue
                    raw_date = str(item.get("ExpenseDate") or item.get("BillingDate") or "")[:10]
                    if len(raw_date) != 10:
                        continue
                    if raw_date < start_date.isoformat() or raw_date > end_date.isoformat():
                        continue
                    model = str(item.get("ModelName") or item.get("Element") or item.get("Product") or "方舟按量")[:120]
                    curr = normalize_currency(item.get("Currency"), "CNY")
                    key = (raw_date, model, curr)
                    try:
                        cost_val = optional_decimal(item.get("PayableAmount")) or Decimal("0")
                        orig_val = optional_decimal(item.get("OriginalBillAmount")) or Decimal("0")
                        disc_val = optional_decimal(item.get("PreferentialBillAmount")) or Decimal("0")
                        grant_val = optional_decimal(item.get("CouponAmount")) or Decimal("0")
                    except ValueError:
                        continue
                    grouped_cost[key] += cost_val
                    grouped_orig[key] += orig_val
                    grouped_disc[key] += disc_val
                    grouped_grant[key] += grant_val
                if len(items) < limit:
                    break
                if page_idx == MAX_BILL_PAGES - 1:
                    self.last_bills_truncated = True
                    logger.warning(
                        "Volcengine split bill truncated at %d pages for period %s",
                        MAX_BILL_PAGES,
                        period,
                    )
                offset += limit

        bills: list[OfficialDailyBill] = []
        for (d_str, model, curr), cost in sorted(grouped_cost.items()):
            bills.append(
                OfficialDailyBill(
                    date=d_str,
                    account_id=self.config.account_id,
                    model=model,
                    usage=TokenUsageBreakdown(),
                    actual_cost=cost,
                    currency=curr,
                    original_cost=grouped_orig[(d_str, model, curr)],
                    discount_cost=grouped_disc[(d_str, model, curr)],
                    grant_offset=grouped_grant[(d_str, model, curr)],
                    source="volcengine_bill",
                )
            )
        return tuple(bills)

    def test_connection(self) -> str:
        bal = self.fetch_balance()
        avail = bal.effective_available
        return f"计费中心连接正常 · 可用余额 {bal.currency} {avail if avail is not None else '—'}"


def _is_ark_bill_item(item: dict[str, Any]) -> bool:
    haystack = " ".join(
        str(item.get(k) or "")
        for k in ("Product", "ProductZh", "BusinessMode", "Element", "ModelName")
    ).lower()
    return any(kw in haystack for kw in ARK_PRODUCT_KEYWORDS)
