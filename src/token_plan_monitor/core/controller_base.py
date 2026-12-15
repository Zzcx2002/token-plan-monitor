"""Shared controller base for composed Windows Tk and macOS AppKit UI controllers."""
from __future__ import annotations

import inspect
from typing import Any


class UiController:
    """Base class for composed UI controllers holding an explicit host reference."""

    def __init__(self, ui: Any) -> None:
        self._ui = ui

    @property
    def ui(self) -> Any:
        """Return the owning ``MonitorUI`` host."""
        return self._ui


_UiController = UiController


def call_scoped_catalog(fn: Any, *args: Any, scope: str) -> Any:
    """Invoke a model-catalog storage method with ``scope=`` when accepted."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn(*args)
    if "scope" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(*args, scope=scope)
    return fn(*args)
