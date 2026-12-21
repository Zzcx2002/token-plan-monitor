"""JSONL line parsers for Claude Code, Codex, and Antigravity local session logs."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.models import datetime_from_iso
from .log_scan_state import content_fingerprint
from .log_sources import (
    ANTIGRAVITY_LOG_ACCOUNT_ID as ANTIGRAVITY_LOG_ACCOUNT_ID,
)
from .log_sources import (
    CLAUDE_LOG_ACCOUNT_ID as CLAUDE_LOG_ACCOUNT_ID,
)
from .log_sources import (
    CODEX_LOG_ACCOUNT_ID as CODEX_LOG_ACCOUNT_ID,
)
from .log_sources import (
    HERMES_LOG_ACCOUNT_ID as HERMES_LOG_ACCOUNT_ID,
)
from .log_sources import (
    LOCAL_LOG_ACCOUNT_IDS as LOCAL_LOG_ACCOUNT_IDS,
)
from .log_sources import (
    MIMOCODE_LOG_ACCOUNT_ID as MIMOCODE_LOG_ACCOUNT_ID,
)
from .log_sources import (
    OPENCLAW_LOG_ACCOUNT_ID as OPENCLAW_LOG_ACCOUNT_ID,
)
from .log_sources import (
    OPENCODE_LOG_ACCOUNT_ID as OPENCODE_LOG_ACCOUNT_ID,
)
from .models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    MeteredLedgerEvent,
    TokenUsageBreakdown,
)
from .pricing import ModelPriceRule, estimate_cost


def parse_claude_line(
    line: str,
    *,
    path: Path,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
    fallback_ts: datetime | None = None,
    host: str | None = None,
) -> MeteredLedgerEvent | None:
    """Parse one Claude Code JSONL line into a ``MeteredLedgerEvent``."""
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    message = obj.get("message")
    if not isinstance(message, dict):
        return None
    usage_obj = message.get("usage")
    if not isinstance(usage_obj, dict):
        return None

    in_tok = non_neg(usage_obj.get("input_tokens", 0))
    out_tok = non_neg(usage_obj.get("output_tokens", 0))
    cache_read = non_neg(usage_obj.get("cache_read_input_tokens", 0))
    cache_write = non_neg(usage_obj.get("cache_creation_input_tokens", 0))
    if cache_write == 0 and isinstance(usage_obj.get("cache_creation"), dict):
        cache_write = sum(non_neg(v) for v in usage_obj["cache_creation"].values())
    if in_tok + out_tok + cache_read + cache_write == 0:
        return None

    model = str(message.get("model") or "claude").strip() or "claude"
    ts = parse_log_timestamp(obj.get("timestamp"), fallback_ts=fallback_ts)
    explicit_id = obj.get("requestId") or obj.get("uuid")
    raw_id = explicit_id or f"{path.name}:{content_fingerprint(line)}"
    event_id = "cl-" + hashlib.sha256(str(raw_id).encode("utf-8")).hexdigest()[:16]
    # Association keys on the RAW upstream request id: the proxy stores the
    # response header value verbatim, so hashing here would break the match.
    # The deterministic offset fallback is not a real request id.
    request_id = str(explicit_id).strip() or None if explicit_id else None
    usage = TokenUsageBreakdown(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        requests=1,
        reasoning_included_in_output=False,
    )
    est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        ts,
        overrides=overrides,
        fallback_currency="USD",
    )
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        model=model,
        usage=usage,
        estimated_cost=est.cost,
        cache_saved_cost=est.cache_saved,
        currency=est.currency,
        pricing_rule_id=est.rule_id,
        status_code=200,
        latency_ms=0,
        source="local_log",
        request_id=request_id,
        host=host,
    )


def _extract_codex_model(obj: dict[str, Any], payload: dict[str, Any], info_obj: Any) -> str:
    candidates: list[Any] = [
        payload.get("model"),
        obj.get("model"),
    ]
    if isinstance(info_obj, dict):
        candidates.insert(1, info_obj.get("model"))
    collab = payload.get("collaboration_mode")
    if isinstance(collab, dict):
        settings = collab.get("settings")
        if isinstance(settings, dict):
            candidates.append(settings.get("model"))
    for raw in candidates:
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def parse_codex_line_with_state(
    line: str,
    *,
    path: Path,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
    fallback_model: str = "",
    last_total_tokens: int = -1,
    fallback_ts: datetime | None = None,
    host: str | None = None,
) -> tuple[MeteredLedgerEvent | None, str, int]:
    """Parse one Codex JSONL line while maintaining model & cumulative token state."""
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None, fallback_model, last_total_tokens
    if not isinstance(obj, dict):
        return None, fallback_model, last_total_tokens

    raw_payload = obj.get("payload")
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else obj
    info_obj = payload.get("info")
    extracted_model = _extract_codex_model(obj, payload, info_obj)
    updated_model = extracted_model or fallback_model

    usage_obj: dict[str, Any] | None = None
    if isinstance(info_obj, dict) and isinstance(info_obj.get("last_token_usage"), dict):
        usage_obj = info_obj["last_token_usage"]
    elif isinstance(payload.get("usage"), dict):
        usage_obj = payload["usage"]
    elif obj.get("type") == "token_count" and isinstance(obj.get("usage"), dict):
        usage_obj = obj["usage"]

    if not isinstance(usage_obj, dict):
        return None, updated_model, last_total_tokens

    cur_total = -1
    if isinstance(info_obj, dict) and isinstance(info_obj.get("total_token_usage"), dict):
        tot_u = info_obj["total_token_usage"]
        tot_val = non_neg(tot_u.get("total_tokens", 0))
        if tot_val == 0:
            tot_val = (
                non_neg(tot_u.get("input_tokens", 0))
                + non_neg(tot_u.get("output_tokens", 0))
                + non_neg(tot_u.get("reasoning_output_tokens", 0))
            )
        if tot_val > 0:
            if tot_val == last_total_tokens:
                return None, updated_model, last_total_tokens
            cur_total = tot_val

    in_tok = _first_non_neg(usage_obj, "input_tokens", "prompt_tokens")
    cached = _first_non_neg(usage_obj, "cached_input_tokens", "cache_read_input_tokens")
    for details_key in ("input_tokens_details", "prompt_tokens_details"):
        details = usage_obj.get(details_key)
        if isinstance(details, dict):
            cached = max(cached, non_neg(details.get("cached_tokens", 0)))
    if cached > 0 and cached <= in_tok:
        in_tok -= cached
    out_tok = _first_non_neg(usage_obj, "output_tokens", "completion_tokens")
    reasoning = _first_non_neg(usage_obj, "reasoning_output_tokens", "reasoning_tokens")
    for details_key in ("output_tokens_details", "completion_tokens_details"):
        details = usage_obj.get(details_key)
        if isinstance(details, dict):
            reasoning = max(reasoning, non_neg(details.get("reasoning_tokens", 0)))
    if in_tok + out_tok + cached + reasoning == 0:
        return None, updated_model, (cur_total if cur_total >= 0 else last_total_tokens)

    model = updated_model or "unknown"
    ts = parse_log_timestamp(obj.get("timestamp") or payload.get("timestamp"), fallback_ts=fallback_ts)
    next_total = cur_total if cur_total >= 0 else last_total_tokens
    # Codex rollouts carry an explicit response id; synthesized offsets/totals do not.
    explicit_id = obj.get("id") or payload.get("id")
    raw_id = explicit_id or (
        f"{path.name}:tot:{cur_total}" if cur_total >= 0 else f"{path.name}:{content_fingerprint(line)}"
    )
    event_id = "cx-" + hashlib.sha256(str(raw_id).encode("utf-8")).hexdigest()[:16]
    request_id = str(explicit_id) if explicit_id else None
    usage = TokenUsageBreakdown(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cached,
        reasoning_tokens=reasoning,
        requests=1,
        reasoning_included_in_output=True,
    )
    est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        ts,
        overrides=overrides,
        fallback_currency="USD",
    )
    ev = MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id=CODEX_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        model=model,
        usage=usage,
        estimated_cost=est.cost,
        cache_saved_cost=est.cache_saved,
        currency=est.currency,
        pricing_rule_id=est.rule_id,
        status_code=200,
        latency_ms=0,
        source="local_log",
        request_id=request_id,
        host=host,
    )
    return ev, updated_model, next_total


def parse_codex_line(
    line: str,
    *,
    path: Path,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
    host: str | None = None,
) -> MeteredLedgerEvent | None:
    """Parse one stateless Codex JSONL line."""
    ev, _, _ = parse_codex_line_with_state(
        line, path=path, offset_hint=offset_hint, overrides=overrides, host=host
    )
    return ev


def parse_antigravity_line(
    line: str,
    *,
    path: Path,
    conv_id: str,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
    fallback_ts: datetime | None = None,
    host: str | None = None,
) -> MeteredLedgerEvent | None:
    """Parse one Antigravity ``PLANNER_RESPONSE`` JSONL line."""
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    if obj.get("type") != "PLANNER_RESPONSE":
        return None
    if str(obj.get("status") or "").strip().upper() != "DONE":
        return None

    in_tok = non_neg(obj.get("input_tokens", 0))
    out_tok = non_neg(obj.get("output_tokens", 0))
    cache_read = non_neg(obj.get("cache_read_tokens", 0))
    cache_write = _first_non_neg(obj, "cache_write_tokens", "cache_creation_input_tokens")
    reasoning = _first_non_neg(obj, "reasoning_tokens", "thinking_tokens")
    if in_tok + out_tok + cache_read + cache_write + reasoning == 0:
        return None

    model = ""
    for mk in ("model", "model_name"):
        raw_m = obj.get(mk)
        if isinstance(raw_m, str) and raw_m.strip():
            model = raw_m.strip()
            break
    model = model or "antigravity"
    ts = parse_log_timestamp(obj.get("created_at"), fallback_ts=fallback_ts)
    step_idx = obj.get("step_index")
    if isinstance(step_idx, int) and not isinstance(step_idx, bool):
        raw_id = f"antigravity:{conv_id}:{step_idx}"
    else:
        raw_id = f"antigravity:{path}:{content_fingerprint(line)}"
    event_id = "agy_" + hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:24]
    usage = TokenUsageBreakdown(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        reasoning_tokens=reasoning,
        requests=1,
        reasoning_included_in_output=False,
    )
    est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        ts,
        overrides=overrides,
        fallback_currency="USD",
    )
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id=ANTIGRAVITY_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        model=model,
        usage=usage,
        estimated_cost=est.cost,
        cache_saved_cost=est.cache_saved,
        currency=est.currency,
        pricing_rule_id=est.rule_id,
        status_code=200,
        latency_ms=0,
        source="local_log",
        host=host,
    )


def parse_openclaw_line(
    line: str,
    *,
    path: Path,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
    fallback_ts: datetime | None = None,
    host: str | None = None,
) -> MeteredLedgerEvent | None:
    """Parse one OpenClaw session JSONL line (never ``*.trajectory.jsonl``)."""
    if path.name.lower().endswith(".trajectory.jsonl"):
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or obj.get("type") != "message":
        return None
    message = obj.get("message")
    if not isinstance(message, dict) or str(message.get("role") or "").strip().lower() != "assistant":
        return None
    usage_obj = message.get("usage")
    if not isinstance(usage_obj, dict):
        return None

    in_tok = non_neg(usage_obj.get("input", 0))
    out_tok = non_neg(usage_obj.get("output", 0))
    cache_read = non_neg(usage_obj.get("cacheRead", 0))
    cache_write = non_neg(usage_obj.get("cacheWrite", 0))
    if in_tok + out_tok + cache_read + cache_write == 0:
        return None

    raw_model = message.get("model") or obj.get("model")
    raw_provider = message.get("provider") or obj.get("provider")
    model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else ""
    if not model and isinstance(raw_provider, str) and raw_provider.strip():
        model = raw_provider.strip()
    model = model or "openclaw"

    ts = parse_log_timestamp(obj.get("timestamp") or message.get("timestamp"), fallback_ts=fallback_ts)
    resp_id = message.get("responseId")
    clean_resp_id = str(resp_id).strip() if isinstance(resp_id, str) and resp_id.strip() else None
    raw_id = clean_resp_id or obj.get("id") or f"{path.name}:{content_fingerprint(line)}"
    event_id = "ocl-" + hashlib.sha256(str(raw_id).encode("utf-8")).hexdigest()[:16]
    usage = TokenUsageBreakdown(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        requests=1,
        reasoning_included_in_output=False,
    )
    est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        ts,
        overrides=overrides,
        fallback_currency="USD",
    )
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id=OPENCLAW_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        model=model,
        usage=usage,
        estimated_cost=est.cost,
        cache_saved_cost=est.cache_saved,
        currency=est.currency,
        pricing_rule_id=est.rule_id,
        status_code=200,
        latency_ms=0,
        source="local_log",
        request_id=clean_resp_id,
        host=host,
    )


def parse_log_timestamp(raw: Any, *, fallback_ts: datetime | None = None) -> datetime:
    """Parse an ISO or epoch timestamp from an agent log line."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if val > 1e12:
            val /= 1000.0
        if val > 0:
            try:
                return datetime.fromtimestamp(val, tz=UTC)
            except (OverflowError, OSError, ValueError):
                pass
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime_from_iso(raw)
            if parsed is not None:
                return parsed
        except ValueError:
            pass
    return fallback_ts if fallback_ts is not None else datetime.now(UTC)


def _first_non_neg(mapping: dict[str, Any], *keys: str) -> int:
    for key in keys:
        val = mapping.get(key)
        if val is not None:
            return non_neg(val)
    return 0


def non_neg(value: Any) -> int:
    """Coerce a JSON integer field to a non-negative int."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value
