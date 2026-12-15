"""Shared interface and HTTP helpers for pay-as-you-go control-plane clients."""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import requests

from ...core.models import (
    AuthenticationError,
    NetworkError,
    ParseError,
    ProviderError,
    TransientProviderError,
    classify_http_error,
    decode_json,
    safe_error,
)
from ...providers.http_common import parse_retry_after
from ..models import MeteredAccountConfig

AUTH_ERROR_PARTS = (
    "auth",
    "unauthorized",
    "forbidden",
    "accessdenied",
    "denied",
    "invalid",
    "signature",
    "token",
    "apikey",
    "api_key",
)


class BaseHttpMeteredClient:
    """Base helper providing safe HTTP request, JSON decode, and session cleanup."""

    service_name: str = "API 服务"

    def __init__(
        self,
        config: MeteredAccountConfig,
        *,
        session: Any = None,
        timeout: float = 15.0,
        clock: Callable[[], datetime] | None = None,
        respect_env_proxy: bool = True,
    ) -> None:
        self.config = config
        self._respect_env_proxy = bool(respect_env_proxy)
        if session is None:
            sess = requests.Session()
            sess.trust_env = self._respect_env_proxy
            self.session = sess
        else:
            self.session = session
        self.timeout = timeout
        self.clock = clock or (lambda: datetime.now(UTC))

    def close(self) -> None:
        close = getattr(self.session, "close", None)
        if callable(close):
            close()

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        data: bytes | None = None,
        proxies: dict[str, str] | None = None,
        auth_hint: str = "鉴权失败，请检查 API Key 或 AK/SK",
    ) -> Any:
        try:
            req_kwargs: dict[str, Any] = {
                "method": method,
                "url": url,
                "headers": headers,
                "params": params,
                "data": data,
                "timeout": self.timeout,
                "verify": True,
                "allow_redirects": False,
            }
            if proxies is not None:
                req_kwargs["proxies"] = proxies
            response = self.session.request(**req_kwargs)
        except requests.RequestException as exc:
            raise NetworkError(f"无法连接{self.service_name}，请检查网络或代理") from exc

        status = response.status_code
        retry_after = parse_retry_after(getattr(response, "headers", None))
        body = decode_json(
            response,
            service=self.service_name,
            what=self.service_name,
            auth_hint=auth_hint,
            retry_after=retry_after,
        )
        if not 200 <= status < 300:
            code, msg = extract_generic_error(body)
            detail = safe_error(code, msg)
            category = classify_http_error(status, code, auth_parts=AUTH_ERROR_PARTS)
            if category is AuthenticationError:
                raise AuthenticationError(f"{auth_hint}（{detail}）" if detail else auth_hint)
            if category is TransientProviderError:
                raise TransientProviderError(
                    f"{self.service_name}暂时不可用（{detail or status}）",
                    retry_after=retry_after,
                )
            raise ProviderError(f"{self.service_name}错误：{detail or f'HTTP {status}'}")
        return body


def extract_generic_error(body: Any) -> tuple[str, str]:
    if not isinstance(body, dict):
        return "", ""
    err = body.get("error")
    if isinstance(err, dict):
        return str(err.get("code") or err.get("type") or ""), str(err.get("message") or "")
    code = str(body.get("Code") or body.get("code") or "")
    msg = str(body.get("Message") or body.get("message") or body.get("msg") or "")
    return code, msg


def require_dict(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ParseError(f"{what} 响应必须是 JSON 对象")
    return value
