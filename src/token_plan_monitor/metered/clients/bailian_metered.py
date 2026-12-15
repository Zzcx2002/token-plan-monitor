"""Alibaba Cloud Bailian pay-as-you-go balance & BSS instance bill client."""
from __future__ import annotations

import logging
import re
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
from ...providers.aliyun_signer import (
    BSS_API_VERSION,
    BSS_HOST,
    OFFICIAL_HOSTS,
    canonical_query,
    sign_request,
)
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

BAILIAN_PRODUCT_KEYWORDS = ("bailian", "dashscope", "百炼", "modelstudio", "sfm_bailian")
MAX_BILL_PAGES = 50


def _parse_bss_amount(value: Any) -> Decimal | None:
    if isinstance(value, str):
        # BSS sometimes returns "1,234.56" formatted with commas
        value = value.replace(",", "")
    return optional_decimal(value)


class BailianMeteredClient(BaseHttpMeteredClient):
    service_name = "阿里云 BSS"

    def __init__(self, config: MeteredAccountConfig, credentials: Credentials, **kwargs) -> None:
        super().__init__(config, **kwargs)
        self.credentials = credentials
        self.last_bills_truncated = False

    def _call_bss(self, action: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        query = canonical_query(params)
        signed = sign_request(
            self.credentials.access_key_id,
            self.credentials.secret_access_key,
            host=BSS_HOST,
            path="/",
            action=action,
            version=BSS_API_VERSION,
            query=query,
            method="POST",
            now=self.clock(),
        )
        if f"https://{BSS_HOST}" not in {f"https://{h}" for h in OFFICIAL_HOSTS}:
            raise ProviderError("拒绝访问非官方阿里云地址")
        body = require_dict(
            self._request_json(
                signed.method,
                signed.url,
                headers=signed.headers,
                data=signed.body,
                auth_hint="阿里云 AK/SK 鉴权失败（请确认已授予 AliyunBSSReadOnlyAccess 只读策略）",
            ),
            f"阿里云 {action}",
        )
        if body.get("Success") is False:
            code = str(body.get("Code") or "")
            msg = str(body.get("Message") or "未知错误")
            detail = safe_error(code, msg)
            cat = classify_http_error(
                400,
                code,
                auth_parts=("auth", "denied", "signature", "forbidden", "invalidaccesskey", "accesskey"),
            )
            if cat is AuthenticationError:
                raise AuthenticationError(f"阿里云 AK/SK 鉴权失败：{detail}")
            if cat is TransientProviderError:
                raise TransientProviderError(f"阿里云 BSS 暂时不可用：{detail}")
            raise ProviderError(f"阿里云 BSS 错误：{detail}")
        return body

    def fetch_balance(self) -> MeteredBalance:
        body = self._call_bss("QueryAccountBalance")
        raw_data = body.get("Data")
        data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else body
        currency = normalize_currency(data.get("Currency"), "CNY")
        available = _parse_bss_amount(data.get("AvailableAmount"))
        cash = _parse_bss_amount(data.get("AvailableCashAmount"))
        credit = _parse_bss_amount(data.get("CreditAmount"))
        mybank = _parse_bss_amount(data.get("MybankCreditAmount"))
        quota_credit = (credit or Decimal("0")) + (mybank or Decimal("0"))

        points: list[PointsBalance] = []
        if quota_credit > Decimal("0"):
            points.append(PointsBalance(label="信用额度", remaining=quota_credit, unit=currency))

        return MeteredBalance(
            currency=currency,
            total_available=available,
            cash_balance=cash,
            credit_balance=quota_credit if quota_credit > Decimal("0") else None,
            points=tuple(points),
            queried_at=self.clock(),
            is_available=(available > Decimal("0")) if available is not None else None,
        )

    def fetch_daily_bills(self, start_date: date, end_date: date) -> tuple[OfficialDailyBill, ...]:
        self.last_bills_truncated = False
        if end_date < start_date:
            return ()
        cycles: list[str] = []
        cur_y, cur_m = start_date.year, start_date.month
        while (cur_y, cur_m) <= (end_date.year, end_date.month):
            cycles.append(f"{cur_y:04d}-{cur_m:02d}")
            cur_m += 1
            if cur_m > 12:
                cur_m = 1
                cur_y += 1

        grouped_cost: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))
        grouped_orig: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))
        grouped_disc: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))
        grouped_grant: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal("0"))

        for cycle in cycles:
            next_token = ""
            seen_tokens: set[str] = set()
            for page_idx in range(MAX_BILL_PAGES):  # Bounded pagination guard
                params: dict[str, str] = {
                    "BillingCycle": cycle,
                    "Granularity": "DAILY",
                    "MaxResults": "300",
                }
                if start_date == end_date:
                    params["BillingDate"] = start_date.isoformat()
                if next_token:
                    params["NextToken"] = next_token
                body = self._call_bss("DescribeInstanceBill", params)
                raw_data = body.get("Data")
                data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
                items = data.get("Items")
                if not isinstance(items, list):
                    break
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    if not _is_bailian_bill_item(item):
                        continue
                    b_date = str(item.get("BillingDate") or "")[:10]
                    if len(b_date) != 10:
                        continue
                    if b_date < start_date.isoformat() or b_date > end_date.isoformat():
                        continue
                    model = _normalize_bailian_model(item)
                    curr = normalize_currency(item.get("Currency"), "CNY")
                    key = (b_date, model, curr)
                    try:
                        cost_val = _parse_bss_amount(item.get("PretaxAmount")) or Decimal("0")
                        orig_val = _parse_bss_amount(item.get("PretaxGrossAmount")) or Decimal("0")
                        disc_val = _parse_bss_amount(item.get("InvoiceDiscount")) or Decimal("0")
                        grant_val = _parse_bss_amount(item.get("DeductedByCoupons")) or Decimal("0")
                    except ValueError:
                        continue
                    grouped_cost[key] += cost_val
                    grouped_orig[key] += orig_val
                    grouped_disc[key] += disc_val
                    grouped_grant[key] += grant_val
                next_token = str(data.get("NextToken") or "").strip()
                if not next_token:
                    break
                if next_token in seen_tokens:
                    self.last_bills_truncated = True
                    logger.warning(
                        "Bailian instance bill repeated NextToken for cycle %s",
                        cycle,
                    )
                    break
                seen_tokens.add(next_token)
                if page_idx == MAX_BILL_PAGES - 1:
                    self.last_bills_truncated = True
                    logger.warning(
                        "Bailian instance bill truncated at %d pages for cycle %s",
                        MAX_BILL_PAGES,
                        cycle,
                    )

        bills: list[OfficialDailyBill] = []
        for (b_date, model, curr), cost in sorted(grouped_cost.items()):
            bills.append(
                OfficialDailyBill(
                    date=b_date,
                    account_id=self.config.account_id,
                    model=model,
                    usage=TokenUsageBreakdown(),
                    actual_cost=cost,
                    currency=curr,
                    original_cost=grouped_orig[(b_date, model, curr)],
                    discount_cost=grouped_disc[(b_date, model, curr)],
                    grant_offset=grouped_grant[(b_date, model, curr)],
                    source="aliyun_bss",
                )
            )
        return tuple(bills)

    def test_connection(self) -> str:
        bal = self.fetch_balance()
        avail = bal.effective_available
        return f"BSS 连接正常 · 可用余额 {bal.currency} {avail if avail is not None else '—'}"


def _is_bailian_bill_item(item: dict[str, Any]) -> bool:
    haystack = " ".join(
        str(item.get(k) or "")
        for k in ("ProductCode", "ProductName", "ProductDetail", "PipCode")
    ).lower()
    return any(kw in haystack for kw in BAILIAN_PRODUCT_KEYWORDS)


def _normalize_bailian_model(item: dict[str, Any]) -> str:
    raw = str(item.get("InstanceConfig") or item.get("ProductDetail") or item.get("ProductName") or "").strip()
    if not raw:
        return "百炼按量"
    match = re.search(r"(?:^|[;\s,])(?:model|modelname|模型)\s*[:=]\s*([^;,\s]+)", raw, re.IGNORECASE)
    if match:
        candidate = match.group(1).strip()
    else:
        candidate = raw.split(";", 1)[0].strip()
        candidate = re.sub(r"\s*[\(（][^\)）]*[\)）]\s*$", "", candidate).strip()
        for prefix in ("百炼-", "dashscope-", "dashscope:", "bailian-", "bailian:"):
            if candidate.lower().startswith(prefix):
                candidate = candidate[len(prefix) :].strip()
                break
    return (candidate or raw).lower()[:120]
