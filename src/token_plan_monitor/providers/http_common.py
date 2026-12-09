"""Shared HTTP transport helpers, Retry-After parsing, and two-plan query orchestration."""

from __future__ import annotations

import http.client
import logging
import math
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import requests

from ..core.models import (
    AuthenticationError,
    NetworkError,
    NoActivePlanError,
    ProviderError,
    QueryError,
    TransientProviderError,
    UsageSnapshot,
)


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


def request_with_keepalive_retry(
    session: Any,
    *,
    method: str,
    url: str,
    headers: Mapping[str, str],
    data: bytes | None,
    timeout: float,
    error_message: str,
    max_retries: int = 2,
) -> Any:
    """Execute an HTTPS request, retrying transient stale keep-alive resets."""
    attempts = max(1, 1 + max_retries)
    for attempt in range(attempts):
        try:
            return session.request(
                method=method,
                url=url,
                headers=headers,
                data=data,
                timeout=timeout,
                verify=True,
                allow_redirects=False,
            )
        except requests.exceptions.SSLError as exc:
            raise NetworkError(error_message) from exc
        except requests.exceptions.ConnectionError as exc:
            if not _is_stale_keepalive_reset(exc) or attempt >= attempts - 1:
                raise NetworkError(error_message) from exc
        except requests.RequestException as exc:
            raise NetworkError(error_message) from exc


def query_two_plans(
    plan1_fn: Callable[[], UsageSnapshot | None],
    plan2_fn: Callable[[], UsageSnapshot | None],
    *,
    is_no_plan_fn: Callable[[ProviderError], bool],
    is_perm_denied_fn: Callable[[AuthenticationError], bool],
    logger: logging.Logger,
    provider_label: str,
    plan1_label: str,
    plan2_label: str,
    no_plan_message: str,
) -> list[UsageSnapshot]:
    """Query two independent subscription plans symmetrically without masking partial success."""
    snapshots: list[UsageSnapshot] = []
    first_error: QueryError | None = None

    try:
        snap1 = plan1_fn()
        if snap1 is not None:
            snapshots.append(snap1)
    except NoActivePlanError as exc:
        first_error = exc
    except ProviderError as exc:
        if is_no_plan_fn(exc):
            first_error = exc
        else:
            raise
    except AuthenticationError as exc:
        if is_perm_denied_fn(exc):
            first_error = exc
        else:
            raise
    except (TransientProviderError, NetworkError) as exc:
        first_error = exc

    try:
        snap2 = plan2_fn()
        if snap2 is not None:
            snapshots.append(snap2)
    except NoActivePlanError as exc:
        if not snapshots and first_error is None:
            first_error = exc
    except ProviderError as exc:
        if snapshots:
            if not is_no_plan_fn(exc):
                logger.warning("%s %s 查询失败（%s），仅保留已获取套餐", provider_label, plan2_label, exc.message)
        elif is_no_plan_fn(exc):
            if first_error is None:
                first_error = exc
        else:
            raise
    except AuthenticationError as exc:
        if snapshots:
            logger.warning("%s %s 查询失败（%s），仅保留已获取套餐", provider_label, plan2_label, exc.message)
        elif isinstance(first_error, AuthenticationError):
            raise first_error from exc
        elif is_perm_denied_fn(exc) and isinstance(first_error, (TransientProviderError, NetworkError)):
            raise first_error from exc
        else:
            raise
    except (TransientProviderError, NetworkError) as exc:
        if snapshots:
            logger.warning("%s %s 查询失败（%s），仅保留已获取套餐", provider_label, plan2_label, exc.message)
        else:
            raise

    if snapshots:
        if isinstance(first_error, (AuthenticationError, TransientProviderError, NetworkError)):
            logger.warning("%s %s 查询受限（%s），仅保留已获取套餐", provider_label, plan1_label, first_error.message)
        return snapshots
    if first_error is not None:
        raise first_error
    raise NoActivePlanError(no_plan_message)
