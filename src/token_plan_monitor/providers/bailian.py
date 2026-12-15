"""Alibaba Cloud Bailian (Model Studio) Token Plan / Coding Plan quota client.

Bailian exposes no public quota OpenAPI. Like the official Bailian CLI, this
mints a console access token from the account AK/SK and then calls the console
gateway. Protocol behavior is adapted from modelstudioai/cli (Apache-2.0).
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import requests

from ..core.models import (
    AuthenticationError,
    ConfigurationError,
    Credentials,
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
from .aliyun_signer import (
    CONSOLE_GATEWAY_PRODUCT,
    OFFICIAL_HOSTS,
    TOKEN_ACTION,
    TOKEN_API_VERSION,
    TOKEN_PATH,
    console_gateway,
    model_studio_host,
    sign_request,
)
from .http_common import (
    DEFAULT_TIMEOUT,
    close_session,
    is_no_plan_provider_error,
    is_permission_denied_auth_error,
    optional_number,
    parse_retry_after,
    query_two_plans,
    request_with_keepalive_retry,
)

logger = logging.getLogger(__name__)

TOKEN_PLAN_USAGE_API = "zeldaHttp.apikeyMgr./tokenplan/personal/api/v2/usage"
# The usage endpoint only reports ratios; the subscribed tier (specCode, e.g.
# "standard") lives on this sibling subscription endpoint.
TOKEN_PLAN_SUBSCRIPTION_API = "zeldaHttp.apikeyMgr./tokenplan/personal/api/v2/subscription"
CODING_PLAN_USAGE_API = "zeldaEasy.broadscope-bailian.codingPlan.queryCodingPlanInstanceInfoV2"
# Only the domestic (aliyun.com) console site is supported, so the commodity
# code is fixed; the international site would use sfm_codingplan_public_intl.
CODING_PLAN_COMMODITY_CODE = "sfm_codingplan_public_cn"

# Fixed gateway envelope parameters required by the console bridge.
CORNERSTONE_PARAM = {
    "protocol": "V2",
    "console": "ONE_CONSOLE",
    "productCode": "p_efm",
    "switchUserType": 3,
    "consoleSite": "BAILIAN_ALIYUN",
}

# Token Plan window fields look like per5HourPercentage / per1MonthResetTime.
WINDOW_FIELD_PATTERN = re.compile(r"^per(\d+)(Hour|Day|Week|Month)(Percentage|ResetTime)$")
UNIT_HOURS = {"Hour": 1, "Day": 24, "Week": 24 * 7, "Month": 24 * 30}
# Bailian windows map onto the same three buckets the rest of the app renders.
TOKEN_PLAN_WINDOW_KINDS = {"per5Hour": "five_hour", "per1Week": "weekly", "per1Month": "monthly"}
CODING_PLAN_WINDOWS = (
    ("per5Hour", "five_hour"),
    ("perWeek", "weekly"),
    ("perBillMonth", "monthly"),
)

AUTH_ERROR_PARTS = (
    "notlogined",
    "unauthorized",
    "notauthoris",
    "notauthoriz",
    "forbidden",
    "accessdenied",
    "denied",
    "invalidaccesskey",
    "signaturedoesnotmatch",
    "nopermission",
)

# Bailian resolves the caller into a console "team" (业务空间/组织) before
# routing any quota API, so this class of failure is fixed in the Aliyun
# console rather than in the app's settings dialog.
TEAM_NOT_AUTHORISED_HINT = (
    "阿里云百炼控制台未授权当前身份：请确认主账号已开通百炼（华北2·北京），"
    "并在百炼控制台「账号管理」中为该 RAM 用户分配管理员或订阅套餐权限"
)
TOKEN_TTL_SECONDS = 1800.0
SPEC_CODE_TTL_SECONDS = 3600.0


class _TokenExpired(Exception):
    """Internal signal: the console token was rejected, so mint a new one."""


class BailianClient:
    """Mirrors VolcengineClient's shape so the monitor can treat them alike."""

    def __init__(
        self,
        settings: Settings,
        credentials: Credentials,
        session: Any = None,
        timeout: float | tuple[float, float] = DEFAULT_TIMEOUT,
        clock: Callable[[], datetime] | None = None,
    ):
        self.settings = settings
        self.credentials = credentials
        self.session = session or requests.Session()
        self.timeout = timeout
        self.clock = clock or (lambda: datetime.now(UTC))
        # Bearer tokens live in memory only: never cached to disk or logged.
        self._token: str | None = None
        self._token_fetched_at: float | None = None
        self._spec_suffix_cache: tuple[str, float] | None = None
        self._absent_plans: dict[str, float] = {}

    def clear_absent_plan_cache(self) -> None:
        """Clear TTL negative-cache entries (e.g. on manual refresh)."""
        self._absent_plans.clear()

    def close(self) -> None:
        """Release the HTTP session when the monitor retires this client."""
        close_session(self.session)

    def _query_token_plan(self) -> UsageSnapshot | None:
        token_plan = parse_token_plan_windows(
            self._console_call(TOKEN_PLAN_USAGE_API, {})
        )
        if not token_plan:
            return None
        # The tier is decoration: a failing subscription endpoint must not
        # fail the quota query, so degrade to the family name alone.
        now_mono = time.monotonic()
        if (
            self._spec_suffix_cache is not None
            and (now_mono - self._spec_suffix_cache[1]) < SPEC_CODE_TTL_SECONDS
        ):
            suffix = self._spec_suffix_cache[0]
        else:
            try:
                suffix = token_plan_spec_suffix(
                    self._console_call(TOKEN_PLAN_SUBSCRIPTION_API, {})
                )
                self._spec_suffix_cache = (suffix, now_mono)
            except QueryError:
                suffix = ""
        return UsageSnapshot(
            plan_type="token_plan",
            plan_name=f"Token Plan 个人版{suffix}",
            queried_at=self.clock(),
            windows=token_plan,
        )

    def _query_coding_plan(self) -> UsageSnapshot | None:
        instance = valid_coding_plan_instance(
            self._console_call(CODING_PLAN_USAGE_API, _coding_plan_request())
        )
        coding_windows = parse_coding_plan_windows(instance) if instance else ()
        if not coding_windows:
            return None
        instance_type = instance.get("instanceType") if instance else None
        suffix = instance_type.strip() if isinstance(instance_type, str) else ""
        return UsageSnapshot(
            plan_type="coding_plan",
            plan_name=f"Coding Plan {suffix}".strip(),
            queried_at=self.clock(),
            windows=coding_windows,
        )

    def query(self) -> UsageSnapshot:
        try:
            token_plan = self._query_token_plan()
            if token_plan is not None:
                return token_plan
            coding_plan = self._query_coding_plan()
            if coding_plan is None:
                raise NoActivePlanError("未找到有效的百炼 Token Plan 或 Coding Plan 订阅")
            return coding_plan
        except AuthenticationError:
            self._clear_token()
            raise

    def query_all(self, *, plan_scope: str = "all", force_refresh: bool = False) -> list[UsageSnapshot]:
        if force_refresh:
            self.clear_absent_plan_cache()
        try:
            if plan_scope == "token_plan":
                snap = self._query_token_plan()
                if snap is None:
                    raise NoActivePlanError("未找到有效的百炼 Token Plan 订阅")
                return [snap]
            if plan_scope == "coding_plan":
                snap = self._query_coding_plan()
                if snap is None:
                    raise NoActivePlanError("未找到有效的百炼 Coding Plan 订阅")
                return [snap]
            if plan_scope != "all":
                raise ConfigurationError(f"阿里云百炼不支持套餐范围：{plan_scope}")

            return query_two_plans(
                self._query_token_plan,
                self._query_coding_plan,
                is_no_plan_fn=is_no_plan_provider_error,
                is_perm_denied_fn=is_permission_denied_auth_error,
                logger=logger,
                provider_label="阿里云百炼",
                plan1_label="Token Plan",
                plan2_label="Coding Plan",
                no_plan_message="未找到有效的百炼 Token Plan 或 Coding Plan 订阅",
                absent_cache=self._absent_plans,
            )
        except AuthenticationError:
            self._clear_token()
            raise

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------

    def _clear_token(self) -> None:
        self._token = None
        self._token_fetched_at = None

    def _console_call(self, api: str, data: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._gateway_call(api, data, self._ensure_token())
        except _TokenExpired:
            pass
        except AuthenticationError as exc:
            if not is_permission_denied_auth_error(exc):
                self._clear_token()
            raise
        # The cached token was rejected. Mint a fresh one and retry exactly once.
        self._clear_token()
        try:
            return self._gateway_call(api, data, self._ensure_token())
        except _TokenExpired as exc:
            self._clear_token()
            raise AuthenticationError(
                "阿里云百炼控制台会话无效，请检查 AK/SK 及其权限"
            ) from exc
        except AuthenticationError as exc:
            if not is_permission_denied_auth_error(exc):
                self._clear_token()
            raise

    def _ensure_token(self) -> str:
        now_mono = time.monotonic()
        if (
            self._token is None
            or self._token_fetched_at is None
            or (now_mono - self._token_fetched_at) >= TOKEN_TTL_SECONDS
        ):
            self._token = self._fetch_token()
            self._token_fetched_at = now_mono
        return self._token

    def _fetch_token(self) -> str:
        def _build_signed_request() -> tuple[str, str, dict[str, str], bytes]:
            signed = sign_request(
                self.credentials.access_key_id,
                self.credentials.secret_access_key,
                host=model_studio_host(self.settings.region),
                path=TOKEN_PATH,
                action=TOKEN_ACTION,
                version=TOKEN_API_VERSION,
            )
            _reject_unofficial_host(signed.url)
            headers = {**signed.headers, "Accept": "application/json"}
            return signed.method, signed.url, headers, signed.body

        response = request_with_keepalive_retry(
            self.session,
            request_builder=_build_signed_request,
            timeout=self.timeout,
            error_message="无法连接阿里云百炼，请检查网络或代理",
        )
        retry_after = parse_retry_after(getattr(response, "headers", None))
        body = self._decode_json(response, "阿里云百炼令牌接口")
        if not isinstance(body, dict):
            raise ParseError("令牌接口响应顶层必须是 JSON 对象")
        _raise_for_pop_status(response.status_code, body, retry_after=retry_after)
        token = body.get("cliAccessToken")
        if not isinstance(token, str) or not token.strip():
            raise ParseError("令牌接口未返回有效的访问令牌")
        return token.strip()

    def _gateway_call(
        self, api: str, data: dict[str, Any], token: str
    ) -> dict[str, Any]:
        action, gateway = console_gateway(self.settings.region)
        url = (
            f"{gateway}?action={quote(action, safe='')}"
            f"&product={quote(CONSOLE_GATEWAY_PRODUCT, safe='')}"
            f"&api={quote(api, safe='')}"
        )
        payload = json.dumps(
            {"Api": api, "V": "1.0", "Data": {**data, "cornerstoneParam": CORNERSTONE_PARAM}},
            ensure_ascii=False,
        )
        body = urlencode({"params": payload, "region": self.settings.region}).encode("utf-8")
        headers = {
            "Accept": "*/*",
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": f"Bearer {token}",
        }
        response = self._request("POST", url, headers, body)
        if response.status_code == 401:
            raise _TokenExpired("HTTP 401")
        retry_after = parse_retry_after(getattr(response, "headers", None))
        envelope = self._decode_json(response, "阿里云百炼控制台网关")
        if not isinstance(envelope, dict):
            raise ParseError("控制台网关响应顶层必须是 JSON 对象")
        node = envelope.get("data")
        error_node: dict[str, Any] | None = None
        if isinstance(node, dict) and node.get("success") is False:
            error_node = node
        elif envelope.get("success") is False:
            error_node = envelope
        if error_node is not None:
            code, message = _gateway_error(error_node)
            # The console reports an expired session as e.g. Console.NotLogined.
            if response.status_code != 403 and "notlogined" in code.lower():
                raise _TokenExpired(code)
            detail = safe_error(code, message)
            lowered = code.lower()
            if "team" in lowered and ("notauthoris" in lowered or "notauthoriz" in lowered):
                raise AuthenticationError(f"{TEAM_NOT_AUTHORISED_HINT}。（{detail}）")
            category = classify_http_error(
                response.status_code, code, auth_parts=AUTH_ERROR_PARTS
            )
            if category is AuthenticationError:
                raise AuthenticationError(f"阿里云百炼鉴权失败：{detail}")
            if category is TransientProviderError:
                raise TransientProviderError(
                    f"阿里云百炼暂时不可用：{detail}", retry_after=retry_after
                )
            raise ProviderError(f"控制台网关错误：{detail}")
        _raise_for_http_status(
            response.status_code, "阿里云百炼控制台网关", retry_after=retry_after
        )
        return unwrap_console_payload(envelope)

    def _request(
        self, method: str, url: str, headers: dict[str, str], body: bytes
    ) -> Any:
        _reject_unofficial_host(url)
        return request_with_keepalive_retry(
            self.session,
            method=method,
            url=url,
            headers=headers,
            data=body,
            timeout=self.timeout,
            error_message="无法连接阿里云百炼，请检查网络或代理",
        )

    def _decode_json(self, response: Any, what: str) -> Any:
        return decode_json(
            response,
            service="阿里云百炼",
            what=what,
            auth_hint="AK/SK 鉴权失败，请检查凭据、权限和系统时间",
            retry_after=parse_retry_after(getattr(response, "headers", None)),
        )


# ----------------------------------------------------------------------
# Parsing (pure functions, unit-tested without any transport)
# ----------------------------------------------------------------------


def unwrap_console_payload(result: Any) -> dict[str, Any]:
    """Extract the business payload from the console gateway envelope.

    Mirrors the CLI's `unwrapResponse`: `data.DataV2.data.data`, falling back to
    `data.DataV2.data`, `data.DataV2`, `data.data`, then `data`.
    """
    if not isinstance(result, dict):
        return {}
    data = result.get("data")
    if not isinstance(data, dict):
        return result
    data_v2 = data.get("DataV2")
    if isinstance(data_v2, dict):
        inner = data_v2.get("data")
        inner_data = inner.get("data") if isinstance(inner, dict) else None
        for candidate in (inner_data, inner, data_v2):
            if isinstance(candidate, dict):
                return candidate
        return {}
    direct = data.get("data")
    return direct if isinstance(direct, dict) else data


def token_plan_spec_suffix(payload: Any) -> str:
    """Tier suffix like " Standard" from the subscription endpoint, "" if absent.

    specCode arrives lowercase ("lite"/"essential"/"standard"/"pro"); the
    console shows the same names capitalised. Unknown or missing shapes (a 404
    body wrapped in a success envelope, for instance) yield no suffix.
    """
    spec = payload.get("specCode") if isinstance(payload, dict) else None
    if isinstance(spec, str) and spec.strip():
        return " " + spec.strip().capitalize()
    return ""


def parse_token_plan_windows(payload: Any) -> tuple[QuotaWindow, ...]:
    """Build quota windows from the `per*` fields actually present.

    Windows are discovered dynamically so a metering change upstream cannot
    break parsing; unrecognized windows are ignored rather than fatal.
    """
    if not isinstance(payload, dict):
        raise ParseError("Token Plan 用量响应格式无效")
    discovered: dict[str, dict[str, Any]] = {}
    for field, value in payload.items():
        match = WINDOW_FIELD_PATTERN.match(field)
        if match is None:
            continue
        count, unit, kind = match.groups()
        if kind == "Percentage":
            parsed_value: Any = optional_number(value)
            if parsed_value is None:
                continue
        else:
            if value is None:
                continue
            parsed_value = value
        key = f"per{count}{unit}"
        window = discovered.setdefault(key, {"hours": float(int(count)) * UNIT_HOURS[unit]})
        window["percentage" if kind == "Percentage" else "reset_time"] = parsed_value

    windows: list[QuotaWindow] = []
    seen: set[str] = set()
    for key, window in sorted(discovered.items(), key=lambda item: item[1]["hours"]):
        mapped = TOKEN_PLAN_WINDOW_KINDS.get(key)
        if mapped is None or mapped in seen:
            continue
        percentage = window.get("percentage")
        if percentage is None:
            continue
        seen.add(mapped)
        try:
            windows.append(
                QuotaWindow(
                    kind=mapped,
                    # The API reports a usage ratio in [0, 1], not a percentage.
                    used_percent=percentage * 100.0,
                    reset_at=parse_reset_time(window.get("reset_time")),
                )
            )
        except ValueError as exc:
            raise ParseError("Token Plan 用量数值无效") from exc
    return tuple(windows)


def valid_coding_plan_instance(payload: Any) -> dict[str, Any] | None:
    """Pick the first VALID instance, mirroring the Coding Plan console."""
    if not isinstance(payload, dict):
        raise ParseError("Coding Plan 用量响应格式无效")
    instances = payload.get("codingPlanInstanceInfos")
    if instances is None:
        return None
    if not isinstance(instances, list):
        raise ParseError("codingPlanInstanceInfos 必须是数组")
    for instance in instances:
        if isinstance(instance, dict) and instance.get("status") == "VALID":
            return instance
    return None


def parse_coding_plan_windows(instance: Any) -> tuple[QuotaWindow, ...]:
    if not isinstance(instance, dict):
        raise ParseError("Coding Plan 实例格式无效")
    quota_info = instance.get("codingPlanQuotaInfo")
    if quota_info is None:
        return ()
    if not isinstance(quota_info, dict):
        raise ParseError("codingPlanQuotaInfo 必须是对象")

    windows: list[QuotaWindow] = []
    for prefix, kind in CODING_PLAN_WINDOWS:
        used = optional_number(quota_info.get(f"{prefix}UsedQuota"))
        total = optional_number(quota_info.get(f"{prefix}TotalQuota"))
        # Console rule: a usage rate only exists with a positive total and a
        # used value, so an unlimited/absent window is skipped entirely.
        if used is None or total is None or total <= 0:
            continue
        try:
            windows.append(
                QuotaWindow(
                    kind=kind,
                    used_percent=used / total * 100.0,
                    reset_at=parse_reset_time(quota_info.get(f"{prefix}QuotaNextRefreshTime")),
                    quota=total,
                    used=used,
                )
            )
        except ValueError as exc:
            raise ParseError("Coding Plan 用量数值无效") from exc
    return tuple(windows)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------


def _coding_plan_request() -> dict[str, Any]:
    return {
        "queryCodingPlanInstanceInfoRequest": {
            "commodityCode": CODING_PLAN_COMMODITY_CODE,
            "onlyLatestOne": True,
        }
    }


def _reject_unofficial_host(url: str) -> None:
    """Only ever reach the fixed official Alibaba Cloud HTTPS endpoints."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in OFFICIAL_HOSTS:
        raise ProviderError("拒绝访问非官方地址")


def _gateway_error(node: dict[str, Any]) -> tuple[str, str]:
    code = node.get("errorCode") or node.get("code") or node.get("Code")
    message = node.get("errorMsg") or node.get("message") or node.get("Message")
    return (
        code if isinstance(code, str) else json.dumps(code, ensure_ascii=False) if code else "",
        message if isinstance(message, str) else "",
    )


def _raise_for_pop_status(
    status: int, body: dict[str, Any], *, retry_after: float | None = None
) -> None:
    """Map an Alibaba POP error envelope onto this app's error categories."""
    if body.get("Success") is not False and 200 <= status < 300:
        return
    raw_code = body.get("Code")
    code = raw_code if isinstance(raw_code, str) else ""
    raw_message = body.get("Message")
    message = raw_message if isinstance(raw_message, str) else ""
    detail = safe_error(code, message)
    category = classify_http_error(status, code, auth_parts=AUTH_ERROR_PARTS)
    if category is AuthenticationError:
        raise AuthenticationError(f"AK/SK 鉴权失败：{detail}；请检查凭据、权限和系统时间")
    if category is TransientProviderError:
        raise TransientProviderError(
            f"阿里云百炼暂时不可用：{detail}", retry_after=retry_after
        )
    if not 200 <= status < 300 or body.get("Success") is False:
        raise ProviderError(f"阿里云百炼接口错误：{detail}")


def _raise_for_http_status(
    status: int, what: str, *, retry_after: float | None = None
) -> None:
    if 200 <= status < 300:
        return
    category = classify_http_error(status)
    if category is AuthenticationError:
        raise AuthenticationError("AK/SK 鉴权失败，请检查凭据、权限和系统时间")
    if category is TransientProviderError:
        raise TransientProviderError(
            f"{what}暂时不可用（HTTP {status}）", retry_after=retry_after
        )
    raise ProviderError(f"{what}请求失败（HTTP {status}）")


