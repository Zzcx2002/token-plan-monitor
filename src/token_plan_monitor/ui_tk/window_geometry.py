"""Remember user window sizes independently of account and theme settings."""
from __future__ import annotations

import logging
import tkinter as tk

from ..core.models import CacheError
from ..core.storage import Storage
from .win32_display import dpi_scale, window_work_area

logger = logging.getLogger(__name__)


class WindowGeometry:
    def __init__(self, window: tk.Toplevel, storage: Storage, name: str,
                 minimum: tuple[int, int], cap_height: bool = False):
        self.window, self.storage, self.name = window, storage, name
        self.cap_height = cap_height
        self.initialized = False
        self.suspend_save = False
        self.pending: str | None = None
        self.size = storage.load_window_size(name)
        self._last_normal_size: tuple[float, float] | None = None
        window.resizable(True, True)
        self.set_minimum(minimum)
        window.bind("<Configure>", self._changed, add=True)
        window.bind("<Unmap>", self._unmap, add=True)
        window.bind("<Destroy>", self._destroy, add=True)

    def set_minimum(self, minimum: tuple[int, int]) -> None:
        self.minimum = minimum
        scale = dpi_scale(self.window)
        self.window.minsize(*(round(n * scale) for n in minimum))

    def fit(self, default: tuple[int, int]) -> None:
        if self.initialized:
            return
        scale = dpi_scale(self.window)
        left, top, right, bottom = window_work_area(self.window)
        max_w = max(1, right - left - 20)
        max_h = max(1, bottom - top - 60)
        # Clamp before multiplying: a finite JSON number may overflow at high DPI.
        limits = (max_w, max_h)
        if self.size:
            requested = tuple(round(min(n, limit/scale)*scale)
                              for n, limit in zip(self.size, limits))
            if self.cap_height:
                requested = (requested[0], min(requested[1], default[1]))
        else:
            requested = default
        width = max(1, min(max(round(self.minimum[0]*scale), requested[0]), max_w))
        height = max(1, min(max(round(self.minimum[1]*scale), requested[1]), max_h))
        self.pixel_size=(width,height)
        self.window.geometry(f"{width}x{height}")
        self.initialized = True

    def _is_normal(self) -> bool:
        if self.window.state() in ("zoomed", "iconic"):
            return False
        chrome = getattr(self.window, "_chrome", None)
        return chrome is None or chrome.normal

    def _changed(self, event: tk.Event) -> None:
        if event.widget != self.window or not self.initialized:
            return
        if self.pending:
            try:
                self.window.after_cancel(self.pending)
            except tk.TclError:
                pass
            self.pending = None
        if self.suspend_save:
            return
        if self._is_normal() and min(event.width, event.height) > 1:
            scale = dpi_scale(self.window)
            self._last_normal_size = (event.width / scale, event.height / scale)
        self.pending = self.window.after(350, self.flush)

    def flush(self) -> None:
        if self.pending:
            try:
                self.window.after_cancel(self.pending)
            except tk.TclError:
                pass
            self.pending = None
        if self.suspend_save or not self.initialized or not self.window.winfo_exists():
            return
        size: tuple[float, float] | None
        if self._is_normal():
            width, height = self.window.winfo_width(), self.window.winfo_height()
            if min(width, height) <= 1:
                return
            scale = dpi_scale(self.window)
            size = width / scale, height / scale
            self._last_normal_size = size
        else:
            size = self._last_normal_size
        if size is None or size == self.size:
            return
        self.size = size
        try:
            self.storage.save_window_size(self.name, size)
        except CacheError as exc:
            logger.warning("Could not save %s size: %s", self.name, exc.message)

    def _unmap(self, event: tk.Event) -> None:
        if event.widget == self.window:
            self.flush()

    def _destroy(self, event: tk.Event) -> None:
        if event.widget == self.window and self.pending:
            try:
                self.window.after_cancel(self.pending)
            except tk.TclError:
                pass
            self.pending = None
