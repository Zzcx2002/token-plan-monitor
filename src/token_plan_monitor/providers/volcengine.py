from __future__ import annotations

import logging
import math
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import requests

from ..core.models import (
    AuthenticationError,
    ConfigurationError,
    Credentials,
    NetworkError,
    NoActivePlanError,
    ParseError,
    ProviderError,
    QueryError,
    QuotaWindow,
    Settings,
    TransientProviderError,
    UsageSnapshot,
    classify_http_error,
    decode_json,
    parse_reset_time,
    safe_error,
)
from .volcengine_signer import OPENAPI_HOST, sign_request

logger = logging.getLogger(__name__)

AGENT_WINDOWS = (
    ("AFPFiveHour", "five_hour"),
    ("AFPWeekly", "weekly"),
    ("AFPMonthly", "monthly"),
)
WINDOW_ALIASES = {
    "session": "five_hour",
    "5h": "five_hour",
    "fivehour": "five_hour",
    "five_hour": "five_hour",
    "rolling_5h": "five_hour",
    "weekly": "weekly",
    "week": "weekly",
    "7d": "weekly",
    "monthly": "monthly",
    "month": "monthly",
}
AUTH_ERROR_PARTS = (
    "auth",
    "signature",
    "accessdenied",
    "denied",
    "unauthorized",
    "forbidden",
    "credential",
    "token",
)


class VolcengineClient:
    def __init__(
        self,
        settings: Settings,
        credentials: Credentials,
        session: Any = None,
        timeout: float = 15,
        clock: Callable[[], datetime] | None = None,
    ):
        self.settings = settings
        self.credentials = credentials
        self.session = session or requests.Session()
        self.timeout = timeout
        self.clock = clock or (lambda: datetime.now(UTC))

    def close(self) -> None:
        """Release the HTTP session when the monitor retires this client."""
        close = getattr(self.session, "close", None)
        if callable(close):
            close()

    def _query_agent(self) -> UsageSnapshot | None:
        agent_body = self._call("GetAFPUsage")
        result = _result(agent_body)
        agent_windows = parse_agent_windows(result)
        if not agent_windows:
            return None
        plan_type = result.get("PlanType")
        suffix = plan_type.strip() if isinstance(plan_type, str) else ""
        plan_name = f"Agent Plan {suffix}".strip()
        return UsageSnapshot(
            plan_type="agent_plan",
            plan_name=plan_name,
            queried_at=self.clock(),
            windows=agent_windows,
        )

    def _query_coding(self) -> UsageSnapshot | None:
        coding_body = self._call("GetCodingPlanUsage")
        coding_windows = parse_coding_windows(_result(coding_body))
        if not coding_windows:
            return None
        return UsageSnapshot(
            plan_type="coding_plan",
            plan_name="Coding Plan",
            queried_at=self.clock(),
            windows=coding_windows,
        )

    def query(self) -> UsageSnapshot:
        agent = self._query_agent()
        if agent is not None:
            return agent
        coding = self._query_coding()
        if coding is None:
            raise NoActivePlanError("未找到有效的 Agent Plan 或 Coding Plan 套餐")
        return coding

    def query_all(self, *, plan_scope: str = "all") -> list[UsageSnapshot]:
        if plan_scope == "agent_plan":
            agent = self._query_agent()
            if agent is None:
                raise NoActivePlanError("未找到有效的 Agent Plan 套餐")
            return [agent]
        if plan_scope == "coding_plan":
            coding = self._query_coding()
            if coding is None:
                raise NoActivePlanError("未找到有效的 Coding Plan 套餐")
            return [coding]
        if plan_scope != "all":
            raise ConfigurationError(f"火山方舟不支持套餐范围：{plan_scope}")

        snapshots: list[UsageSnapshot] = []
        first_error: QueryError | None = None
        try:
            agent = self._query_agent()
            if agent is not None:
                snapshots.append(agent)
        except NoActivePlanError:
            pass
        except ProviderError as exc:
            if _is_no_plan_provider_error(exc):
                first_error = exc
            else:
                raise
        except AuthenticationError as exc:
            if _is_permission_denied_auth_error(exc):
                first_error = exc
            else:
                raise

        try:
            coding = self._query_coding()
            if coding is not None:
                snapshots.append(coding)
        except NoActivePlanError:
            pass
        except ProviderError as exc:
            if snapshots:
                if not _is_no_plan_provider_error(exc):
                    logger.warning("火山方舟 Coding Plan 查询失败（%s），仅保留已获取套餐", exc.message)
            elif _is_no_plan_provider_error(exc):
                if first_error is None:
                    first_error = exc
            else:
                raise
        except (AuthenticationError, TransientProviderError, NetworkError) as exc:
            if snapshots:
                logger.warning("火山方舟 Coding Plan 查询失败（%s），仅保留已获取套餐", exc.message)
            elif isinstance(exc, AuthenticationError) and isinstance(first_error, AuthenticationError):
                raise first_error from exc
            else:
                raise

        if snapshots:
            if isinstance(first_error, AuthenticationError):
                logger.warning("火山方舟 Agent Plan 鉴权受限（%s），仅保留已获取套餐", first_error.message)
            return snapshots
        if first_error is not None:
            raise first_error
        raise NoActivePlanError("未找到有效的 Agent Plan 或 Coding Plan 套餐")

    def _call(self, action: str) -> dict[str, Any]:
        signed = sign_request(
            self.credentials.access_key_id,
            self.credentials.secret_access_key,
            action,
            self.settings.region,
        )
        if not signed.url.startswith(f"https://{OPENAPI_HOST}/"):
            raise ProviderError("拒绝访问非官方 OpenAPI 地址")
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
            raise NetworkError("无法连接火山方舟 OpenAPI，请检查网络或代理") from exc

        status = response.status_code
        body = decode_json(
            response,
            service="火山方舟",
            what="OpenAPI",
            auth_hint="AK/SK 鉴权失败，请检查凭据和系统时间",
        )

        if not isinstance(body, dict):
            raise ParseError("OpenAPI 响应顶层必须是 JSON 对象")
        error = _response_error(body)
        if error is not None:
            code, message = error
            detail = safe_error(code, message)
            category = classify_http_error(status, code, auth_parts=AUTH_ERROR_PARTS)
            if category is AuthenticationError:
                raise AuthenticationError(f"AK/SK 鉴权失败：{detail}；请检查凭据和系统时间")
            if category is TransientProviderError:
                raise TransientProviderError(f"火山方舟暂时不可用：{detail}")
            raise ProviderError(f"OpenAPI 错误：{detail}")

        category = classify_http_error(status)
        if category is AuthenticationError:
            raise AuthenticationError("AK/SK 鉴权失败，请检查凭据和系统时间")
        if category is TransientProviderError:
            raise TransientProviderError(f"火山方舟暂时不可用（HTTP {status}）")
        if not 200 <= status < 300:
            raise ProviderError(f"OpenAPI 请求失败（HTTP {status}）")
        return body


def parse_agent_windows(result: Any) -> tuple[QuotaWindow, ...]:
    if not isinstance(result, dict):
        raise ParseError("GetAFPUsage.Result 格式无效")
    windows: list[QuotaWindow] = []
    incomplete = False
    for key, kind in AGENT_WINDOWS:
        if key not in result:
            continue
        value = result[key]
        if not isinstance(value, dict):
            incomplete = True
            continue
        try:
            quota = _number(value.get("Quota"), f"{key}.Quota")
            if quota <= 0:
                continue
            used = _number(value.get("Used"), f"{key}.Used")
            reset_at = parse_reset_time(value.get("ResetTime"))
            windows.append(QuotaWindow(kind, used / quota * 100, reset_at, quota, used))
        except (ParseError, ValueError):
            incomplete = True
    if incomplete and not windows:
        raise ParseError("Agent Plan 已返回用量窗口，但缺少有效的额度或用量")
    return tuple(windows)


def parse_coding_windows(result: Any) -> tuple[QuotaWindow, ...]:
    if not isinstance(result, dict):
        raise ParseError("GetCodingPlanUsage.Result 格式无效")
    items: list[Any] | None = None
    for key in ("QuotaUsage", "Usages", "Details"):
        if key not in result:
            continue
        candidate = result[key]
        if not isinstance(candidate, list):
            raise ParseError(f"{key} 必须是数组")
        items = candidate
        break
    if items is None:
        return ()

    windows: list[QuotaWindow] = []
    incomplete = False
    for item in items:
        if not isinstance(item, dict):
            incomplete = True
            continue
        label = _first(item, ("Level", "Type", "Period", "Label", "Window"))
        if not isinstance(label, str):
            incomplete = True
            continue
        kind = WINDOW_ALIASES.get(label.lower())
        if kind is None:
            continue
        raw_percent = _first(item, ("Percent", "UsedPercent", "UsagePercent"))
        try:
            percent = _number(raw_percent, f"{kind}.Percent")
            reset_at = parse_reset_time(item.get("ResetTimestamp", item.get("ResetTime")))
            windows.append(QuotaWindow(kind, percent, reset_at))
        except (ParseError, ValueError):
            incomplete = True
    if incomplete and not windows:
        raise ParseError("Coding Plan 已返回用量窗口，但缺少有效的已用百分比")
    return tuple(windows)


def _is_no_plan_provider_error(exc: ProviderError) -> bool:
    text = exc.message.lower()
    return any(
        token in text
        for token in ("404", "notfound", "not found", "invalidaction", "unsupported", "noactive")
    )


def _is_permission_denied_auth_error(exc: AuthenticationError) -> bool:
    text = exc.message.lower()
    if any(tok in text for tok in ("signature", "invalidaccesskey", "credential", "expiredtoken", "invalidtoken")):
        return False
    return any(
        tok in text
        for tok in ("accessdenied", "access denied", "unauthorizedoperation", "forbidden", "nopermission", "permission")
    )


def _result(body: dict[str, Any]) -> Any:
    return body.get("Result", body)


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ParseError(f"{field} 必须是数字")
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError as exc:
            raise ParseError(f"{field} 必须是数字") from exc
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ParseError(f"{field} 必须是有限数字")
    return float(value)


def _first(value: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    for key in keys:
        if key in value and value[key] is not None:
            return value[key]
    return default


def _response_error(body: dict[str, Any]) -> tuple[str, str] | None:
    metadata = body.get("ResponseMetadata")
    error = metadata.get("Error") if isinstance(metadata, dict) else None
    if error is None:
        error = body.get("Error")
    if not isinstance(error, dict):
        return None
    code = error.get("Code") if isinstance(error.get("Code"), str) else ""
    message = error.get("Message") if isinstance(error.get("Message"), str) else ""
    if not code and not message:
        return None
    return code, message


