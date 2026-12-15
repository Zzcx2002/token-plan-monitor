"""Xiaomi MiMo Official balance and daily billing client."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from ...core.models import (
    AuthenticationError,
    ConfigurationError,
    ParseError,
    ProviderError,
    classify_http_error,
    safe_error,
)
from ..models import (
    MeteredAccountConfig,
    MeteredBalance,
    OfficialDailyBill,
    PointsBalance,
    TokenUsageBreakdown,
    normalize_currency,
    optional_decimal,
    parse_decimal,
)
from .base import BaseHttpMeteredClient, require_dict

MIMO_BALANCE_URL = "https://api.xiaomimimo.com/v1/platform/balance"
MIMO_DAILY_BILL_URL = "https://api.xiaomimimo.com/v1/platform/billing/daily"
MAX_DAILY_SPAN_DAYS = 31
MAX_BILL_PAGES = 20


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

    def _check_error_envelope(
        self,
        raw: dict[str, Any],
        *,
        context: str,
        payload_keys: tuple[str, ...],
        allow_list_data: bool = False,
    ) -> dict[str, Any] | None:
        raw_err = raw.get("error")
        raw_code = raw.get("code")
        raw_data = raw.get("data")
        data_obj = raw_data if isinstance(raw_data, dict) else None
        has_payload = (allow_list_data and isinstance(raw_data, list)) or any(
            key in raw or (data_obj is not None and key in data_obj)
            for key in payload_keys
        )
        ok_codes: tuple[Any, ...] = (
            (None, 0, "0", "", "OK", "ok", 200, "200")
            if has_payload
            else (None, 0, "0", "", "OK", "ok")
        )
        if raw_err or (raw_code not in ok_codes and not has_payload):
            err_src = raw_err if isinstance(raw_err, dict) else raw
            code = str(err_src.get("code") or err_src.get("type") or "")
            msg = raw_err if isinstance(raw_err, str) else str(err_src.get("message") or err_src.get("msg") or "")
            detail = safe_error(code, msg)
            if classify_http_error(200, code, auth_parts=("auth", "invalid_api_key", "invalid_key", "unauthorized")) is AuthenticationError:
                raise AuthenticationError(f"小米 MiMo {context}鉴权失败：{detail}")
            raise ProviderError(f"小米 MiMo {context}接口返回错误：{detail}")
        return data_obj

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
        data_obj = self._check_error_envelope(
            raw,
            context="余额",
            payload_keys=("balance_infos", "total_available", "available_balance", "total_balance", "cash_balance", "cash"),
        )

        preferred = normalize_currency(self.config.currency, "CNY")
        raw_is_available = raw.get("is_available")

        if raw.get("balance_infos") is not None or (data_obj is not None and data_obj.get("balance_infos") is not None):
            raw_infos = raw.get("balance_infos")
            if raw_infos is not None:
                infos = raw_infos
            elif data_obj is not None:
                infos = data_obj.get("balance_infos")
            else:
                infos = None
            if not isinstance(infos, list) or not infos:
                raise ParseError("小米 MiMo 余额响应缺少 balance_infos")
            chosen = next(
                (
                    item
                    for item in infos
                    if isinstance(item, dict) and normalize_currency(item.get("currency"), "") == preferred
                ),
                infos[0],
            )
            if not isinstance(chosen, dict):
                raise ParseError("小米 MiMo balance_infos 条目格式无效")
            other_infos = [item for item in infos if isinstance(item, dict) and item is not chosen]
        else:
            chosen = data_obj if data_obj is not None else raw
            other_infos = []

        currency = normalize_currency(chosen.get("currency"), preferred)
        try:
            total = optional_decimal(
                _first_present(chosen, "total_available", "available_balance", "total_balance")
            )
            cash = optional_decimal(_first_present(chosen, "cash_balance", "cash", "topped_up_balance"))
            granted = optional_decimal(
                _first_present(chosen, "gift_balance", "granted_balance", "grant_balance", "voucher_balance")
            )
            credit = optional_decimal(
                _first_present(chosen, "credit_available", "credit_balance", "credit_limit")
            )
            frozen = optional_decimal(_first_present(chosen, "frozen_balance", "frozen"))
            raw_points = optional_decimal(_first_present(chosen, "points", "point_balance"))
        except ValueError as exc:
            raise ParseError("小米 MiMo 余额数值格式无效") from exc

        if all(v is None for v in (total, cash, granted, credit, frozen, raw_points)):
            raise ParseError("小米 MiMo 余额响应缺少有效金额字段")

        points: list[PointsBalance] = []
        if granted is not None and granted > Decimal("0"):
            points.append(PointsBalance(label="赠金余额", remaining=granted, unit=currency))
        if credit is not None and credit > Decimal("0"):
            points.append(PointsBalance(label="授信额度", remaining=credit, unit=currency))
        if raw_points is not None and raw_points > Decimal("0"):
            points.append(PointsBalance(label="平台积分", remaining=raw_points, unit="积分"))
        for item in other_infos:
            other_curr = normalize_currency(item.get("currency"), "")
            try:
                other_total = optional_decimal(
                    _first_present(item, "total_available", "available_balance", "total_balance")
                )
            except ValueError:
                other_total = None
            if other_curr and other_total is not None and other_total > Decimal("0"):
                points.append(
                    PointsBalance(label=f"{other_curr} 余额", remaining=other_total, unit=other_curr)
                )

        if isinstance(raw_is_available, bool):
            is_available: bool | None = raw_is_available
        elif data_obj is not None and isinstance(data_obj.get("is_available"), bool):
            is_available = data_obj["is_available"]
        elif isinstance(chosen.get("is_available"), bool):
            is_available = chosen["is_available"]
        else:
            avail_parts = [v for v in (cash, granted, credit) if v is not None]
            effective = total if total is not None else (sum(avail_parts, Decimal("0")) if avail_parts else None)
            is_available = (effective > Decimal("0")) if effective is not None else None

        return MeteredBalance(
            currency=currency,
            total_available=total,
            cash_balance=cash,
            granted_balance=granted,
            credit_balance=credit,
            frozen_balance=frozen,
            points=tuple(points),
            queried_at=self.clock(),
            is_available=is_available,
        )

    def fetch_daily_bills(self, start_date: date, end_date: date) -> tuple[OfficialDailyBill, ...]:
        self.last_bills_truncated = False
        if end_date < start_date:
            return ()
        bills: list[OfficialDailyBill] = []
        start_str = start_date.isoformat()
        end_str = end_date.isoformat()
        seen_fingerprints: set[tuple[Any, ...]] = set()
        cursor = start_date
        while cursor <= end_date:
            chunk_end = min(end_date, cursor + timedelta(days=MAX_DAILY_SPAN_DAYS - 1))
            page = 1
            next_cursor = ""
            seen_cursors: set[str] = set()
            for page_idx in range(MAX_BILL_PAGES):
                params: dict[str, Any] = {
                    "start_date": cursor.isoformat(),
                    "end_date": chunk_end.isoformat(),
                }
                if next_cursor:
                    params["cursor"] = next_cursor
                elif page > 1:
                    params["page"] = page
                raw = require_dict(
                    self._request_json(
                        "GET",
                        MIMO_DAILY_BILL_URL,
                        headers=self._headers(),
                        params=params,
                        auth_hint="小米 MiMo 日账单查询鉴权失败",
                    ),
                    "小米 MiMo 日账单",
                )
                self._check_error_envelope(
                    raw,
                    context="日账单",
                    payload_keys=("items", "records", "list", "daily_bills"),
                    allow_list_data=True,
                )
                page_rows = _parse_mimo_daily_rows(raw, self.config.account_id)
                if not page_rows:
                    break
                new_on_page = 0
                for row in page_rows:
                    fingerprint = _bill_fingerprint(row)
                    if fingerprint in seen_fingerprints:
                        continue
                    seen_fingerprints.add(fingerprint)
                    new_on_page += 1
                    if start_str <= row.date <= end_str:
                        bills.append(row)
                next_cursor, has_more = _mimo_next_page(raw, page)
                if new_on_page == 0 and (not has_more or next_cursor in seen_cursors):
                    break
                if not has_more:
                    break
                if next_cursor:
                    if next_cursor in seen_cursors:
                        break
                    seen_cursors.add(next_cursor)
                if page_idx == MAX_BILL_PAGES - 1:
                    self.last_bills_truncated = True
                page += 1
            cursor = chunk_end + timedelta(days=1)
        return tuple(bills)

    def test_connection(self) -> str:
        bal = self.fetch_balance()
        avail = bal.effective_available
        return f"连接正常 · 可用余额 {bal.currency} {avail if avail is not None else '—'}"


def _decimal_key(value: Decimal | None) -> str:
    """Exponent-insensitive numeric key: Decimal(\"1.0\") and Decimal(\"1.00\") collide.

    Upstream may serialize the same amount with varying trailing zeros across
    pages; str() would give them distinct fingerprints and double-count.
    """
    if value is None:
        return ""
    return format(value.normalize(), "f")


def _bill_fingerprint(row: OfficialDailyBill) -> tuple[Any, ...]:
    """Stable identity for one official daily bill row (used to dedupe pages)."""
    return (
        row.date,
        row.model,
        row.currency,
        _decimal_key(row.actual_cost),
        _decimal_key(row.original_cost),
        _decimal_key(row.discount_cost),
        _decimal_key(row.grant_offset),
        row.usage.input_tokens,
        row.usage.output_tokens,
        row.usage.cache_read_tokens,
        row.usage.cache_write_tokens,
        row.usage.reasoning_tokens,
        row.usage.requests,
    )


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
    for line_no, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ParseError(f"小米 MiMo 日账单第 {line_no} 行结构无效")
        raw_date = str(item.get("date") or item.get("bill_date") or item.get("day") or "")[:10]
        try:
            date.fromisoformat(raw_date)
        except (ValueError, TypeError) as exc:
            raise ParseError(f"小米 MiMo 日账单第 {line_no} 行日期无效") from exc
        model = str(item.get("model") or item.get("model_name") or item.get("product") or "all")
        currency = normalize_currency(item.get("currency"), "CNY")
        try:
            actual = optional_decimal(
                _first_present(
                    item,
                    "final_paid_amount",
                    "actual_amount",
                    "payable_amount",
                    "real_amount",
                    "amount",
                )
            )
            if actual is None:
                actual = Decimal("0")
            original = optional_decimal(_first_present(item, "original_amount", "total_amount"))
            discount = optional_decimal(_first_present(item, "discount_amount", "deduct_amount"))
            grant = optional_decimal(
                _first_present(item, "gift_amount", "grant_amount", "voucher_amount", "granted_amount")
            )

            in_tok = _int_field(item, "input_tokens", "prompt_tokens")
            cache_read = _int_field(item, "cache_read_tokens", "cached_tokens", "cache_hit_tokens")
            if "prompt_tokens" in item and item.get("input_tokens") is None and cache_read <= in_tok:
                in_tok -= cache_read

            usage = TokenUsageBreakdown(
                input_tokens=in_tok,
                output_tokens=_int_field(item, "output_tokens", "completion_tokens"),
                cache_read_tokens=cache_read,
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
        except (ValueError, TypeError, KeyError) as exc:
            raise ParseError(f"小米 MiMo 日账单第 {line_no} 行数值无效") from exc
    return rows


def _mimo_next_page(body: dict[str, Any], current_page: int) -> tuple[str, bool]:
    raw_container = body.get("data")
    container: dict[str, Any] = raw_container if isinstance(raw_container, dict) else body
    if container.get("has_more") is False:
        return "", False
    next_cursor = str(container.get("next_cursor") or "").strip()
    if next_cursor:
        return next_cursor, True
    if container.get("has_more") is True:
        return "", True
    total_pages = container.get("total_pages")
    if isinstance(total_pages, int) and not isinstance(total_pages, bool) and current_page < total_pages:
        return "", True
    return "", False


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _int_field(item: dict[str, Any], *keys: str) -> int:
    for key in keys:
        val = item.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            return val
        if isinstance(val, str) and val.strip().isdigit():
            return int(val.strip())
    return 0
