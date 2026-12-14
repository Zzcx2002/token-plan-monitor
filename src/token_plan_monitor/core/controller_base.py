"""Shared controller base for composed Windows Tk and macOS AppKit UI controllers."""
from __future__ import annotations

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
