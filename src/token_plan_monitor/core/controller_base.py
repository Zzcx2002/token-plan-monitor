"""Shared controller base for composed Windows Tk and macOS AppKit UI controllers."""
from __future__ import annotations

from typing import Any


class UiController:
    """Delegate attribute reads/writes to the owning ``MonitorUI`` host."""

    def __init__(self, ui: Any) -> None:
        object.__setattr__(self, "_ui", ui)

    def __getattribute__(self, name: str) -> Any:
        if name in ("_ui", "__class__", "__dict__"):
            return object.__getattribute__(self, name)
        ui = object.__getattribute__(self, "_ui")
        ui_dict = object.__getattribute__(ui, "__dict__")
        if name in ui_dict:
            return ui_dict[name]
        return object.__getattribute__(self, name)

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_ui"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(object.__getattribute__(self, "_ui"), name, value)

    def __delattr__(self, name: str) -> None:
        delattr(object.__getattribute__(self, "_ui"), name)


_UiController = UiController
