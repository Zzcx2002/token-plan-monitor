"""Shared pytest fixtures for token-plan-monitor."""
from __future__ import annotations

import gc
import sys

import pytest


@pytest.fixture(scope="session")
def _tk_root_session():
    """Shared session-scoped Tk root on Windows to avoid multi-interpreter TclError."""
    if sys.platform != "win32":
        pytest.skip("Windows Tk GUI")
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    root.withdraw()
    try:
        yield root
    finally:
        gc.collect()
        try:
            root.destroy()
        except tk.TclError:
            pass
        gc.collect()


@pytest.fixture(scope="function")
def tk_root(_tk_root_session):
    """Function-scoped wrapper that flushes idle tasks and collects Tk wrappers on the main thread."""
    import tkinter as tk

    yield _tk_root_session
    try:
        _tk_root_session.update_idletasks()
    except tk.TclError:
        pass
    gc.collect()
