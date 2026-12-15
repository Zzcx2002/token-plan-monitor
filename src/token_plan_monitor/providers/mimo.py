"""Xiaomi MiMo Token Plan quota client (GET /v1/platform/token_plan)."""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import requests

from ..core.models import (
    PROVIDER_XIAOMI_MIMO,
    AuthenticationError,
    ConfigurationError,
    Credentials,
    NoActivePlanError,
    ParseError,
    ProviderError,
    QuotaWindow,
    Settings,
    TransientProviderError,
    UsageSnapshot,
    classify_http_error,
    decode_json,
    parse_reset_time,
    safe_error,
    validate_region,
)
from .http_common import (
    DEFAULT_TIMEOUT,
    close_session,
    optional_number,
    parse_retry_after,
    request_with_keepalive_retry,
)

MIMO_TOKEN_PLAN_HOSTS: dict[str, str] = {
    "cn": "token-plan-cn.xiaomimimo.com",
    "sgp": "token-plan-sgp.xiaomimimo.com",
    "ams": "token-plan-ams.xiaomimimo.com",
}
MIMO_TOKEN_PLAN_PATH = "/v1/platform/token_plan"
LONG_CYCLE_THRESHOLD_DAYS = 45

AUTH_ERROR_PARTS = (
    "auth",
    "unauthorized",
    "invalid_api_key",
    "invalid_key",
    "permission",
    "forbidden",
    "expired",
    "invalid_token",
    "expired_token",
    "token_invalid",
    "token_expired",
)
NO_PLAN_ERROR_PARTS = (
    "not_found",
    "notfound",
    "no_active_plan",
    "no_subscription",
    "nosubscription",
    "plan_not_found",
    "token_plan_not_found",
)

_PLAN_CODE_LABELS = {
    "lite": "Lite",
    "pro": "Pro",
    "max": "Max",
    "ultra": "Ultra",
}


def _format_plan_name(plan_code: Any) -> str:
    if not isinstance(plan_code, str):
        return "Token Plan"
    code = plan_code.strip()
    if not code:
        return "Token Plan"
    mapped = _PLAN_CODE_LABELS.get(code.lower())
    if mapped:
        return f"Token Plan {mapped}"
    if code.isascii() and code.islower():
        return f"Token Plan {code.title()}"
    return f"Token Plan {code}"


def parse_token_plan_snapshot(body: dict[str, Any], queried_at: datetime) -> UsageSnapshot:
    """Parse Xiaomi MiMo ``/v1/platform/token_plan`` payload into a ``UsageSnapshot``."""
    raw_data = body.get("data")
    payload: dict[str, Any] = raw_data if isinstance(raw_data, dict) else body
    plan_code = payload.get("plan_code")
    quota_obj = payload.get("quota")
    if quota_obj is None:
        if not plan_code:
            raise NoActivePlanError("当前账号暂无有效的 MiMo Token Plan 订阅")
        raise ParseError("小米 MiMo Token Plan 响应缺少 quota 字段")
    if not isinstance(quota_obj, dict):
        raise ParseError("小米 MiMo Token Plan quota 字段格式无效")

    total = optional_number(quota_obj.get("total_credits"))
    used = optional_number(quota_obj.get("used_credits"))
    remaining = optional_number(quota_obj.get("remaining_credits"))

    if total is None or total < 0:
        raise ParseError("小米 MiMo Token Plan 缺少有效的 total_credits")
    if used is None and remaining is not None:
        used = max(0.0, total - remaining)
    if used is None or used < 0:
        raise ParseError("小米 MiMo Token Plan 缺少有效的 used_credits")

    if total == 0:
        if not plan_code and used == 0:
            raise NoActivePlanError("当前账号暂无有效的 MiMo Token Plan 订阅")
        used_percent = 100.0 if used > 0 else 0.0
    else:
        used_percent = (used / total) * 100.0

    raw_period = payload.get("period")
    period: dict[str, Any] = raw_period if isinstance(raw_period, dict) else {}
    try:
        start_at = parse_reset_time(period.get("start_at"))
    except ParseError:
        start_at = None
    end_at = parse_reset_time(period.get("end_at"))
    label: str | None = None
    if (
        start_at is not None
        and end_at is not None
        and (end_at - start_at).total_seconds() > LONG_CYCLE_THRESHOLD_DAYS * 86400
    ):
        label = "当前周期"

    return UsageSnapshot(
        plan_type="token_plan",
        plan_name=_format_plan_name(plan_code),
        queried_at=queried_at,
        windows=(
            QuotaWindow(
                kind="monthly",
                used_percent=used_percent,
                reset_at=end_at,
                quota=total,
                used=used,
                label=label,
            ),
        ),
    )


class XiaomiMiMoTokenPlanClient:
    """Read-only client for Xiaomi MiMo Token Plan (``tp-...`` / ``ttp-...``)."""

    def __init__(
        self,
        settings: Settings,
        credentials: Credentials | None,
        session: Any = None,
        timeout: float | tuple[float, float] = DEFAULT_TIMEOUT,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self.credentials = credentials
        self.session = session or requests.Session()
        self.timeout = timeout
        self.clock = clock or (lambda: datetime.now(UTC))

    def close(self) -> None:
        close_session(self.session)

    def _endpoint_url(self) -> str:
        region = validate_region(PROVIDER_XIAOMI_MIMO, self.settings.region)
        host = MIMO_TOKEN_PLAN_HOSTS[region]
        return f"https://{host}{MIMO_TOKEN_PLAN_PATH}"

    def _api_key(self) -> str:
        key = self.credentials.secret_access_key.strip() if self.credentials is not None else ""
        if not key:
            raise ConfigurationError("小米 MiMo Token Plan API Key 未配置")
        return key

    def _request_token_plan(self) -> dict[str, Any]:
        url = self._endpoint_url()
        api_key = self._api_key()
        response = request_with_keepalive_retry(
            self.session,
            method="GET",
            url=url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            },
            timeout=self.timeout,
            error_message="无法连接小米 MiMo Token Plan 接口，请检查网络或代理设置",
        )
        if 300 <= response.status_code < 400:
            raise ProviderError("小米 MiMo 接口返回非预期重定向，已拒绝转发凭据")

        retry_after = parse_retry_after(getattr(response, "headers", None))
        auth_hint = (
            "小米 MiMo Token Plan API Key 无效或地域不匹配"
            "（请确认使用 tp-… / ttp-… 套餐 Key 且地域与购买集群一致）"
        )
        body = decode_json(
            response,
            service="小米 MiMo",
            what="Token Plan 套餐余量",
            auth_hint=auth_hint,
            retry_after=retry_after,
        )
        if not isinstance(body, dict):
            raise ParseError("小米 MiMo Token Plan 响应结构无效")

        raw_err = body.get("error")
        err_obj = raw_err if isinstance(raw_err, dict) else None
        raw_top_code = body.get("code")
        data_obj = body.get("data") if isinstance(body.get("data"), dict) else None
        has_quota = body.get("quota") is not None or (
            data_obj is not None and data_obj.get("quota") is not None
        )
        ok_codes: tuple[Any, ...] = (
            (None, 0, "0", "", "OK", "ok", 200, "200")
            if data_obj is not None
            else (None, 0, "0", "", "OK", "ok")
        )
        has_nonzero_top_code = raw_top_code not in ok_codes and not has_quota
        has_str_err = isinstance(raw_err, str) and bool(raw_err.strip())
        if response.status_code >= 400 or err_obj or has_str_err or has_nonzero_top_code:
            src = err_obj or body
            raw_code = src.get("code") or src.get("type") or ""
            raw_msg = (
                raw_err
                if has_str_err
                else (src.get("message") or src.get("msg") or "")
            )
            code = str(raw_code).strip()
            message = str(raw_msg).strip()
            detail = safe_error(code, message)
            if response.status_code in (401, 403):
                raise AuthenticationError(f"{auth_hint}（{detail}）" if detail else auth_hint)
            combined = f"{code} {message}".lower()
            if response.status_code == 404 or any(part in combined for part in NO_PLAN_ERROR_PARTS):
                raise NoActivePlanError("当前账号在所选地域暂无有效的 MiMo Token Plan 订阅")
            exc_cls = classify_http_error(response.status_code, code, auth_parts=AUTH_ERROR_PARTS)
            if exc_cls is AuthenticationError:
                raise AuthenticationError(f"{auth_hint}（{detail}）" if detail else auth_hint)
            if exc_cls is TransientProviderError:
                raise TransientProviderError(
                    f"小米 MiMo 接口暂时不可用（{response.status_code}）：{detail}",
                    retry_after=retry_after,
                )
            raise ProviderError(f"小米 MiMo 接口返回错误（{response.status_code}）：{detail}")

        return body

    def query(self) -> UsageSnapshot:
        return parse_token_plan_snapshot(self._request_token_plan(), self.clock())

    def query_all(self, *, plan_scope: str = "all") -> list[UsageSnapshot]:
        if plan_scope not in ("all", "token_plan"):
            raise ConfigurationError(f"小米 MiMo 不支持套餐范围：{plan_scope}")
        return [self.query()]
