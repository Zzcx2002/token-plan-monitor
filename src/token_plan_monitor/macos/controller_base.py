"""Shared controller base re-export and helpers for macOS AppKit UI controllers."""
from __future__ import annotations

from ..core.controller_base import UiController as UiController

_UiController = UiController


def resolve_running_proxy_token(ui) -> str:
    """Return the active metered proxy token from state or running monitor."""
    token = getattr(getattr(ui, "metered_state", None), "proxy_token", "") or ""
    if token:
        return str(token)
    mon = getattr(ui, "metered_monitor", None)
    getter = getattr(mon, "get_proxy_token", None)
    if callable(getter):
        try:
            return str(getter() or "")
        except Exception:
            # Safe fallback when proxy monitor stub lacks token getter state.
            return ""
    return ""
