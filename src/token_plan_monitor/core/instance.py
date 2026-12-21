from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import hashlib
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO, cast

from .paths import data_directory

logger = logging.getLogger(__name__)

ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0


def default_instance_id(data_dir: Path | None = None) -> str:
    """Return a stable short hash scoped to the normalized data directory."""
    resolved = (data_dir or data_directory()).resolve()
    normalized = str(resolved).lower() if sys.platform == "win32" else str(resolved)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


class SingleInstance:
    """Hold a Windows mutex or a macOS advisory file lock for this process."""

    def __init__(self, name: str | None = None, *, lock_dir: Path | None = None):
        if name is None:
            self._scope_hash = default_instance_id(lock_dir)
            self.name = rf"Local\TokenPlanMonitor.SingleInstance.{self._scope_hash}"
        else:
            self._scope_hash = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
            self.name = name
        self.raise_event_name = rf"Local\TokenPlanMonitor.Raise.{self._scope_hash}"
        self.raise_notification_name = f"com.tokenplanmonitor.raise.{self._scope_hash}"
        self._kernel32 = None
        self._handle = None
        self._raise_handle = None
        self._owned = False
        self._lock_dir = lock_dir
        self._file: TextIO | None = None

    def _win_kernel32(self):
        win_dll = getattr(ctypes, "WinDLL", None)
        if sys.platform != "win32" or win_dll is None:
            raise RuntimeError("WinDLL is only available on Windows")
        kernel32 = win_dll("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.OpenEventW.restype = wintypes.HANDLE
        kernel32.SetEvent.argtypes = [wintypes.HANDLE]
        kernel32.SetEvent.restype = wintypes.BOOL
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        return kernel32

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return self._acquire_file_lock()
        if self._handle is not None:
            return self._owned
        kernel32 = self._win_kernel32()
        handle = kernel32.CreateMutexW(None, False, self.name)
        if not handle:
            raise OSError(ctypes.get_last_error(), "Unable to create instance mutex")
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            self._owned = False
            return False
        raise_handle = kernel32.CreateEventW(None, False, False, self.raise_event_name)
        self._kernel32 = kernel32
        self._handle = handle
        self._raise_handle = raise_handle or None
        self._owned = True
        return True

    def signal_existing(self, *, darwin_signal: Callable[[str], bool] | None = None) -> bool:
        """Signal an already-running primary instance to raise its main window."""
        if sys.platform == "win32":
            kernel32 = self._win_kernel32()
            handle = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, self.raise_event_name)
            if not handle:
                return False
            try:
                return bool(kernel32.SetEvent(handle))
            finally:
                kernel32.CloseHandle(handle)
        if sys.platform == "darwin" and darwin_signal is not None:
            try:
                return bool(darwin_signal(self.raise_notification_name))
            except Exception:
                logger.debug("Failed to signal existing macOS instance", exc_info=True)
                return False
        return False

    def poll_raise_signal(self) -> bool:
        """Check and consume a pending raise signal on Windows."""
        if sys.platform != "win32" or self._raise_handle is None or self._kernel32 is None:
            return False
        return self._kernel32.WaitForSingleObject(self._raise_handle, 0) == WAIT_OBJECT_0

    def release(self) -> None:
        if self._file is not None:
            # Do not unlink: doing so can allow two processes to lock different inodes.
            self._file.close()
            self._file = None
        if self._raise_handle is not None and self._kernel32 is not None:
            self._kernel32.CloseHandle(self._raise_handle)
        if self._handle is not None and self._kernel32 is not None:
            self._kernel32.CloseHandle(self._handle)
        self._raise_handle = None
        self._handle = None
        self._kernel32 = None
        self._owned = False

    def _acquire_file_lock(self) -> bool:
        import fcntl

        if self._file is not None:
            return self._owned
        directory = self._lock_dir or data_directory()
        directory.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(self.name.encode()).hexdigest()[:16]
        handle = (directory / f"instance-{digest}.lock").open("a+")
        # typeshed omits ``fcntl`` symbols on Windows; this branch never runs there.
        fcntl_any = cast(Any, fcntl)
        try:
            fcntl_any.flock(handle, fcntl_any.LOCK_EX | fcntl_any.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return False
        except OSError:
            handle.close()
            raise
        self._file = handle
        self._owned = True
        return True
