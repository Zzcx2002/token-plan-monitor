"""Live model catalogue for the Claude Code hookup.

The static catalogue in `providers.py` is transcribed from the vendor's official
overview table, so it goes stale the moment a plan ships or retires a model.
This module fetches the plan's *actual* model list from the provider's
OpenAI-compatible endpoint, keeps only the chat models Claude Code can route to,
and merges the result with the static catalogue: curated labels and lightweight
flags survive for known models, newly offered models appear with plain labels,
and retired models drop out.

Fetching is strictly best-effort. Any failure (offline, bad key, unexpected
payload) raises `ModelCatalogError` and the caller falls back to the static
catalogue -- the settings dialog never blocks on the network. Like
`claude_code.py`, this module imports nothing platform specific and never reads
the environment or a home directory on its own: the caller passes the base URL
and key explicitly so every path stays testable.
"""

from __future__ import annotations

import ipaddress
import json
import re
import time
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import requests

from ..providers import ClaudeModelOption
from .claude_code import (
    ANTHROPIC_PATH,
    MIMO_TOKEN_PLAN_HOSTS,
    parse_validated_base_url,
)
from .models import (
    HEAVY_ID_MARKS,
    MODEL_ID_PATTERN,
    PROVIDER_BAILIAN,
    PROVIDER_VOLCENGINE,
    PROVIDER_XIAOMI_MIMO,
    REGION_PATTERN,
    QueryError,
)

#: OpenAI-compatible path that lists the models a plan's inference key can call.
#: Verified live against both official Token Plan hosts (aliyuncs / qianwenaiapi).
MODELS_PATH = "/compatible-mode/v1/models"
MAX_CATALOG_BYTES = 4 * 1024 * 1024
MAX_CATALOG_PAGES = 5
_ANTHROPIC_VERSION = "2023-06-01"
_LOOPBACK_HOSTS = frozenset(("localhost", "127.0.0.1", "::1"))

_NON_CHAT_SUBSTRINGS = (
    "image", "video", "audio", "speech", "embedding", "rerank", "moderation",
    "dall-e", "whisper", "seedream", "seedance", "cosyvoice", "paraformer",
    "sambert", "stable-diffusion", "realtime", "babbage-002", "davinci-002",
)
_NON_CHAT_BOUNDARY_RE = re.compile(
    r"(?:^|[-_/.])(?:wanx?\d*|tts|asr|sora|flux|embed|decision)(?:[-_/.]|$)"
)
_NON_CHAT_ITEM_TYPES = frozenset(("embedding", "image", "audio", "video", "moderation", "tts", "asr", "rerank"))
_NON_CHAT_DOMAINS = frozenset(("imagegeneration", "videogeneration", "3dgeneration", "audio", "embedding"))
_VOLC_AUTH_ERROR_MARKERS = (
    "auth", "signature", "accessdenied", "denied", "unauthorized",
    "forbidden", "credential", "invalidaccesskey", "token",
)


def _is_volc_auth_error(code: str) -> bool:
    lowered = (code or "").lower()
    return bool(lowered and any(marker in lowered for marker in _VOLC_AUTH_ERROR_MARKERS))
_TRAILING_ENDPOINT_SUFFIXES = ("/v1/messages", "/messages", "/responses", "/chat/completions")


class ModelCatalogError(QueryError):
    """The live model list could not be fetched or parsed."""


@dataclass(frozen=True)
class CatalogEndpoint:
    """Resolved model-list endpoint, display origin, protocol, and trust flags."""

    models_url: str
    origin: str
    protocol: str
    is_official: bool
    is_local_proxy: bool


def _is_loopback_host(host: str) -> bool:
    clean = (host or "").strip().lower().strip("[]")
    if not clean:
        return False
    if clean in _LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


def _canonical_origin(parsed: Any) -> str:
    try:
        port = parsed.port
    except ValueError as exc:
        raise ModelCatalogError("Base URL 端口无效") from exc
    host = parsed.hostname
    if not host:
        raise ModelCatalogError("Base URL 缺少主机名")
    if ":" in host:
        host = f"[{host}]"
    default_port = 443 if parsed.scheme == "https" else 80
    return f"{parsed.scheme}://{host}" + (f":{port}" if port not in (None, default_port) else "")


def is_own_local_proxy_url(base_url: str, proxy_port: int | None) -> bool:
    """Return True when ``base_url`` points to this app's running local proxy."""
    if not base_url or not proxy_port or proxy_port <= 0:
        return False
    try:
        parsed = urlsplit(base_url.strip())
    except ValueError:
        return False
    if parsed.scheme != "http" or not _is_loopback_host(parsed.hostname or ""):
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    return port == proxy_port and parsed.path.startswith("/p/")


def _strip_endpoint_suffixes(path: str) -> str:
    clean = path.rstrip("/")
    for suffix in _TRAILING_ENDPOINT_SUFFIXES:
        if clean.endswith(suffix):
            return clean[: -len(suffix)]
    return clean


def resolve_catalog_endpoint(
    base_url: str,
    *,
    provider: str = "",
    scope: str = "claude",
) -> CatalogEndpoint:
    """Resolve ``base_url`` into a normalized model-list endpoint and protocol."""
    try:
        _trimmed, parsed = parse_validated_base_url(base_url)
    except QueryError as exc:
        raise ModelCatalogError(exc.message) from exc

    origin = _canonical_origin(parsed)
    host = (parsed.hostname or "").lower()
    path = _strip_endpoint_suffixes(parsed.path.rstrip("/"))
    base_prefix = f"{parsed.scheme}://{parsed.netloc}"

    def _ep(
        derived_path: str,
        *,
        protocol: str = "openai",
        is_official: bool = False,
        is_local_proxy: bool = False,
    ) -> CatalogEndpoint:
        return CatalogEndpoint(
            models_url=f"{base_prefix}{derived_path}",
            origin=origin,
            protocol=protocol,
            is_official=is_official,
            is_local_proxy=is_local_proxy,
        )

    # Local loopback metering proxy (/p/<account_id>/anthropic or /p/<account_id>/v1)
    if _is_loopback_host(host) and path.startswith("/p/"):
        parts = [part for part in path.split("/") if part]
        if len(parts) < 2:
            raise ModelCatalogError("本地代理地址缺少按量账号 ID")
        return _ep(f"/p/{parts[1]}/v1/models", is_local_proxy=True)

    # Anthropic native API
    if host == "api.anthropic.com" or host.endswith(".anthropic.com"):
        if path in ("", "/v1"):
            return _ep("/v1/models", protocol="anthropic")
        return _ep(path if path.endswith("/models") else f"{path}/models", protocol="anthropic")

    # Volcengine Ark (Agent Plan / Coding Plan / Compatible)
    if host.endswith(".volces.com") and (host.startswith("ark.") or host == "ark.cn-beijing.volces.com"):
        official_ok = provider == PROVIDER_VOLCENGINE and parsed.scheme == "https"
        if path in ("/api/plan", "/api/plan/v3", "/api/plan/v3/models"):
            return _ep("/api/plan/v3/models", is_official=official_ok)
        if path in ("/api/coding", "/api/coding/v3", "/api/coding/v3/models"):
            return _ep("/api/coding/v3/models", is_official=official_ok)
        if path in ("/api/compatible", "/api/v3", "/api/v3/models"):
            return _ep("/api/v3/models", is_official=official_ok)
        return _ep(path if path.endswith("/models") else (f"{path}/models" if path else "/api/v3/models"))

    # Bailian / DashScope / Qianwen
    is_bailian_host = host.endswith((".aliyuncs.com", ".qianwenaiapi.com")) and (
        host.startswith(("token-plan.", "dashscope.", "dashscope-", "coding.", "coding-"))
        or ".dashscope." in host
        or ".maas." in host
    )
    if is_bailian_host:
        is_coding_host = host.startswith(("coding.", "coding-"))
        official_ok = provider == PROVIDER_BAILIAN and parsed.scheme == "https"
        if is_coding_host:
            if path in ("", ANTHROPIC_PATH, f"{ANTHROPIC_PATH}/v1", "/v1", "/v1/models"):
                return _ep("/v1/models", is_official=official_ok)
        else:
            if path in (
                "", ANTHROPIC_PATH, f"{ANTHROPIC_PATH}/v1",
                "/compatible-mode/v1", "/compatible-mode/v1/models",
            ):
                return _ep("/compatible-mode/v1/models", is_official=official_ok)
            if ANTHROPIC_PATH in path:
                root_path = path[: path.find(ANTHROPIC_PATH)]
                return _ep(f"{root_path}/compatible-mode/v1/models")
        return _ep(path if path.endswith("/models") else f"{path}/models")

    # Xiaomi MiMo
    if host in MIMO_TOKEN_PLAN_HOSTS or host == "api.xiaomimimo.com":
        official_ok = (
            provider == PROVIDER_XIAOMI_MIMO
            and parsed.scheme == "https"
            and host in MIMO_TOKEN_PLAN_HOSTS
        )
        if path in ("", "/anthropic", "/anthropic/v1", "/v1", "/v1/models"):
            return _ep("/v1/models", is_official=official_ok)
        return _ep(path if path.endswith("/models") else f"{path}/models")

    # Generic / custom proxy hosts
    if ANTHROPIC_PATH in path:
        root_path = path[: path.find(ANTHROPIC_PATH)]
        derived_path = f"{root_path}{MODELS_PATH}"
    elif path.endswith("/anthropic/v1"):
        root_path = path[: -len("/anthropic/v1")]
        derived_path = f"{root_path}/v1/models"
    elif path.endswith("/anthropic"):
        root_path = path[: -len("/anthropic")]
        derived_path = f"{root_path}/v1/models"
    elif path.endswith("/models"):
        derived_path = path
    elif path.endswith("/compatible-mode/v1") or re.search(r"/v\d+$", path):
        derived_path = f"{path}/models"
    elif scope == "codex":
        derived_path = f"{path}/models" if path else "/v1/models"
    else:
        raise ModelCatalogError("该 Base URL 不支持在线获取模型")
    return _ep(derived_path)


def models_url_for(base_url: str) -> str:
    """Derive the compatible-mode model-list URL from an Anthropic base URL."""
    return resolve_catalog_endpoint(base_url, scope="claude").models_url


def catalog_origin(base_url: str) -> str:
    """Return the actual origin shown before a manual catalogue request."""
    return resolve_catalog_endpoint(base_url, scope="claude").origin


def official_catalog(provider: str, base_url: str, origin: str) -> bool:
    try:
        ep = resolve_catalog_endpoint(base_url, provider=provider, scope="claude")
    except ModelCatalogError:
        return False
    return ep.is_official and origin == ep.origin


def is_chat_model(model_id: str, item: Mapping[str, Any] | None = None) -> bool:
    """True when Claude Code / Codex can route a conversation to this model."""
    if item is not None:
        item_type = item.get("type")
        if isinstance(item_type, str) and item_type.strip().lower() in _NON_CHAT_ITEM_TYPES:
            return False
        domain = item.get("domain")
        if isinstance(domain, str) and domain.strip().lower() in _NON_CHAT_DOMAINS:
            return False
        modalities = item.get("modalities")
        if isinstance(modalities, Mapping):
            outputs = modalities.get("output_modalities")
            if isinstance(outputs, list) and outputs:
                lowered_outputs = {
                    entry.strip().lower() for entry in outputs if isinstance(entry, str) and entry.strip()
                }
                if lowered_outputs and "text" not in lowered_outputs:
                    return False
    lowered = model_id.lower()
    if any(marker in lowered for marker in _NON_CHAT_SUBSTRINGS):
        return False
    return _NON_CHAT_BOUNDARY_RE.search(lowered) is None


def volcengine_plan_catalog_action(base_url: str) -> tuple[str, str] | None:
    """Return ``(OpenAPI action, host_region)`` for Volcengine Plan URLs, else None."""
    try:
        parsed = urlsplit((base_url or "").strip())
    except ValueError:
        return None
    if parsed.scheme != "https":
        return None
    host = (parsed.hostname or "").lower()
    if not (host.endswith(".volces.com") and host.startswith("ark.")):
        return None
    parts = host.split(".")
    host_region = (
        parts[1]
        if (
            len(parts) == 4
            and parts[0] == "ark"
            and parts[2] == "volces"
            and parts[3] == "com"
            and REGION_PATTERN.fullmatch(parts[1]) is not None
        )
        else ""
    )
    path = _strip_endpoint_suffixes(parsed.path.rstrip("/"))
    if path in ("/api/plan", "/api/plan/v3", "/api/plan/v3/models"):
        return ("ListArkAgentPlanModel", host_region)
    if path in ("/api/coding", "/api/coding/v3", "/api/coding/v3/models"):
        return ("ListArkCodingPlanModel", host_region)
    return None


def _extract_volcengine_openapi_error(payload: Mapping[str, Any]) -> tuple[str, str] | None:
    metadata = payload.get("ResponseMetadata")
    err = metadata.get("Error") if isinstance(metadata, Mapping) else None
    if err is None:
        err = payload.get("Error")
    if not isinstance(err, Mapping):
        return None
    code = _sanitize_error_snippet(err.get("Code"), limit=80) if isinstance(err.get("Code"), str) else ""
    message = _sanitize_error_snippet(err.get("Message"), limit=120) if isinstance(err.get("Message"), str) else ""
    if not code and not message:
        return None
    return code, message


def parse_volcengine_plan_model_ids(
    payload: Any,
    *,
    include_auto_alias: bool = True,
) -> tuple[str, ...]:
    """Extract chat model IDs from a Volcengine ``ListArk*PlanModel`` OpenAPI response."""
    if not isinstance(payload, dict):
        raise ModelCatalogError("火山方舟套餐模型响应不是 JSON 对象")
    openapi_err = _extract_volcengine_openapi_error(payload)
    if openapi_err is not None:
        code, message = openapi_err
        detail = f"{code}: {message}" if code and message else (code or message)
        if _is_volc_auth_error(code):
            raise ModelCatalogError(f"火山方舟 AK/SK 鉴权失败，请检查「账号」页凭据：{detail}")
        raise ModelCatalogError(f"火山方舟 OpenAPI 错误：{detail}")
    result = payload.get("Result", payload)
    if not isinstance(result, dict):
        raise ModelCatalogError("火山方舟套餐模型响应缺少 Result 对象")
    datas = result.get("Datas")
    if not isinstance(datas, list):
        raise ModelCatalogError("火山方舟套餐模型响应缺少 Datas 数组")
    seen: set[str] = set()
    ids: list[str] = []
    for item in datas:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("ModelID")
        if not isinstance(raw_id, str):
            raw_id = item.get("model_id")
        if not isinstance(raw_id, str):
            raw_id = item.get("id")
        if not isinstance(raw_id, str):
            continue
        model_id = raw_id.strip()
        if not model_id or MODEL_ID_PATTERN.fullmatch(model_id) is None:
            continue
        if not is_chat_model(model_id, item) or model_id in seen:
            continue
        seen.add(model_id)
        ids.append(model_id)
    if not ids:
        raise ModelCatalogError("模型列表为空")
    if include_auto_alias and "ark-code-latest" not in seen:
        ids.insert(0, "ark-code-latest")
    return tuple(ids)


def _sanitize_error_snippet(raw: Any, limit: int = 120) -> str:
    if not isinstance(raw, str):
        return ""
    clean = " ".join(raw.split())
    return clean[:limit]


def _extract_payload_error(payload: Mapping[str, Any]) -> str:
    err = payload.get("error")
    if isinstance(err, Mapping):
        msg = _sanitize_error_snippet(err.get("message") or err.get("msg") or err.get("code"))
        if msg:
            return msg
    elif isinstance(err, str) and err.strip():
        return _sanitize_error_snippet(err)
    if payload.get("success") is False:
        msg = _sanitize_error_snippet(payload.get("message") or payload.get("msg"))
        if msg:
            return msg
    code = payload.get("code")
    if code not in (None, 0, "0", 200, "200") and not any(
        k in payload for k in ("data", "models", "items")
    ):
        msg = _sanitize_error_snippet(payload.get("message") or payload.get("msg") or str(code))
        if msg:
            return msg
    return ""


def parse_model_ids(payload: Any) -> tuple[str, ...]:
    """Extract chat-model ids from a `/models` JSON response."""
    if not isinstance(payload, dict):
        raise ModelCatalogError("模型列表响应不是 JSON 对象")
    err_msg = _extract_payload_error(payload)
    if err_msg:
        raise ModelCatalogError(f"模型列表接口返回错误：{err_msg}")
    if "data" in payload:
        items_raw = payload.get("data")
        if not isinstance(items_raw, list):
            raise ModelCatalogError("模型列表响应缺少 data 数组")
        allow_name_fallback = False
    elif isinstance(payload.get("models"), list):
        items_raw = payload["models"]
        allow_name_fallback = True
    elif isinstance(payload.get("items"), list):
        items_raw = payload["items"]
        allow_name_fallback = True
    else:
        raise ModelCatalogError("模型列表响应缺少 data 数组")

    seen: set[str] = set()
    ids: list[str] = []
    for item in items_raw:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        if not isinstance(raw_id, str) and allow_name_fallback:
            raw_id = item.get("name")
        if not isinstance(raw_id, str):
            continue
        model_id = raw_id.strip()
        if not model_id or MODEL_ID_PATTERN.fullmatch(model_id) is None:
            continue
        if not is_chat_model(model_id, item) or model_id in seen:
            continue
        seen.add(model_id)
        ids.append(model_id)
    return tuple(ids)


def openai_models_url_for(base_url: str) -> str:
    """Derive an OpenAI ``/models`` URL from a Codex-compatible ``base_url``."""
    return resolve_catalog_endpoint(base_url, scope="codex").models_url


def openai_catalog_origin(base_url: str) -> str:
    """Return the origin shown before a manual Codex-provider catalogue request."""
    return resolve_catalog_endpoint(base_url, scope="codex").origin


def official_openai_catalog(provider: str, base_url: str, origin: str) -> bool:
    try:
        ep = resolve_catalog_endpoint(base_url, provider=provider, scope="codex")
    except ModelCatalogError:
        return False
    return ep.is_official and origin == ep.origin


def _validate_api_key(api_key: str) -> str:
    clean = (api_key or "").strip()
    if not clean:
        raise ModelCatalogError("请先填写推理 API Key")
    if any(ord(ch) < 33 or ord(ch) > 126 for ch in clean):
        raise ModelCatalogError("推理 API Key 包含非法或非 ASCII 字符，请检查后重试")
    return clean


def _resolve_proxies_for_url(url: str) -> dict[str, str] | None:
    try:
        host = (urlsplit(url).hostname or "").strip()
    except ValueError:
        return None
    if not host or _is_loopback_host(host) or urllib.request.proxy_bypass(host):
        return None
    raw = urllib.request.getproxies()
    proxies = {
        scheme.lower(): proxy_url.strip()
        for scheme, proxy_url in raw.items()
        if scheme.lower() != "no" and isinstance(proxy_url, str) and proxy_url.strip()
    }
    return proxies or None


def _looks_like_html(response: Any, raw_bytes: bytes) -> bool:
    headers = getattr(response, "headers", None)
    if isinstance(headers, Mapping):
        ctype = str(headers.get("Content-Type") or headers.get("content-type") or "").lower()
        if "text/html" in ctype:
            return True
    head = raw_bytes[:256].lstrip().lower()
    return head.startswith((b"<!doctype", b"<html"))


def _read_bounded_bytes(
    response: Any,
    *,
    max_bytes: int,
    deadline: float | None,
    truncate_on_limit: bool = False,
) -> bytes:
    iter_content = getattr(response, "iter_content", None)
    if not callable(iter_content):
        return b""
    chunks: list[bytes] = []
    total = 0
    for chunk in iter_content(chunk_size=65536):
        if deadline is not None and time.monotonic() > deadline:
            raise ModelCatalogError("获取模型列表超时，请检查网络或代理设置")
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            if truncate_on_limit:
                chunks.append(chunk)
                return b"".join(chunks)[:max_bytes]
            raise ModelCatalogError("模型列表响应体过大")
        chunks.append(chunk)
    return b"".join(chunks)


def _decode_json_payload(response: Any, raw_bytes: bytes) -> Any:
    if _looks_like_html(response, raw_bytes):
        raise ModelCatalogError("接口返回了网页而非 JSON，请检查 Base URL 是否正确")
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ModelCatalogError("模型列表响应编码无效，无法解析 JSON") from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise ModelCatalogError("模型列表响应不是有效 JSON") from exc


def _extract_http_error_detail(response: Any) -> str:
    try:
        if callable(getattr(response, "iter_content", None)):
            raw_bytes = _read_bounded_bytes(
                response, max_bytes=8192, deadline=None, truncate_on_limit=True
            )
            if not raw_bytes:
                return ""
            payload = json.loads(raw_bytes.decode("utf-8-sig"))
        elif callable(getattr(response, "json", None)):
            payload = response.json()
        else:
            return ""
    except Exception:
        return ""
    return _extract_payload_error(payload) if isinstance(payload, Mapping) else ""


def _http_status_error(status: int, detail: str) -> ModelCatalogError:
    suffix = f"：{detail}" if detail else ""
    if 300 <= status < 400:
        return ModelCatalogError(f"模型列表接口触发重定向（HTTP {status}），已拒绝转发密钥，请检查 Base URL")
    if status in (401, 403):
        return ModelCatalogError(f"鉴权失败（HTTP {status}），请检查推理 API Key 或权限{suffix}")
    if status == 404:
        return ModelCatalogError("该地址不支持在线获取模型列表（HTTP 404）")
    if status == 429:
        return ModelCatalogError(f"请求过于频繁（HTTP 429），请稍后重试{suffix}")
    if 500 <= status < 600:
        return ModelCatalogError(f"服务端异常（HTTP {status}），请稍后重试{suffix}")
    return ModelCatalogError(f"模型列表接口返回 HTTP {status}{suffix}")


def _append_query_param(url: str, key: str, value: str) -> str:
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{key}={quote(value, safe='')}"


def _fetch_model_ids_at_url(
    url: str,
    api_key: str,
    session: Any = None,
    timeout: float = 15,
    *,
    protocol: str = "openai",
    proxy_token: str = "",
) -> tuple[str, ...]:
    clean_proxy_token = (proxy_token or "").strip()
    raw_key = (api_key or "").strip()
    clean_key = _validate_api_key(api_key) if (raw_key or not clean_proxy_token) else ""
    owned_session = session is None
    http = session if session is not None else requests.Session()
    if owned_session:
        http.verify = True
        http.trust_env = False
    headers: dict[str, str] = {"Accept": "application/json"}
    if clean_key:
        if protocol == "anthropic":
            headers["x-api-key"] = clean_key
            headers["anthropic-version"] = _ANTHROPIC_VERSION
        else:
            headers["Authorization"] = f"Bearer {clean_key}"
    if clean_proxy_token:
        headers["X-TPM-Proxy-Token"] = clean_proxy_token

    is_real_session = isinstance(http, requests.Session)
    timeout_val = float(timeout) if isinstance(timeout, (int, float)) else 15.0
    effective_timeout: Any = (min(5.0, timeout_val), timeout_val) if is_real_session else timeout
    deadline = time.monotonic() + max(timeout_val, 15.0)
    remaining_bytes = MAX_CATALOG_BYTES

    next_url = _append_query_param(url, "limit", "100") if protocol == "anthropic" else url
    seen_cursors: set[str] = set()
    all_ids: list[str] = []
    seen_ids: set[str] = set()

    try:
        for _page in range(MAX_CATALOG_PAGES):
            response = None
            try:
                get_kwargs: dict[str, Any] = {
                    "headers": headers,
                    "timeout": effective_timeout,
                    # A redirect could forward the inference key to another host.
                    "allow_redirects": False,
                }
                if is_real_session:
                    get_kwargs["stream"] = True
                if owned_session:
                    proxies = _resolve_proxies_for_url(next_url)
                    if proxies is not None:
                        get_kwargs["proxies"] = proxies
                response = http.get(next_url, **get_kwargs)
                if response.status_code != 200:
                    raise _http_status_error(response.status_code, _extract_http_error_detail(response))
                if callable(getattr(response, "iter_content", None)):
                    raw_bytes = _read_bounded_bytes(
                        response, max_bytes=remaining_bytes, deadline=deadline
                    )
                    remaining_bytes -= len(raw_bytes)
                    payload = _decode_json_payload(response, raw_bytes)
                else:
                    try:
                        payload = response.json()
                    except ValueError as exc:
                        raise ModelCatalogError("模型列表响应不是有效 JSON") from exc
            except UnicodeEncodeError as exc:
                raise ModelCatalogError("推理 API Key 包含非 ASCII 字符，请检查后重试") from exc
            except requests.Timeout as exc:
                raise ModelCatalogError("获取模型列表超时，请检查网络或代理设置") from exc
            except requests.exceptions.SSLError as exc:
                raise ModelCatalogError("TLS/SSL 证书校验失败，请检查网络或代理设置") from exc
            except requests.exceptions.ProxyError as exc:
                raise ModelCatalogError("系统代理连接失败，请检查代理设置") from exc
            except requests.RequestException as exc:
                raise ModelCatalogError("无法连接模型列表接口") from exc
            finally:
                if response is not None and callable(getattr(response, "close", None)):
                    response.close()

            page_ids = parse_model_ids(payload)
            for model_id in page_ids:
                if model_id not in seen_ids:
                    seen_ids.add(model_id)
                    all_ids.append(model_id)

            if not (
                protocol == "anthropic"
                and isinstance(payload, Mapping)
                and payload.get("has_more") is True
                and isinstance(payload.get("last_id"), str)
                and payload["last_id"].strip()
            ):
                break
            cursor = payload["last_id"].strip()
            if cursor in seen_cursors or remaining_bytes <= 0 or time.monotonic() >= deadline:
                break
            seen_cursors.add(cursor)
            next_url = _append_query_param(_append_query_param(url, "limit", "100"), "after_id", cursor)
    finally:
        if owned_session:
            http.close()

    if not all_ids:
        raise ModelCatalogError("模型列表为空")
    return tuple(all_ids)


def fetch_volcengine_plan_model_ids(
    action: str,
    access_key_id: str,
    secret_access_key: str,
    region: str = "cn-beijing",
    session: Any = None,
    timeout: float = 15,
    *,
    body: bytes = b"{}",
) -> tuple[str, ...]:
    """Query Volcengine Ark Plan models via control-plane OpenAPI (VolcSignatureV4)."""
    from ..providers.volcengine_signer import OPENAPI_HOST, sign_request

    ak = (access_key_id or "").strip()
    sk = (secret_access_key or "").strip()
    if not ak or not sk:
        raise ModelCatalogError("需使用火山方舟 AK/SK 查询套餐模型，请先在「账号」页配置")
    clean_region = (region or "").strip() or "cn-beijing"
    if (
        any(ord(ch) < 33 or ord(ch) > 126 for ch in ak)
        or any(ord(ch) < 33 or ord(ch) > 126 for ch in clean_region)
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in sk)
    ):
        raise ModelCatalogError("火山方舟 AK/SK 或 Region 包含非法或非 ASCII 字符，请检查「账号」页凭据")
    try:
        signed = sign_request(ak, sk, action, clean_region, body=body)
    except QueryError as exc:
        raise ModelCatalogError(exc.message) from exc
    if not signed.url.startswith(f"https://{OPENAPI_HOST}/"):
        raise ModelCatalogError("拒绝访问非官方火山方舟 OpenAPI 地址")

    owned_session = session is None
    http = session if session is not None else requests.Session()
    if owned_session:
        http.verify = True
        http.trust_env = False
    is_real_session = isinstance(http, requests.Session)
    timeout_val = float(timeout) if isinstance(timeout, (int, float)) else 15.0
    effective_timeout: Any = (min(5.0, timeout_val), timeout_val) if is_real_session else timeout
    deadline = time.monotonic() + max(timeout_val, 15.0)
    try:
        response = None
        try:
            post_kwargs: dict[str, Any] = {
                "headers": signed.headers,
                "data": signed.body,
                "timeout": effective_timeout,
                "allow_redirects": False,
            }
            if is_real_session:
                post_kwargs["stream"] = True
            if owned_session:
                proxies = _resolve_proxies_for_url(signed.url)
                if proxies is not None:
                    post_kwargs["proxies"] = proxies
            response = http.post(signed.url, **post_kwargs)
            if response.status_code != 200:
                code = ""
                message = ""
                detail = ""
                err_payload: Any = None
                try:
                    if callable(getattr(response, "iter_content", None)):
                        raw_err = _read_bounded_bytes(
                            response, max_bytes=8192, deadline=deadline, truncate_on_limit=True
                        )
                        if raw_err:
                            err_payload = json.loads(raw_err.decode("utf-8-sig"))
                    elif callable(getattr(response, "json", None)):
                        err_payload = response.json()
                except Exception:
                    err_payload = None
                if isinstance(err_payload, Mapping):
                    openapi_err = _extract_volcengine_openapi_error(err_payload)
                    if openapi_err is not None:
                        code, message = openapi_err
                        detail = f"{code}: {message}" if code and message else (code or message)
                    else:
                        detail = _extract_payload_error(err_payload)
                if response.status_code in (401, 403) or _is_volc_auth_error(code):
                    suffix = f"：{detail}" if detail else ""
                    raise ModelCatalogError(
                        f"火山方舟 AK/SK 鉴权失败（HTTP {response.status_code}），请检查「账号」页凭据{suffix}"
                    )
                if detail:
                    raise ModelCatalogError(f"火山方舟 OpenAPI 错误（HTTP {response.status_code}）：{detail}")
                if 300 <= response.status_code < 400:
                    raise ModelCatalogError(
                        f"火山方舟 OpenAPI 触发重定向（HTTP {response.status_code}），已拒绝转发凭据"
                    )
                raise _http_status_error(response.status_code, "")
            if callable(getattr(response, "iter_content", None)):
                raw_bytes = _read_bounded_bytes(
                    response, max_bytes=MAX_CATALOG_BYTES, deadline=deadline
                )
                payload = _decode_json_payload(response, raw_bytes)
            else:
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise ModelCatalogError("模型列表响应不是有效 JSON") from exc
        except UnicodeEncodeError as exc:
            raise ModelCatalogError("火山方舟 AK/SK 或 Region 包含非 ASCII 字符，请检查「账号」页凭据") from exc
        except requests.Timeout as exc:
            raise ModelCatalogError("获取模型列表超时，请检查网络或代理设置") from exc
        except requests.exceptions.SSLError as exc:
            raise ModelCatalogError("TLS/SSL 证书校验失败，请检查网络或代理设置") from exc
        except requests.exceptions.ProxyError as exc:
            raise ModelCatalogError("系统代理连接失败，请检查代理设置") from exc
        except requests.RequestException as exc:
            raise ModelCatalogError("无法连接模型列表接口") from exc
        finally:
            if response is not None and callable(getattr(response, "close", None)):
                response.close()
    finally:
        if owned_session:
            http.close()

    return parse_volcengine_plan_model_ids(payload)


def _fetch_catalog(
    base_url: str,
    api_key: str,
    *,
    scope: str,
    session: Any = None,
    timeout: float = 15,
    provider: str = "",
    proxy_token: str = "",
    credentials: Any = None,
    region: str = "",
) -> tuple[str, ...]:
    ep = resolve_catalog_endpoint(base_url, provider=provider, scope=scope)
    effective_proxy_token = proxy_token if ep.is_local_proxy else ""
    plan_action = volcengine_plan_catalog_action(base_url)
    if plan_action is not None and provider in ("", PROVIDER_VOLCENGINE):
        action, host_region = plan_action
        ak = (getattr(credentials, "access_key_id", "") or "").strip() if credentials is not None else ""
        sk = (getattr(credentials, "secret_access_key", "") or "").strip() if credentials is not None else ""
        if ak and sk:
            return fetch_volcengine_plan_model_ids(
                action,
                ak,
                sk,
                region=(region or "").strip() or host_region or "cn-beijing",
                session=session,
                timeout=timeout,
            )
        if provider == PROVIDER_VOLCENGINE and not (api_key or "").strip():
            raise ModelCatalogError("需使用火山方舟 AK/SK 查询套餐模型，请先在「账号」页配置")
        try:
            return _fetch_model_ids_at_url(
                ep.models_url,
                api_key,
                session=session,
                timeout=timeout,
                protocol=ep.protocol,
                proxy_token=effective_proxy_token,
            )
        except ModelCatalogError as exc:
            for code in ("401", "403", "404"):
                if f"HTTP {code}" in exc.message:
                    raise ModelCatalogError(
                        f"火山方舟套餐需用 AK/SK 获取模型（HTTP {code}），请先在「账号」页配置"
                    ) from exc
            raise
    return _fetch_model_ids_at_url(
        ep.models_url,
        api_key,
        session=session,
        timeout=timeout,
        protocol=ep.protocol,
        proxy_token=effective_proxy_token,
    )


def fetch_model_ids(
    base_url: str,
    api_key: str,
    session: Any = None,
    timeout: float = 15,
    *,
    provider: str = "",
    proxy_token: str = "",
    credentials: Any = None,
    region: str = "",
) -> tuple[str, ...]:
    """GET the live model list with the inference key (or AK/SK for Ark Plan)."""
    return _fetch_catalog(
        base_url,
        api_key,
        scope="claude",
        session=session,
        timeout=timeout,
        provider=provider,
        proxy_token=proxy_token,
        credentials=credentials,
        region=region,
    )


def fetch_openai_model_ids(
    base_url: str,
    api_key: str,
    session: Any = None,
    timeout: float = 15,
    *,
    provider: str = "",
    proxy_token: str = "",
    credentials: Any = None,
    region: str = "",
) -> tuple[str, ...]:
    """GET the live OpenAI-compatible ``/models`` list (or AK/SK for Ark Plan)."""
    return _fetch_catalog(
        base_url,
        api_key,
        scope="codex",
        session=session,
        timeout=timeout,
        provider=provider,
        proxy_token=proxy_token,
        credentials=credentials,
        region=region,
    )


def catalog_cache_url_key(base_url: str, *, scope: str = "claude") -> str:
    """Return normalized models URL used as the storage cache bucket key."""
    trimmed = (base_url or "").strip()
    if not trimmed:
        return ""
    try:
        return resolve_catalog_endpoint(trimmed, scope=scope).models_url
    except ModelCatalogError:
        return trimmed.rstrip("/")


def is_official_catalog_url(provider: str, base_url: str, *, scope: str = "claude") -> bool:
    """True when ``base_url`` resolves to an official catalog endpoint for ``provider``."""
    if not provider or not (base_url or "").strip():
        return False
    try:
        return resolve_catalog_endpoint(base_url, provider=provider, scope=scope).is_official
    except ModelCatalogError:
        return False


def _infer_lightweight(model_id: str) -> bool:
    return not any(mark in model_id.lower() for mark in HEAVY_ID_MARKS)


def merge_model_options(
    static_options: tuple[ClaudeModelOption, ...],
    fetched_ids: tuple[str, ...],
) -> tuple[ClaudeModelOption, ...]:
    """Merge live ids with the curated catalogue into the effective model list.

    Curated models keep their labels, lightweight flags and catalogue order, but
    only while the plan still offers them; newly offered models are appended in
    server order with plain labels and an inferred lightweight flag. The result
    is exactly the live chat-model set, so a retired model disappears and a new
    one appears without any hand-maintained transcription.
    """
    fetched_set = set(fetched_ids)
    merged: list[ClaudeModelOption] = []
    seen: set[str] = set()
    for option in static_options:
        if option.id in fetched_set and option.id not in seen:
            merged.append(option)
            seen.add(option.id)
    for model_id in fetched_ids:
        if model_id not in seen:
            merged.append(
                ClaudeModelOption(
                    id=model_id,
                    label=model_id,
                    lightweight=_infer_lightweight(model_id),
                )
            )
            seen.add(model_id)
    return tuple(merged)
