"""Shared HTTP transport helpers, Retry-After parsing, and two-plan query orchestration."""

from __future__ import annotations

import http.client
import logging
import math
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import requests

from ..core.models import (
    AuthenticationError,
    ConfigurationError,
    NetworkError,
    NoActivePlanError,
    ParseError,
    ProviderError,
    QueryError,
    TransientProviderError,
    UsageSnapshot,
)

DEFAULT_TIMEOUT: tuple[float, float] = (5.0, 10.0)
DEFAULT_ABSENT_PLAN_TTL_SECONDS = 3600.0
_PARTIAL_ERRORS_CTX: ContextVar[list[QueryError] | None] = ContextVar(
    "query_two_plans_partial_errors", default=None
)


class PartialPlanSnapshots(list[UsageSnapshot]):
    """List of surviving snapshots carrying any non-absent partial plan errors."""

    def __init__(
        self,
        snapshots: list[UsageSnapshot],
        *,
        partial_errors: tuple[QueryError, ...] = (),
    ) -> None:
        super().__init__(snapshots)
        self.partial_errors = partial_errors


@contextmanager
def collect_partial_plan_errors() -> Iterator[list[QueryError]]:
    """Collect non-absent partial errors emitted by ``query_two_plans``."""
    errors: list[QueryError] = []
    token = _PARTIAL_ERRORS_CTX.set(errors)
    try:
        yield errors
    finally:
        _PARTIAL_ERRORS_CTX.reset(token)


def parse_retry_after(headers: Mapping[str, Any] | None) -> float | None:
    """Parse an HTTP ``Retry-After`` header (seconds or HTTP-date) into delay seconds."""
    if not headers:
        return None
    raw: Any = None
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == "retry-after":
            raw = value
            break
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        seconds = float(text)
        return max(0.0, seconds) if math.isfinite(seconds) else None
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return max(0.0, (dt.astimezone(UTC) - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def _is_stale_keepalive_reset(exc: BaseException) -> bool:
    """Return True only for connection resets/closes before a response is received."""
    seen: set[int] = set()
    stack: list[BaseException] = [exc]
    while stack:
        cur = stack.pop()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, (ConnectionResetError, BrokenPipeError, http.client.RemoteDisconnected)):
            return True
        if cur.__cause__ is not None:
            stack.append(cur.__cause__)
        if cur.__context__ is not None:
            stack.append(cur.__context__)
        for arg in getattr(cur, "args", ()):
            if isinstance(arg, BaseException):
                stack.append(arg)
    return False


def close_session(session: Any) -> None:
    """Release an HTTP session if it exposes a callable ``close()`` method."""
    close = getattr(session, "close", None)
    if callable(close):
        close()


def is_no_plan_provider_error(exc: ProviderError) -> bool:
    """Return True when a ProviderError indicates an absent/unsubscribed plan."""
    text = exc.message.lower()
    return any(
        token in text
        for token in (
            "404",
            "notfound",
            "not found",
            "invalidaction",
            "unsupported",
            "nosubscription",
            "noactive",
        )
    )


def is_permission_denied_auth_error(exc: AuthenticationError) -> bool:
    """Return True when an AuthenticationError reflects missing scope rather than bad credentials."""
    text = exc.message.lower()
    if any(
        tok in text
        for tok in ("signature", "invalidaccesskey", "credential", "expiredtoken", "invalidtoken")
    ):
        return False
    return any(
        tok in text
        for tok in (
            "accessdenied",
            "access denied",
            "unauthorizedoperation",
            "forbidden",
            "nopermission",
            "permission",
        )
    )


def optional_number(value: Any) -> float | None:
    """Accept only finite numbers; anything else counts as absent."""
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def require_number(value: Any, field: str) -> float:
    """Coerce ``value`` to a finite float or raise ``ParseError``."""
    number = optional_number(value)
    if number is None:
        raise ParseError(f"{field} 必须是有限数字")
    return number


def request_with_keepalive_retry(
    session: Any,
    *,
    method: str | None = None,
    url: str | None = None,
    headers: Mapping[str, str] | None = None,
    data: bytes | None = None,
    timeout: float | tuple[float, float] = DEFAULT_TIMEOUT,
    error_message: str,
    max_retries: int = 2,
    request_builder: Callable[[], tuple[str, str, Mapping[str, str], bytes | None]] | None = None,
) -> Any:
    """Execute an HTTPS request, retrying transient stale keep-alive resets."""
    attempts = max(1, 1 + max_retries)
    for attempt in range(attempts):
        if request_builder is not None:
            req_method, req_url, req_headers, req_data = request_builder()
        else:
            if method is None or url is None or headers is None:
                raise ValueError("method, url, and headers are required without request_builder")
            req_method, req_url, req_headers, req_data = method, url, headers, data
        try:
            return session.request(
                method=req_method,
                url=req_url,
                headers=req_headers,
                data=req_data,
                timeout=timeout,
                verify=True,
                allow_redirects=False,
            )
        except UnicodeEncodeError as exc:
            raise ConfigurationError("凭据或请求头包含无效字符，请检查配置后重试") from exc
        except requests.exceptions.SSLError as exc:
            raise NetworkError(error_message) from exc
        except requests.exceptions.ConnectionError as exc:
            if not _is_stale_keepalive_reset(exc) or attempt >= attempts - 1:
                raise NetworkError(error_message) from exc
        except requests.RequestException as exc:
            raise NetworkError(error_message) from exc


def _is_absent_error(exc: QueryError | None, is_no_plan_fn: Callable[[ProviderError], bool]) -> bool:
    if isinstance(exc, NoActivePlanError):
        return True
    return isinstance(exc, ProviderError) and is_no_plan_fn(exc)


def _is_cached_absent(
    absent_cache: dict[str, float] | None,
    label: str,
    absent_ttl: float,
    now_mono: float,
) -> bool:
    if absent_cache is None or absent_ttl <= 0:
        return False
    cached_at = absent_cache.get(label)
    if cached_at is None:
        return False
    if (now_mono - cached_at) < absent_ttl:
        return True
    absent_cache.pop(label, None)
    return False


def query_two_plans(
    plan1_fn: Callable[[], UsageSnapshot | None],
    plan2_fn: Callable[[], UsageSnapshot | None],
    *,
    is_no_plan_fn: Callable[[ProviderError], bool] = is_no_plan_provider_error,
    is_perm_denied_fn: Callable[[AuthenticationError], bool] = is_permission_denied_auth_error,
    logger: logging.Logger,
    provider_label: str,
    plan1_label: str,
    plan2_label: str,
    no_plan_message: str,
    absent_cache: dict[str, float] | None = None,
    absent_ttl: float = DEFAULT_ABSENT_PLAN_TTL_SECONDS,
    now_fn: Callable[[], float] = time.monotonic,
) -> list[UsageSnapshot]:
    """Query two independent subscription plans symmetrically without masking partial success."""
    snapshots: list[UsageSnapshot] = []
    first_error: QueryError | None = None
    partial_errors: list[QueryError] = []
    now_mono = now_fn()

    if not _is_cached_absent(absent_cache, plan1_label, absent_ttl, now_mono):
        try:
            snap1 = plan1_fn()
            if snap1 is not None:
                snapshots.append(snap1)
                if absent_cache is not None:
                    absent_cache.pop(plan1_label, None)
            elif absent_cache is not None:
                absent_cache[plan1_label] = now_mono
        except NoActivePlanError as exc:
            first_error = exc
            if absent_cache is not None:
                absent_cache[plan1_label] = now_mono
        except ProviderError as exc:
            first_error = exc
            if is_no_plan_fn(exc) and absent_cache is not None:
                absent_cache[plan1_label] = now_mono
        except ParseError as exc:
            first_error = exc
        except AuthenticationError as exc:
            if is_perm_denied_fn(exc):
                first_error = exc
            else:
                raise
        except (TransientProviderError, NetworkError) as exc:
            first_error = exc

    if not _is_cached_absent(absent_cache, plan2_label, absent_ttl, now_mono):
        try:
            snap2 = plan2_fn()
            if snap2 is not None:
                snapshots.append(snap2)
                if absent_cache is not None:
                    absent_cache.pop(plan2_label, None)
            elif absent_cache is not None:
                absent_cache[plan2_label] = now_mono
        except NoActivePlanError as exc:
            if absent_cache is not None:
                absent_cache[plan2_label] = now_mono
            if not snapshots and first_error is None:
                first_error = exc
        except (ProviderError, ParseError) as exc:
            if isinstance(exc, ProviderError) and is_no_plan_fn(exc) and absent_cache is not None:
                absent_cache[plan2_label] = now_mono
            if snapshots:
                if not _is_absent_error(exc, is_no_plan_fn):
                    partial_errors.append(exc)
                    logger.warning(
                        "%s %s 查询失败（%s），仅保留已获取套餐", provider_label, plan2_label, exc.message
                    )
            elif _is_absent_error(exc, is_no_plan_fn):
                if first_error is None:
                    first_error = exc
            else:
                raise
        except AuthenticationError as exc:
            if snapshots:
                partial_errors.append(exc)
                logger.warning(
                    "%s %s 查询失败（%s），仅保留已获取套餐", provider_label, plan2_label, exc.message
                )
            elif isinstance(first_error, AuthenticationError):
                raise first_error from exc
            elif is_perm_denied_fn(exc) and isinstance(
                first_error, (TransientProviderError, NetworkError, ProviderError, ParseError)
            ):
                raise first_error from exc
            else:
                raise
        except (TransientProviderError, NetworkError) as exc:
            if snapshots:
                partial_errors.append(exc)
                logger.warning(
                    "%s %s 查询失败（%s），仅保留已获取套餐", provider_label, plan2_label, exc.message
                )
            else:
                raise

    if snapshots:
        if first_error is not None and not _is_absent_error(first_error, is_no_plan_fn):
            partial_errors.insert(0, first_error)
            logger.warning(
                "%s %s 查询受限（%s），仅保留已获取套餐",
                provider_label,
                plan1_label,
                first_error.message,
            )
        if partial_errors:
            ctx_errors = _PARTIAL_ERRORS_CTX.get()
            if ctx_errors is not None:
                ctx_errors.extend(partial_errors)
            return PartialPlanSnapshots(snapshots, partial_errors=tuple(partial_errors))
        return snapshots
    if first_error is not None:
        raise first_error
    raise NoActivePlanError(no_plan_message)
