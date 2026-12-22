"""Remember user window sizes independently of account and theme settings."""
from __future__ import annotations

import logging
import threading
import tkinter as tk
from contextlib import suppress

from ..core.models import CacheError
from ..core.storage import Storage
from .resize_coordinator import get_resize_coordinator
from .win32_display import dpi_scale, window_work_area

logger = logging.getLogger(__name__)
_GEOM_SAVE_LOCK = threading.Lock()
_GEOM_SAVE_PENDING: dict[tuple[int, str], tuple[Storage, str, tuple[float, float]]] = {}
_GEOM_SAVE_WAKE = threading.Event()
_GEOM_SAVE_IDLE = threading.Event()
_GEOM_SAVE_IDLE.set()
_GEOM_SAVE_THREAD: threading.Thread | None = None


def _geometry_writer_loop() -> None:
    while True:
        _GEOM_SAVE_WAKE.wait()
        _GEOM_SAVE_WAKE.clear()
        while True:
            with _GEOM_SAVE_LOCK:
                if not _GEOM_SAVE_PENDING:
                    _GEOM_SAVE_IDLE.set()
                    break
                items = list(_GEOM_SAVE_PENDING.values())
                _GEOM_SAVE_PENDING.clear()
            for storage, name, size in items:
                try:
                    storage.save_window_size(name, size)
                except CacheError as exc:
                    logger.warning("Could not save %s size: %s", name, exc.message)
                except Exception:
                    logger.exception("Unexpected error saving %s size", name)


def _enqueue_async_window_size(storage: Storage, name: str, size: tuple[float, float]) -> None:
    global _GEOM_SAVE_THREAD
    with _GEOM_SAVE_LOCK:
        _GEOM_SAVE_PENDING[(id(storage), name)] = (storage, name, size)
        _GEOM_SAVE_IDLE.clear()
        if _GEOM_SAVE_THREAD is None or not _GEOM_SAVE_THREAD.is_alive():
            _GEOM_SAVE_THREAD = threading.Thread(
                target=_geometry_writer_loop, name="window-geometry-writer", daemon=True
            )
            _GEOM_SAVE_THREAD.start()
    _GEOM_SAVE_WAKE.set()


def drain_pending_writes(timeout: float = 0.5) -> None:
    """Wait for the async geometry writer to finish and flush any remaining entries synchronously."""
    _GEOM_SAVE_IDLE.wait(timeout=max(0.0, float(timeout)))
    with _GEOM_SAVE_LOCK:
        items = list(_GEOM_SAVE_PENDING.values())
        _GEOM_SAVE_PENDING.clear()
        if not items:
            _GEOM_SAVE_IDLE.set()
            return
    for storage, name, size in items:
        try:
            storage.save_window_size(name, size)
        except CacheError as exc:
            logger.warning("Could not flush %s size: %s", name, exc.message)
        except Exception:
            logger.exception("Unexpected error flushing %s size", name)
    with _GEOM_SAVE_LOCK:
        if not _GEOM_SAVE_PENDING:
            _GEOM_SAVE_IDLE.set()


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
        window.bind("<ButtonRelease-1>", self._release, add=True)
        window.bind("<Unmap>", self._unmap, add=True)
        window.bind("<Destroy>", self._destroy, add=True)
        coord = get_resize_coordinator(window)
        if coord is not None:
            coord.add_exit_hook(lambda: self.flush(async_write=True))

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
        if self.suspend_save:
            if self.pending:
                with suppress(tk.TclError):
                    self.window.after_cancel(self.pending)
                self.pending = None
            return
        if self._is_normal() and min(event.width, event.height) > 1:
            scale = dpi_scale(self.window)
            self._last_normal_size = (event.width / scale, event.height / scale)

    def _release(self, event: tk.Event) -> None:
        if event.widget == self.window:
            self.flush(async_write=True)

    def flush_from_win32(self) -> None:
        """Pure-Python async geometry save safe to invoke inside WM_EXITSIZEMOVE WNDPROC."""
        if self.suspend_save or not self.initialized or self._last_normal_size is None:
            return
        self.size = self._last_normal_size
        _enqueue_async_window_size(self.storage, self.name, self.size)

    def flush(self, *, async_write: bool = False) -> None:
        if self.pending:
            with suppress(tk.TclError):
                self.window.after_cancel(self.pending)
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
        if async_write:
            _enqueue_async_window_size(self.storage, self.name, size)
            return
        try:
            self.storage.save_window_size(self.name, size)
        except CacheError as exc:
            logger.warning("Could not save %s size: %s", self.name, exc.message)

    def _unmap(self, event: tk.Event) -> None:
        if event.widget == self.window:
            self.flush(async_write=True)

    def _destroy(self, event: tk.Event) -> None:
        if event.widget == self.window and self.pending:
            try:
                self.window.after_cancel(self.pending)
            except tk.TclError:
                pass
            self.pending = None
