"""Local Antigravity Language Server quota client (loopback Connect RPC only).

Privacy & security invariants:
- Communicates ONLY with ``127.0.0.1`` / ``::1`` loopback ports owned by a
  running local Antigravity / ``agy`` process.
- NEVER reads or reuses Google OAuth tokens and NEVER contacts
  ``cloudcode-pa.googleapis.com`` or any remote Google endpoint.
- NEVER calls ``fetchAvailableModels`` (known to return dummy ``1.0`` quotas).
- NEVER logs ``csrf_token`` or raw conversation/prompt content.
"""
from __future__ import annotations

import json
import logging
import ssl
import urllib.error
import urllib.request
import warnings
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, cast

import requests
from requests.adapters import HTTPAdapter
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.exceptions import InsecureRequestWarning

from ..core.models import (
    AuthenticationError,
    ConfigurationError,
    Credentials,
    NetworkError,
    ParseError,
    Settings,
    TransientProviderError,
    UsageSnapshot,
)
from .antigravity_discovery import (
    LocalServerEndpoint,
    _discover_daemon_file_servers,  # noqa: F401
    _is_loopback_host,
    discover_local_servers,
    parse_csrf_and_ports_from_args,  # noqa: F401
)
from .antigravity_parser import (
    extract_antigravity_plan_name,
    parse_antigravity_model_configs,
    parse_antigravity_quota_summary,
    parse_antigravity_user_status,
)

logger = logging.getLogger(__name__)

# Antigravity Language Server binds loopback-only with a self-signed cert.
# Register a narrow loopback-scoped filter once so concurrent RPCs need no global warnings lock.
warnings.filterwarnings(
    "ignore",
    message=r"Unverified HTTPS request is being made to host '(127\.0\.0\.1|localhost|::1|\[::1\])'\.",
    category=InsecureRequestWarning,
    module=r"urllib3(\..*)?$",
)

_RPC_METHODS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary", {}),
    (
        "/exa.language_server_pb.LanguageServerService/GetUserStatus",
        {"metadata": {"ideName": "antigravity", "extensionName": "antigravity", "locale": "en"}},
    ),
    (
        "/exa.language_server_pb.LanguageServerService/GetCommandModelConfigs",
        {"metadata": {"ideName": "antigravity", "extensionName": "antigravity", "locale": "en"}},
    ),
)

MAX_RPC_RESPONSE_BYTES = 4 * 1024 * 1024


def _loopback_ssl_context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


_LOOPBACK_SSL_CONTEXT = _loopback_ssl_context()


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so CERT_NONE + CSRF headers never leave loopback."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _LoopbackHTTPSConnectionPool(HTTPSConnectionPool):
    """Skip urllib3's unverified-HTTPS warning for local loopback self-signed RPCs."""

    def _validate_conn(self, conn: Any) -> None:
        super(HTTPSConnectionPool, self)._validate_conn(conn)
        if conn.is_closed:
            conn.connect()


class _LoopbackHTTPSAdapter(HTTPAdapter):
    """Mount an explicit loopback SSLContext without global warnings mutation."""

    def __init__(self, ssl_context: ssl.SSLContext, **kwargs: Any) -> None:
        self._ssl_context = ssl_context
        super().__init__(**kwargs)

    def init_poolmanager(
        self,
        connections: int,
        maxsize: int,
        block: bool = False,
        **pool_kwargs: Any,
    ) -> None:
        pool_kwargs["ssl_context"] = self._ssl_context
        super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)
        self.poolmanager.pool_classes_by_scheme = {
            **self.poolmanager.pool_classes_by_scheme,
            "https": _LoopbackHTTPSConnectionPool,
        }


def _create_loopback_session() -> requests.Session:
    """Create a proxy-free, redirect-free session for local loopback RPCs."""
    session = requests.Session()
    session.trust_env = False
    # requests accepts None to disable a proxy scheme; typeshed types the map as str.
    session.proxies.update(cast(dict[str, str], {"http": None, "https": None}))
    session.mount("https://", _LoopbackHTTPSAdapter(_LOOPBACK_SSL_CONTEXT))
    return session


def _open_loopback_request(
    req: urllib.request.Request,
    *,
    timeout: float,
    context: ssl.SSLContext | None,
):
    handlers: list[Any] = [_NoRedirectHandler(), urllib.request.ProxyHandler({})]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def _call_connect_rpc_via_session(
    session: Any,
    endpoint: LocalServerEndpoint,
    url: str,
    body: bytes,
    headers: dict[str, str],
    *,
    timeout: float,
) -> tuple[int, bytes]:
    verify = False if endpoint.scheme == "https" else True
    try:
        resp = session.post(
            url,
            data=body,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
            verify=verify,
            stream=True,
        )
        try:
            status = int(getattr(resp, "status_code", 200))
            if hasattr(resp, "iter_content"):
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    chunks.append(chunk)
                    total += len(chunk)
                    if total > MAX_RPC_RESPONSE_BYTES:
                        raise ParseError("本机 Antigravity 响应体过大")
                raw = b"".join(chunks)
            else:
                raw = getattr(resp, "content", b"")[: MAX_RPC_RESPONSE_BYTES + 1]
                if len(raw) > MAX_RPC_RESPONSE_BYTES:
                    raise ParseError("本机 Antigravity 响应体过大")
        finally:
            close_resp = getattr(resp, "close", None)
            if callable(close_resp):
                close_resp()
    except ParseError:
        raise
    except (requests.exceptions.RequestException, TimeoutError, OSError, ssl.SSLError) as exc:
        raise TransientProviderError("本机 Antigravity 端口连接失败") from exc
    return status, raw


def _call_connect_rpc_checked(
    endpoint: LocalServerEndpoint,
    method_path: str,
    payload: dict[str, Any],
    *,
    timeout: float = 3.0,
    session: Any = None,
) -> tuple[int, dict[str, Any], bool]:
    """Invoke a local Connect HTTP+JSON RPC method and return (status, body, valid_json)."""
    if not _is_loopback_host(endpoint.host):
        raise NetworkError("拒绝访问非本机回环地址")
    url = f"{endpoint.base_url}{method_path}"
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "X-Codeium-Csrf-Token": endpoint.csrf_token,
        "x-antigravity-csrf-token": endpoint.csrf_token,
    }
    if session is not None:
        status, raw = _call_connect_rpc_via_session(
            session, endpoint, url, body, headers, timeout=timeout
        )
    else:
        req = urllib.request.Request(url, data=body, method="POST", headers=headers)
        context = _LOOPBACK_SSL_CONTEXT if endpoint.scheme == "https" else None
        try:
            with _open_loopback_request(req, timeout=timeout, context=context) as resp:
                status = int(getattr(resp, "status", 200))
                raw = resp.read(MAX_RPC_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            try:
                raw = exc.read(MAX_RPC_RESPONSE_BYTES) if exc.fp is not None else b""
            except OSError:
                raw = b""
            finally:
                if exc.fp is not None:
                    try:
                        exc.close()
                    except OSError:
                        pass
        except (urllib.error.URLError, TimeoutError, OSError, ssl.SSLError) as exc:
            raise TransientProviderError("本机 Antigravity 端口连接失败") from exc

    if len(raw) > MAX_RPC_RESPONSE_BYTES:
        raise ParseError("本机 Antigravity 响应体过大")

    if not raw:
        return status, {}, 200 <= status < 300
    try:
        decoded = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return status, {}, False
    if not isinstance(decoded, dict):
        return status, {}, False
    return status, decoded, True


def call_connect_rpc(
    endpoint: LocalServerEndpoint,
    method_path: str,
    payload: dict[str, Any],
    *,
    timeout: float = 3.0,
) -> tuple[int, dict[str, Any]]:
    """Invoke a local Connect HTTP+JSON RPC method on a validated loopback endpoint."""
    status, decoded, _ = _call_connect_rpc_checked(
        endpoint, method_path, payload, timeout=timeout
    )
    return status, decoded


_PARSERS = {
    "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary": parse_antigravity_quota_summary,
    "/exa.language_server_pb.LanguageServerService/GetUserStatus": parse_antigravity_user_status,
    "/exa.language_server_pb.LanguageServerService/GetCommandModelConfigs": parse_antigravity_model_configs,
}


class AntigravityClient:
    """Queries local running Antigravity Language Server for subscription quota."""

    def __init__(
        self,
        settings: Settings,
        credentials: Credentials | None = None,
        *,
        discover_fn: Callable[[], list[LocalServerEndpoint]] | None = None,
        rpc_fn: Callable[[LocalServerEndpoint, str, dict[str, Any]], tuple[int, dict[str, Any]]] | None = None,
        clock: Callable[[], datetime] | None = None,
        session: Any = None,
    ) -> None:
        self.settings = settings
        self.credentials = credentials
        self._discover = discover_fn or discover_local_servers
        self._rpc = rpc_fn
        self._clock = clock or (lambda: datetime.now(UTC))
        self._session = session if session is not None else (_create_loopback_session() if rpc_fn is None else None)
        self._cached_endpoint: LocalServerEndpoint | None = None
        self._cached_plan_names: dict[tuple[int, int], str] = {}

    def close(self) -> None:
        self._cached_endpoint = None
        self._cached_plan_names.clear()
        close = getattr(self._session, "close", None)
        if callable(close):
            close()

    def _query_endpoint(self, endpoint: LocalServerEndpoint) -> tuple[UsageSnapshot | None, int, bool]:
        """Try 3-tier RPC methods against ``endpoint``. Returns (snapshot, last_status, saw_valid_json)."""
        last_status = 200
        saw_valid_json = False
        for method_path, body in _RPC_METHODS:
            if self._rpc is not None:
                status, payload = self._rpc(endpoint, method_path, body)
                valid_json = isinstance(payload, dict)
            else:
                status, payload, valid_json = _call_connect_rpc_checked(
                    endpoint, method_path, body, session=self._session
                )
            last_status = status
            if status in (401, 403):
                return None, status, saw_valid_json
            if not 200 <= status < 300:
                continue
            if valid_json:
                saw_valid_json = True
            parser = _PARSERS[method_path]
            snapshot = parser(payload, self._clock())
            if snapshot is not None:
                summary_obj = (
                    payload.get("response")
                    if isinstance(payload.get("response"), dict)
                    else (payload.get("quotaSummary") if isinstance(payload.get("quotaSummary"), dict) else payload)
                )
                has_groups = isinstance(summary_obj, dict) and isinstance(summary_obj.get("groups"), list)
                if (
                    method_path.endswith("RetrieveUserQuotaSummary")
                    and has_groups
                    and (not snapshot.plan_name or snapshot.plan_name.strip().casefold() == "antigravity")
                ):
                    ep_key = (endpoint.pid, endpoint.port)
                    tier_name = self._cached_plan_names.get(ep_key)
                    if tier_name is None:
                        try:
                            st_method, st_body = _RPC_METHODS[1]
                            if self._rpc is not None:
                                st_code, st_payload = self._rpc(endpoint, st_method, st_body)
                            else:
                                st_code, st_payload, _ = _call_connect_rpc_checked(
                                    endpoint, st_method, st_body, session=self._session
                                )
                            if 200 <= st_code < 300:
                                tier_name = extract_antigravity_plan_name(st_payload)
                                if tier_name:
                                    self._cached_plan_names[ep_key] = tier_name
                        except Exception:
                            tier_name = None
                    if tier_name:
                        snapshot = replace(snapshot, plan_name=tier_name)
                return snapshot, status, saw_valid_json
        return None, last_status, saw_valid_json

    def query_all(self, *, plan_scope: str = "all") -> list[UsageSnapshot]:
        if plan_scope not in ("all", "antigravity_plan"):
            raise ConfigurationError(f"Antigravity 不支持套餐范围：{plan_scope}")
        return [self.query()]

    def query(self) -> UsageSnapshot:
        auth_failed = False
        had_transient = False
        saw_valid_json = False

        for attempt in range(2):
            auth_failed = False
            had_transient = False
            saw_valid_json = False
            used_cached = attempt == 0 and self._cached_endpoint is not None
            endpoints = (
                [self._cached_endpoint]
                if used_cached
                else self._discover()
            )
            if not endpoints:
                if used_cached:
                    self._cached_endpoint = None
                    continue
                raise NetworkError("未检测到运行中的 Antigravity 进程，请启动 Antigravity 后重试")

            for ep in endpoints:
                if ep is None:
                    continue
                try:
                    snap, status, ep_valid_json = self._query_endpoint(ep)
                except TransientProviderError:
                    had_transient = True
                    continue
                saw_valid_json = saw_valid_json or ep_valid_json
                if status in (401, 403):
                    auth_failed = True
                    continue
                if snap is not None:
                    self._cached_endpoint = ep
                    return snap
            if used_cached:
                self._cached_endpoint = None
                continue
            self._cached_endpoint = None
            break

        if saw_valid_json:
            raise ParseError("本地 Antigravity 接口未返回可识别的配额数据")
        if auth_failed:
            raise AuthenticationError("本地 Antigravity 会话校验失败，请重试")
        if had_transient:
            raise TransientProviderError("无法连接本机 Antigravity 服务，请稍后重试")
        raise ParseError("本地 Antigravity 接口未返回可识别的配额数据")
