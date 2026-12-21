"""Shared query exception hierarchy and provider HTTP error helpers."""
from __future__ import annotations

from typing import Any

from .provider_constants import CONTROL_CHARS as _CONTROL_CHARS


class QueryError(Exception):
    """An expected failure with a message safe to show in the UI."""

    category = "query"

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after


class ConfigurationError(QueryError):
    category = "configuration"


class AuthenticationError(QueryError):
    category = "authentication"


class NetworkError(QueryError):
    category = "network"


class TransientProviderError(QueryError):
    category = "transient_provider"


class ProviderError(QueryError):
    category = "provider"


class ParseError(QueryError):
    category = "parse"


class NoActivePlanError(QueryError):
    category = "no_active_plan"


class CacheError(QueryError):
    category = "cache"


def safe_error(code: str, message: str) -> str:
    """The last sanitization gate before provider error text reaches the UI.

    Control characters are stripped from the code and spaced out of the
    message; both are length-bounded so a hostile server response cannot
    smuggle terminal escapes or unbounded text into dialogs and logs.
    """
    code = _CONTROL_CHARS.sub("", code)[:80]
    message = _CONTROL_CHARS.sub(" ", message)[:240]
    return f"{code}: {message}" if code else message or "未知错误"


def is_auth_error(code: str, auth_parts: tuple[str, ...]) -> bool:
    """True when a provider error code marks an authentication failure.

    Each provider keeps its own marker list (they genuinely differ); the
    substring rule itself is shared.
    """
    lowered = code.lower()
    return any(part in lowered for part in auth_parts)


def classify_http_error(
    status: int, code: str = "", *, auth_parts: tuple[str, ...] = ()
) -> type[QueryError]:
    """The one HTTP-status -> error-category rule every provider ladder uses.

    401/403 or an auth-marked code -> AuthenticationError; 429/5xx ->
    TransientProviderError; anything else -> ProviderError. Callers raise the
    returned class with their own copy. One rule in one place is what keeps a
    missed ladder edit from misclassifying 401 as a generic interface error.
    """
    if status in (401, 403) or (code and is_auth_error(code, auth_parts)):
        return AuthenticationError
    if status == 429 or status >= 500:
        return TransientProviderError
    return ProviderError


def decode_json(
    response: Any,
    *,
    service: str,
    what: str,
    auth_hint: str,
    retry_after: float | None = None,
) -> Any:
    """response.json() with the shared status ladder on decode failure."""
    try:
        return response.json()
    except ValueError as exc:
        status = response.status_code
        category = classify_http_error(status)
        if category is AuthenticationError:
            raise AuthenticationError(auth_hint) from exc
        if category is TransientProviderError:
            raise TransientProviderError(
                f"{service}暂时不可用（HTTP {status}）", retry_after=retry_after
            ) from exc
        if not 200 <= status < 300:
            raise ProviderError(f"{what}返回非 JSON 响应（HTTP {status}）") from exc
        raise ParseError(f"{what}成功响应不是有效 JSON") from exc
