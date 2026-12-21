"""Shared HTTP, error, and chat-model filtering helpers for model catalog fetching."""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import time
import urllib.request
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlsplit

from .models import QueryError

logger = logging.getLogger(__name__)

MAX_CATALOG_BYTES = 4 * 1024 * 1024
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
_TRAILING_ENDPOINT_SUFFIXES = ("/v1/messages", "/messages", "/responses", "/chat/completions")


class ModelCatalogError(QueryError):
    """The live model list could not be fetched or parsed."""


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


def _strip_endpoint_suffixes(path: str) -> str:
    clean = path.rstrip("/")
    for suffix in _TRAILING_ENDPOINT_SUFFIXES:
        if clean.endswith(suffix):
            return clean[: -len(suffix)]
    return clean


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
    except (ValueError, OSError, TypeError, AttributeError, QueryError):
        logger.debug("Failed to extract error detail from model catalog HTTP response", exc_info=True)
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
        return ModelCatalogError(f"请求过于频繁（HTTP {status}），请稍后重试{suffix}")
    if 500 <= status < 600:
        return ModelCatalogError(f"服务端异常（HTTP {status}），请稍后重试{suffix}")
    return ModelCatalogError(f"模型列表接口返回 HTTP {status}{suffix}")


def _append_query_param(url: str, key: str, value: str) -> str:
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{key}={quote(value, safe='')}"
