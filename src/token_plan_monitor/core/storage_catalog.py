"""URL-scoped model catalog cache serialization helpers for Storage."""
from __future__ import annotations

import math
import time
from collections.abc import Mapping
from typing import Any

from .model_catalog import catalog_cache_url_key, is_official_catalog_url
from .models import MODEL_ID_PATTERN, SCHEMA_VERSION

_MAX_URLS_PER_PROVIDER = 16


def _optional_ts(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    ts = float(value)
    return ts if math.isfinite(ts) and ts >= 0 else None


def clean_cached_model_ids(raw_ids: Any) -> tuple[str, ...]:
    """Filter and deduplicate cached model IDs against ``MODEL_ID_PATTERN``."""
    if not isinstance(raw_ids, list):
        return ()
    clean: list[str] = []
    seen: set[str] = set()
    for model_id in raw_ids:
        if (
            isinstance(model_id, str)
            and model_id
            and MODEL_ID_PATTERN.fullmatch(model_id) is not None
            and model_id not in seen
        ):
            seen.add(model_id)
            clean.append(model_id)
    return tuple(clean)


def read_catalog_entry(
    value: Any,
    provider: str,
    *,
    scope: str,
    base_url: str = "",
    max_age_seconds: float | None = None,
) -> tuple[tuple[str, ...], float | None]:
    """Extract ``(model_ids, fetched_at)`` for ``(scope, provider, base_url)``."""
    if scope not in ("claude", "codex"):
        raise ValueError(f"Unknown model catalog scope: {scope}")
    if not isinstance(value, Mapping) or value.get("schema_version") != SCHEMA_VERSION:
        return (), None
    key = "codex_providers" if scope == "codex" else "providers"
    providers = value.get(key)
    entry = providers.get(provider) if isinstance(providers, Mapping) else None
    if not isinstance(entry, Mapping):
        return (), None

    url_key = catalog_cache_url_key(base_url, scope=scope) if (base_url or "").strip() else ""
    raw_ids: Any = None
    fetched_at: float | None = None
    by_url = entry.get("by_url")
    if url_key:
        bucket = by_url.get(url_key) if isinstance(by_url, Mapping) else None
        if isinstance(bucket, Mapping):
            raw_ids = bucket.get("ids")
            fetched_at = _optional_ts(bucket.get("fetched_at"))
        else:
            entry_url = entry.get("url") if isinstance(entry.get("url"), str) else ""
            if (entry_url and entry_url == url_key) or (
                not entry_url and is_official_catalog_url(provider, base_url, scope=scope)
            ):
                raw_ids = entry.get("ids")
                fetched_at = _optional_ts(entry.get("fetched_at"))
            else:
                return (), None
    else:
        if isinstance(entry.get("ids"), list):
            raw_ids = entry.get("ids")
            fetched_at = _optional_ts(entry.get("fetched_at"))
        elif isinstance(by_url, Mapping) and len(by_url) == 1:
            only_bucket = next(iter(by_url.values()))
            if isinstance(only_bucket, Mapping):
                raw_ids = only_bucket.get("ids")
                fetched_at = _optional_ts(only_bucket.get("fetched_at"))
        else:
            return (), None

    if max_age_seconds is not None:
        if fetched_at is None or (time.time() - fetched_at) > max_age_seconds:
            return (), None
    clean = clean_cached_model_ids(raw_ids)
    return (clean, fetched_at) if clean else ((), None)


def write_catalog_entry(
    stored: Any,
    provider: str,
    ids: tuple[str, ...],
    *,
    scope: str,
    base_url: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Return updated ``models.json`` payload with ``(scope, provider, base_url)`` saved."""
    if scope not in ("claude", "codex"):
        raise ValueError(f"Unknown model catalog scope: {scope}")
    ts = time.time() if now is None else float(now)
    key = "codex_providers" if scope == "codex" else "providers"
    stored_dict = stored if isinstance(stored, Mapping) else {}
    existing = stored_dict.get(key)
    providers = dict(existing) if isinstance(existing, Mapping) else {}
    prev = dict(providers[provider]) if isinstance(providers.get(provider), Mapping) else {}
    clean_ids = list(ids)

    url_key = catalog_cache_url_key(base_url, scope=scope) if (base_url or "").strip() else ""
    if url_key:
        raw_by_url = prev.get("by_url")
        by_url = dict(raw_by_url) if isinstance(raw_by_url, Mapping) else {}
        by_url.pop(url_key, None)
        by_url[url_key] = {"ids": clean_ids, "fetched_at": ts}
        while len(by_url) > _MAX_URLS_PER_PROVIDER:
            by_url.pop(next(iter(by_url)))
        prev["by_url"] = by_url
        if is_official_catalog_url(provider, base_url, scope=scope):
            prev["ids"] = clean_ids
            prev["fetched_at"] = ts
            prev["url"] = url_key
    else:
        prev["ids"] = clean_ids
        prev["fetched_at"] = ts

    providers[provider] = prev
    payload: dict[str, Any] = {
        k: v for k, v in stored_dict.items() if k in ("providers", "codex_providers")
    }
    payload["schema_version"] = SCHEMA_VERSION
    payload[key] = providers
    return payload


def delete_catalog_entry(
    stored: Any,
    provider: str,
    *,
    scope: str,
    base_url: str = "",
) -> dict[str, Any] | None:
    """Return updated ``models.json`` payload after clearing cache, or None if unchanged."""
    if scope not in ("claude", "codex"):
        raise ValueError(f"Unknown model catalog scope: {scope}")
    if not isinstance(stored, Mapping):
        return None
    key = "codex_providers" if scope == "codex" else "providers"
    existing = stored.get(key)
    if not isinstance(existing, Mapping) or provider not in existing:
        return None
    providers = dict(existing)
    url_key = catalog_cache_url_key(base_url, scope=scope) if (base_url or "").strip() else ""
    if not url_key:
        providers.pop(provider, None)
    else:
        entry = dict(providers[provider]) if isinstance(providers[provider], Mapping) else {}
        changed = False
        raw_by_url = entry.get("by_url")
        by_url = dict(raw_by_url) if isinstance(raw_by_url, Mapping) else {}
        if url_key in by_url:
            by_url.pop(url_key)
            changed = True
        if by_url:
            entry["by_url"] = by_url
        else:
            entry.pop("by_url", None)
        if entry.get("url") == url_key:
            entry.pop("ids", None)
            entry.pop("fetched_at", None)
            entry.pop("url", None)
            changed = True
        if not changed:
            return None
        if entry:
            providers[provider] = entry
        else:
            providers.pop(provider, None)

    payload: dict[str, Any] = {
        k: v for k, v in stored.items() if k in ("providers", "codex_providers")
    }
    payload["schema_version"] = SCHEMA_VERSION
    payload[key] = providers
    return payload
