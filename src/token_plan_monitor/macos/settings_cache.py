"""Per-Settings-session credential cache to eliminate repeated main-thread Keychain stalls."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

_MISSING = object()


def init_settings_cred_cache(ui: Any) -> dict[tuple[Any, ...], Any]:
    cache: dict[tuple[Any, ...], Any] = {}
    ui._settings_cred_cache = cache
    return cache


def clear_settings_cred_cache(ui: Any) -> None:
    cache = getattr(ui, "_settings_cred_cache", None)
    if isinstance(cache, dict):
        cache.clear()
    ui._settings_cred_cache = None


def cached_cred_get(ui: Any, key: tuple[Any, ...], loader: Callable[[], Any]) -> Any:
    cache = getattr(ui, "_settings_cred_cache", None)
    if isinstance(cache, dict):
        val = cache.get(key, _MISSING)
        if val is not _MISSING:
            return val
    val = loader()
    if isinstance(cache, dict):
        cache[key] = val
    return val


def cached_cred_set(ui: Any, key: tuple[Any, ...], value: Any) -> None:
    cache = getattr(ui, "_settings_cred_cache", None)
    if isinstance(cache, dict):
        cache[key] = value


def cached_cred_invalidate(ui: Any, *, prefix: tuple[Any, ...] | None = None, key: tuple[Any, ...] | None = None) -> None:
    cache = getattr(ui, "_settings_cred_cache", None)
    if not isinstance(cache, dict):
        return
    if key is not None:
        cache.pop(key, None)
    if prefix is not None:
        n = len(prefix)
        for k in [k for k in cache if isinstance(k, tuple) and len(k) >= n and k[:n] == prefix]:
            cache.pop(k, None)
