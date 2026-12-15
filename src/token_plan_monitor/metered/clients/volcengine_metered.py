"""Volcengine Ark pay-as-you-go balance and split billing client."""
from __future__ import annotations

import json
import logging
import math
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

import requests

from ...core.models import (
    AuthenticationError,
    Credentials,
    NetworkError,
    ParseError,
    ProviderError,
    TransientProviderError,
    is_auth_error,
    safe_error,
)
from ...providers.http_common import parse_retry_after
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

BILLING_AUTH_HINT = "火山引擎 AK/SK 鉴权失败，请检查凭据与计费只读权限"
# Kept verbatim from the previous classification so existing auth codes keep
# their category (AuthFailure/AccessDenied/SignatureFailure/Forbidden).
BILLING_AUTH_ERROR_PARTS = ("auth", "denied", "signature", "forbidden")

# Fail-closed retry allowlists. Only these HTTP statuses and business error
# codes may surface as TransientProviderError. Any other business error,
# including a code this client has never seen, is a permanent ProviderError:
# classifying unknown permanent failures (InvalidParameter, AuthFailure,
# InvalidAccessKeyId.NotFound, ...) as transient would cause retry storms.
TRANSIENT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})
TRANSIENT_BILLING_ERROR_CODES = frozenset(
    {
        "throttling",
        "throttling.api",
        "throttling.user",
        "throttling.resource",
        "requestlimitexceeded",
        "internalerror",
        "internalerror.api",
        "serviceunavailable",
        "serviceunavailable.api",
        "serverbusy",
    }
)
RETRY_AFTER_BODY_KEYS = ("RetryAfter", "RetryAfterSeconds", "retry_after", "retry_after_seconds")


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
        # The response object itself is needed here: the business-error ladder
        # below must see both the HTTP status and Retry-After headers, which the
        # generic `_request_json` helper does not expose.
        try:
            response = self.session.request(
                method=signed.method,
                url=signed.url,
                headers=signed.headers,
                data=signed.body,
                timeout=self.timeout,
                verify=True,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise NetworkError(f"无法连接{self.service_name}，请检查网络或代理") from exc

        status = response.status_code
        retry_after = parse_retry_after(getattr(response, "headers", None))
        try:
            raw_body = response.json()
        except ValueError as exc:
            if status in (401, 403):
                raise AuthenticationError(BILLING_AUTH_HINT) from exc
            if status in TRANSIENT_HTTP_STATUSES:
                raise TransientProviderError(
                    f"{self.service_name}暂时不可用（HTTP {status}）", retry_after=retry_after
                ) from exc
            if not 200 <= status < 300:
                raise ProviderError(f"火山引擎 {action} 返回非 JSON 响应（HTTP {status}）") from exc
            raise ParseError(f"火山引擎 {action} 成功响应不是有效 JSON") from exc

        body = require_dict(raw_body, f"火山引擎 {action}")
        metadata = body.get("ResponseMetadata")
        err = metadata.get("Error") if isinstance(metadata, dict) else None
        if isinstance(err, dict):
            code = str(err.get("Code") or "")
            msg = str(err.get("Message") or "")
            detail = safe_error(code, msg)
            if status in (401, 403) or is_auth_error(code, BILLING_AUTH_ERROR_PARTS):
                raise AuthenticationError(f"AK/SK 鉴权失败：{detail}")
            # With a business code present, only the code allowlist may make it
            # transient; an unknown code fails closed even on a 5xx status. The
            # status allowlist only covers bodies that carry no code at all.
            if _is_transient_billing_code(code) or (not code and status in TRANSIENT_HTTP_STATUSES):
                body_retry_after = _numeric_retry_after(err, metadata, body)
                effective_retry_after = retry_after if retry_after is not None else body_retry_after
                raise TransientProviderError(
                    f"火山引擎计费暂时不可用：{detail}", retry_after=effective_retry_after
                )
            raise ProviderError(f"火山引擎计费错误：{detail}")

        if status in (401, 403):
            raise AuthenticationError(BILLING_AUTH_HINT)
        if status in TRANSIENT_HTTP_STATUSES:
            raise TransientProviderError(
                f"{self.service_name}暂时不可用（HTTP {status}）", retry_after=retry_after
            )
        if not 200 <= status < 300:
            raise ProviderError(f"火山引擎计费错误（HTTP {status}）")
        return body

    def fetch_balance(self) -> MeteredBalance:
        body = self._call_billing("QueryBalanceAcct")
        raw_result = body.get("Result")
        result: dict[str, Any] = raw_result if isinstance(raw_result, dict) else body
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
            page_idx = 0
            while page_idx < MAX_BILL_PAGES:
                req_payload: dict[str, Any] = {
                    "BillPeriod": period,
                    "Limit": limit,
                    "Offset": offset,
                }
                if start_date == end_date:
                    req_payload["ExpenseDate"] = start_date.isoformat()
                body = self._call_billing("ListSplitBillDetail", req_payload)
                raw_result = body.get("Result")
                result: dict[str, Any] = raw_result if isinstance(raw_result, dict) else {}
                items = _result_items(result)
                has_more = _result_has_more(result, offset, len(items), limit)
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
                if not has_more:
                    break
                if page_idx == MAX_BILL_PAGES - 1:
                    self.last_bills_truncated = True
                    logger.warning(
                        "Volcengine split bill truncated at %d pages for period %s",
                        MAX_BILL_PAGES,
                        period,
                    )
                    break
                offset += limit
                page_idx += 1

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


def _is_transient_billing_code(code: str) -> bool:
    """True only for the explicit allowlist of retryable business codes."""
    return code.strip().lower() in TRANSIENT_BILLING_ERROR_CODES


def _numeric_retry_after(*sources: Any) -> float | None:
    """First finite, non-negative retry delay advertised by the error body."""
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in RETRY_AFTER_BODY_KEYS:
            if key not in source:
                continue
            value = source[key]
            if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                continue
            try:
                seconds = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(seconds) and seconds >= 0:
                return seconds
    return None


def _result_items(result: dict[str, Any]) -> list[Any]:
    items = result.get("List") or result.get("Items") or []
    return items if isinstance(items, list) else []


def _result_int(result: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        value = result.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and value >= 0:
            return value
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
    return None


def _result_bool(result: dict[str, Any], *keys: str) -> bool | None:
    for key in keys:
        value = result.get(key)
        if isinstance(value, bool):
            return value
    return None


def _result_has_more(result: dict[str, Any], offset: int, item_count: int, limit: int) -> bool:
    """Continue based on the API's explicit page/total metadata.

    An empty page is not an end-of-data signal: split-bill rows can have
    settlement gaps, and breaking there would drop every later page while the
    metadata still reports more. Item length is only a fallback for responses
    that carry no page metadata at all (the historical behaviour).
    """
    has_next = _result_bool(result, "HasNext", "HasMore")
    if has_next is not None:
        return has_next
    total_pages = _result_int(result, "TotalPage", "TotalPages", "PageCount")
    if total_pages is not None:
        current_page = (offset // limit) + 1 if limit > 0 else 1
        return current_page < total_pages
    total_count = _result_int(result, "TotalCount", "Total")
    if total_count is not None:
        return offset + item_count < total_count
    return item_count >= limit


def _is_ark_bill_item(item: dict[str, Any]) -> bool:
    haystack = " ".join(
        str(item.get(k) or "")
        for k in ("Product", "ProductZh", "BusinessMode", "Element", "ModelName")
    ).lower()
    return any(kw in haystack for kw in ARK_PRODUCT_KEYWORDS)
