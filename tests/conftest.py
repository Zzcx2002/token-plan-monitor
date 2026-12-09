"""Shared pytest fixtures for token-plan-monitor."""
from __future__ import annotations

import gc
import sys

import pytest


@pytest.fixture(scope="session")
def tk_root():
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
