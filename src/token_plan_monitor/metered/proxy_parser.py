"""Pure HTTP route, body, and SSE/JSON usage parsing helpers for the local metering proxy."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit

from ..core.models import ConfigurationError
from .models import MeteredAccountConfig, TokenUsageBreakdown


class _ProxyHttpError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _has_unsafe_path(rest: str) -> bool:
    decoded = unquote(unquote(rest))
    for candidate in (rest, decoded):
        if "\\" in candidate or "\x00" in candidate:
            return True
        if any(ord(ch) < 32 for ch in candidate):
            return True
        if any(seg in ("..", ".") for seg in candidate.split("/") if seg):
            return True
    return False


def _is_allowed_loopback_host(host_header: str | None) -> bool:
    if not host_header or not host_header.strip():
        return False
    raw = host_header.strip()
    if "@" in raw:
        return False
    try:
        parsed = urlsplit(f"http://{raw}")
    except ValueError:
        return False
    if parsed.path or parsed.query or parsed.fragment:
        return False
    return parsed.hostname in ("127.0.0.1", "localhost", "::1")


def _extract_bearer_token(auth_header: str | None) -> str | None:
    if not auth_header:
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        tok = parts[1].strip()
        return tok or None
    return None


def _read_chunked_body(rfile: Any, max_bytes: int = 32 * 1024 * 1024) -> bytes:
    """Decode an HTTP/1.1 Transfer-Encoding: chunked request body up to max_bytes."""
    out = bytearray()
    while True:
        size_line = rfile.readline(65536)
        if not size_line:
            raise _ProxyHttpError(400, "Truncated chunked header")
        if not size_line.endswith(b"\n"):
            raise _ProxyHttpError(400, "Oversized chunked header line")
        raw_size = size_line.rstrip(b"\r\n").split(b";", 1)[0].strip()
        if not raw_size:
            raise _ProxyHttpError(400, "Empty chunked size")
        try:
            chunk_size = int(raw_size, 16)
        except ValueError as exc:
            raise _ProxyHttpError(400, "Invalid chunked size") from exc
        if chunk_size < 0:
            raise _ProxyHttpError(400, "Invalid negative chunk size")
        if chunk_size == 0:
            while True:
                trailer = rfile.readline(65536)
                if not trailer or trailer in (b"\r\n", b"\n"):
                    break
                if not trailer.endswith(b"\n"):
                    raise _ProxyHttpError(400, "Oversized chunked trailer")
            return bytes(out)
        if len(out) + chunk_size > max_bytes:
            raise _ProxyHttpError(413, "Request body too large")
        chunk_data = rfile.read(chunk_size)
        if len(chunk_data) != chunk_size:
            raise _ProxyHttpError(400, "Truncated chunked body")
        out.extend(chunk_data)
        crlf = rfile.readline(4)
        if crlf not in (b"\r\n", b"\n"):
            raise _ProxyHttpError(400, "Invalid chunk terminator")


@dataclass(frozen=True)
class ProxyAccountRoute:
    config: MeteredAccountConfig
    upstream_url: str
    anthropic_upstream_url: str
    api_key: str | None = None


def parse_proxy_route_path(raw_path: str) -> tuple[str, str, str] | None:
    """Parse ``/p/<account_id>/<rest_path>?query`` -> ``(account_id, rest_path, query)``."""
    parts = urlsplit(raw_path)
    path = parts.path
    if not path.startswith("/p/"):
        return None
    tail = path[3:]
    if "/" in tail:
        account_id, rest = tail.split("/", 1)
    else:
        account_id, rest = tail, ""
    if not account_id or _has_unsafe_path(account_id):
        return None
    if _has_unsafe_path(rest):
        return None
    return account_id, rest, parts.query


def _is_anthropic_protocol(rest_path: str, headers: Mapping[str, str] | None = None) -> bool:
    clean = rest_path.lstrip("/").lower()
    if (
        clean == "anthropic"
        or clean.startswith("anthropic/")
        or clean in ("v1/messages", "messages", "v1/messages/count_tokens")
        or clean.startswith(("v1/messages/", "messages/"))
    ):
        return True
    if headers:
        return any(k.lower() == "anthropic-version" for k in headers)
    return False


def resolve_target_url(
    route: ProxyAccountRoute,
    rest_path: str,
    query: str,
    headers: Mapping[str, str] | None = None,
) -> str:
    """Build final upstream HTTPS URL from validated account base + request subpath."""
    clean_rest = rest_path.lstrip("/")
    if _has_unsafe_path(clean_rest):
        raise ConfigurationError("代理请求路径包含非法片段")
    if clean_rest.startswith("anthropic/"):
        base = route.anthropic_upstream_url or route.upstream_url
        clean_rest = clean_rest[len("anthropic/"):]
    elif clean_rest == "anthropic":
        base = route.anthropic_upstream_url or route.upstream_url
        clean_rest = ""
    elif _is_anthropic_protocol(clean_rest, headers):
        base = route.anthropic_upstream_url or route.upstream_url
    else:
        base = route.upstream_url

    # Avoid doubling /v1 or /v3 when client sends /v1/... or /v3/... onto a .../v1 or .../v3 base
    m = re.search(r"/(v\d+)$", base)
    if m:
        ver = m.group(1)
        for prefix in (ver, "v1"):
            if clean_rest == prefix:
                clean_rest = ""
                break
            if clean_rest.startswith(f"{prefix}/"):
                clean_rest = clean_rest[len(prefix) + 1 :]
                break
    url = f"{base}/{clean_rest}" if clean_rest else base
    if query:
        url = f"{url}?{query}"

    base_parts = urlsplit(base)
    final_parts = urlsplit(url)
    if (
        final_parts.scheme != "https"
        or final_parts.scheme != base_parts.scheme
        or final_parts.netloc != base_parts.netloc
    ):
        raise ConfigurationError("代理目标地址与上游域名不一致")
    return url


MAX_FULL_JSON_PARSE_BYTES = 2 * 1024 * 1024
_CHEAP_MODEL_RE = re.compile(rb'"model"\s*:\s*"([^"\\]{1,120})"')
_CHEAP_STREAM_RE = re.compile(rb'"stream"\s*:\s*(true|false)')


def _extract_metadata_cheap(body: bytes) -> tuple[str | None, bool]:
    """Extract ``(model, is_stream)`` from head/tail slices of oversized bodies without full JSON parse."""
    head = body[:65536]
    tail = body[-65536:] if len(body) > 65536 else b""
    req_model: str | None = None
    for window in (head, tail):
        if not window:
            continue
        m_match = _CHEAP_MODEL_RE.search(window)
        if m_match:
            candidate = m_match.group(1).decode("utf-8", errors="ignore").strip()
            if candidate:
                req_model = candidate
                break
    is_stream = False
    for window in (head, tail):
        if not window:
            continue
        s_match = _CHEAP_STREAM_RE.search(window)
        if s_match:
            is_stream = s_match.group(1) == b"true"
            break
    return req_model, is_stream


def _extract_request_metadata(body: bytes) -> tuple[str | None, bool]:
    """Read-only extraction of ``(request_model, is_stream)`` without re-serializing JSON."""
    if not body:
        return None, False
    if len(body) > MAX_FULL_JSON_PARSE_BYTES:
        return _extract_metadata_cheap(body)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, False
    if not isinstance(payload, dict):
        return None, False
    model = payload.get("model")
    req_model = str(model).strip() if isinstance(model, str) and model.strip() else None
    is_stream = bool(payload.get("stream", False))
    return req_model, is_stream


def _maybe_inject_stream_usage(body: bytes, rest_path: str) -> tuple[bytes, str | None, bool]:
    """Return ``(forward_body, request_model, is_stream)`` without storing prompt text."""
    if not body:
        return body, None, False
    if len(body) > MAX_FULL_JSON_PARSE_BYTES:
        req_model, is_stream = _extract_metadata_cheap(body)
        return body, req_model, is_stream
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return body, None, False
    if not isinstance(payload, dict):
        return body, None, False

    model = payload.get("model")
    req_model = str(model).strip() if isinstance(model, str) and model.strip() else None
    is_stream = bool(payload.get("stream", False))

    if (
        is_stream
        and "chat/completions" in rest_path.lower()
        and "stream_options" not in payload
    ):
        payload["stream_options"] = {"include_usage": True}
        try:
            updated = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            return updated, req_model, True
        except (TypeError, ValueError):
            return body, req_model, True
    return body, req_model, is_stream


def _non_neg(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def extract_usage_from_payload(payload: Any) -> tuple[str | None, TokenUsageBreakdown | None]:
    """Extract normalized ``(model, TokenUsageBreakdown)`` from an OpenAI or Anthropic JSON dict."""
    if not isinstance(payload, dict):
        return None, None
    model = payload.get("model")
    model_str = str(model).strip() if isinstance(model, str) and model.strip() else None

    # Anthropic message_start embeds usage inside payload["message"];
    # OpenAI Responses API response.completed embeds inside payload["response"].
    msg = payload.get("message")
    resp_obj = payload.get("response")
    usage_obj: Any = None
    if isinstance(msg, dict):
        if not model_str and isinstance(msg.get("model"), str):
            model_str = msg["model"].strip()
        usage_obj = msg.get("usage")
    if not isinstance(usage_obj, dict) and isinstance(resp_obj, dict):
        if not model_str and isinstance(resp_obj.get("model"), str):
            model_str = resp_obj["model"].strip()
        usage_obj = resp_obj.get("usage")
    if not isinstance(usage_obj, dict):
        usage_obj = payload.get("usage")

    if not isinstance(usage_obj, dict):
        return model_str, None

    # OpenAI / DeepSeek / Volcengine / MiMo style
    if "prompt_tokens" in usage_obj or "completion_tokens" in usage_obj:
        prompt_tokens = _non_neg(usage_obj.get("prompt_tokens", 0))
        completion_tokens = _non_neg(usage_obj.get("completion_tokens", 0))

        cached = _non_neg(usage_obj.get("prompt_cache_hit_tokens", 0))
        cache_write = _non_neg(usage_obj.get("cache_creation_input_tokens", 0))
        details = usage_obj.get("prompt_tokens_details")
        if isinstance(details, dict):
            cached = max(cached, _non_neg(details.get("cached_tokens", 0)))
            cache_write = max(cache_write, _non_neg(details.get("cache_creation_input_tokens", 0)))

        # OpenAI/DeepSeek/Volcengine report cached/cache_write inside prompt_tokens;
        # subtract them so input_tokens = uncached input without double-counting.
        if cached + cache_write <= prompt_tokens:
            uncached_input = max(0, prompt_tokens - cached - cache_write)
        elif cached <= prompt_tokens:
            uncached_input = max(0, prompt_tokens - cached)
        else:
            uncached_input = prompt_tokens
        miss_tokens = usage_obj.get("prompt_cache_miss_tokens")
        if miss_tokens is not None:
            uncached_input = _non_neg(miss_tokens)

        reasoning = 0
        comp_details = usage_obj.get("completion_tokens_details")
        if isinstance(comp_details, dict):
            reasoning = _non_neg(comp_details.get("reasoning_tokens", 0))

        return model_str, TokenUsageBreakdown(
            input_tokens=uncached_input,
            output_tokens=completion_tokens,
            cache_read_tokens=cached,
            cache_write_tokens=cache_write,
            reasoning_tokens=reasoning,
            requests=1,
            reasoning_included_in_output=True,
        )

    # OpenAI Responses API & Anthropic style
    if "input_tokens" in usage_obj or "output_tokens" in usage_obj:
        in_tok = _non_neg(usage_obj.get("input_tokens", 0))
        out_tok = _non_neg(usage_obj.get("output_tokens", 0))
        if "input_tokens_details" in usage_obj or "output_tokens_details" in usage_obj:
            in_details = usage_obj.get("input_tokens_details")
            cached = _non_neg(in_details.get("cached_tokens", 0)) if isinstance(in_details, dict) else 0
            uncached_in = max(0, in_tok - cached) if cached <= in_tok else in_tok
            out_details = usage_obj.get("output_tokens_details")
            reasoning = _non_neg(out_details.get("reasoning_tokens", 0)) if isinstance(out_details, dict) else 0
            return model_str, TokenUsageBreakdown(
                input_tokens=uncached_in,
                output_tokens=out_tok,
                cache_read_tokens=cached,
                cache_write_tokens=_non_neg(usage_obj.get("cache_creation_input_tokens", 0)),
                reasoning_tokens=reasoning,
                requests=1,
                reasoning_included_in_output=True,
            )
        return model_str, TokenUsageBreakdown(
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=_non_neg(usage_obj.get("cache_read_input_tokens", 0)),
            cache_write_tokens=_non_neg(usage_obj.get("cache_creation_input_tokens", 0)),
            reasoning_tokens=_non_neg(usage_obj.get("thinking_tokens", 0)),
            requests=1,
            reasoning_included_in_output=False,
        )

    return model_str, None


class _SSEUsageAccumulator:
    """Incrementally captures final token usage from OpenAI or Anthropic SSE data lines."""

    def __init__(self, fallback_model: str | None = None) -> None:
        self.model: str | None = fallback_model
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read_tokens = 0
        self.cache_write_tokens = 0
        self.reasoning_tokens = 0
        self.reasoning_included_in_output: bool | None = None
        self.has_usage = False
        self.aborted = False
        self._saw_anthropic_start = False
        self._saw_anthropic_delta = False
        self._oversized_data_line: bool | None = None
        self._buf = bytearray()

    def feed_bytes(self, chunk: bytes) -> None:
        self._buf.extend(chunk)
        while True:
            idx = self._buf.find(b"\n")
            if idx < 0:
                if len(self._buf) > 512 * 1024:
                    if self._oversized_data_line is None:
                        self._oversized_data_line = self._buf.lstrip().startswith(b"data:")
                    # Keep a rolling 64 KB tail buffer so trailing usage chunks survive oversized lines
                    del self._buf[: len(self._buf) - 64 * 1024]
                break
            line_bytes = bytes(self._buf[:idx]).rstrip(b"\r")
            del self._buf[: idx + 1]
            self._dispatch_line(line_bytes)

    def finish(self, *, aborted: bool = False) -> tuple[str | None, TokenUsageBreakdown | None]:
        if aborted:
            self.aborted = True
        if self._buf:
            self._dispatch_line(bytes(self._buf).rstrip(b"\r"))
            self._buf.clear()
        if not self.has_usage:
            return self.model, None
        if self.aborted and self._saw_anthropic_start and not self._saw_anthropic_delta:
            return self.model, None
        return self.model, TokenUsageBreakdown(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cache_read_tokens=self.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens,
            reasoning_tokens=self.reasoning_tokens,
            requests=1,
            reasoning_included_in_output=self.reasoning_included_in_output,
        )

    def _dispatch_line(self, raw: bytes) -> None:
        oversized_is_data = self._oversized_data_line
        self._oversized_data_line = None
        if oversized_is_data is False:
            return
        if oversized_is_data is True:
            model_str, usage = extract_usage_from_tail(raw)
            self._apply_usage(model_str, usage, event_type=None)
            return
        self._process_line(raw)

    def _apply_usage(
        self,
        model_str: str | None,
        usage: TokenUsageBreakdown | None,
        *,
        event_type: Any,
    ) -> None:
        if model_str:
            self.model = model_str
        if event_type == "message_start":
            self._saw_anthropic_start = True
        elif event_type == "message_delta":
            self._saw_anthropic_delta = True
        if usage is None:
            return
        incoming_nonzero = bool(
            usage.input_tokens
            or usage.output_tokens
            or usage.cache_read_tokens
            or usage.cache_write_tokens
            or usage.reasoning_tokens
        )
        have_nonzero = bool(
            self.input_tokens
            or self.output_tokens
            or self.cache_read_tokens
            or self.cache_write_tokens
            or self.reasoning_tokens
        )
        if self.has_usage and have_nonzero and not incoming_nonzero:
            return
        self.has_usage = True
        if usage.reasoning_included_in_output is not None:
            self.reasoning_included_in_output = usage.reasoning_included_in_output
        # Anthropic sends input/cache tokens in message_start and final output_tokens in message_delta
        if event_type == "message_start":
            self.input_tokens = usage.input_tokens
            self.cache_read_tokens = usage.cache_read_tokens
            self.cache_write_tokens = usage.cache_write_tokens
            if usage.output_tokens:
                self.output_tokens = usage.output_tokens
            if usage.reasoning_tokens:
                self.reasoning_tokens = usage.reasoning_tokens
        elif event_type == "message_delta":
            if usage.output_tokens:
                self.output_tokens = usage.output_tokens
            if usage.input_tokens:
                self.input_tokens = usage.input_tokens
            if usage.cache_read_tokens:
                self.cache_read_tokens = usage.cache_read_tokens
            if usage.cache_write_tokens:
                self.cache_write_tokens = usage.cache_write_tokens
            if usage.reasoning_tokens:
                self.reasoning_tokens = usage.reasoning_tokens
        else:
            # OpenAI / DeepSeek final usage chunk contains complete counts
            self.input_tokens = usage.input_tokens
            self.output_tokens = usage.output_tokens
            self.cache_read_tokens = usage.cache_read_tokens
            self.cache_write_tokens = usage.cache_write_tokens
            self.reasoning_tokens = usage.reasoning_tokens

    def _process_line(self, raw: bytes) -> None:
        if not raw.startswith(b"data:"):
            return
        data_part = raw[5:].strip()
        if not data_part or data_part == b"[DONE]":
            return
        try:
            obj = json.loads(data_part.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        model_str, usage = extract_usage_from_payload(obj)
        self._apply_usage(model_str, usage, event_type=obj.get("type") if isinstance(obj, dict) else None)


_TAIL_USAGE_RE = re.compile(r'"usage"\s*:\s*\{')
_TAIL_MODEL_RE = re.compile(r'"model"\s*:\s*"([^"\\]{1,120})"')


def extract_usage_from_tail(tail_bytes: bytes) -> tuple[str | None, TokenUsageBreakdown | None]:
    """Best-effort extraction of ``(model, usage)`` from a 64 KB tail of an oversized JSON body."""
    if not tail_bytes:
        return None, None
    text = tail_bytes.decode("utf-8", errors="ignore")
    model_str: str | None = None
    for m_match in _TAIL_MODEL_RE.finditer(text):
        candidate = m_match.group(1).strip()
        if candidate:
            model_str = candidate
    decoder = json.JSONDecoder()
    matches = list(_TAIL_USAGE_RE.finditer(text))
    for u_match in reversed(matches):
        brace_idx = text.find("{", u_match.start())
        if brace_idx < 0:
            continue
        try:
            usage_obj, _ = decoder.raw_decode(text, brace_idx)
        except json.JSONDecodeError:
            continue
        if isinstance(usage_obj, dict):
            _, usage = extract_usage_from_payload({"usage": usage_obj})
            if usage is not None:
                return model_str, usage
    return model_str, None
