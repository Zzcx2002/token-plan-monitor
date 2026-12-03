"""Atomic file write helpers shared across storage, hooks, and config writers."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any


def atomic_write_bytes(
    path: Path,
    data: bytes,
    *,
    mode: int | None = None,
    fsync: bool = True,
    commit: Callable[[Path, Path], bool | None] = os.replace,
) -> bool:
    """Write ``data`` to a unique temp file next to ``path`` and atomically replace it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            if fsync:
                os.fsync(handle.fileno())
        if mode is not None and sys.platform != "win32":
            os.chmod(temp_path, mode)
        elif mode is not None:
            try:
                os.chmod(temp_path, mode)
            except OSError:
                pass
        if commit(temp_path, path) is False:
            temp_path.unlink(missing_ok=True)
            return False
        return True
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_text(
    path: Path,
    text: str,
    *,
    mode: int | None = None,
    fsync: bool = True,
    commit: Callable[[Path, Path], bool | None] = os.replace,
) -> bool:
    """Atomically write UTF-8 text with LF newlines."""
    return atomic_write_bytes(
        path,
        text.encode("utf-8"),
        mode=mode,
        fsync=fsync,
        commit=commit,
    )


def atomic_write_json(
    path: Path,
    value: Any,
    *,
    indent: int | None = 2,
    separators: tuple[str, str] | None = None,
    mode: int | None = None,
    fsync: bool = True,
    commit: Callable[[Path, Path], bool | None] = os.replace,
) -> bool:
    """Serialize ``value`` as UTF-8 JSON with trailing newline and write atomically."""
    kwargs: dict[str, Any] = {"ensure_ascii": False}
    if indent is not None:
        kwargs["indent"] = indent
    if separators is not None:
        kwargs["separators"] = separators
    payload = json.dumps(value, **kwargs) + "\n"
    return atomic_write_bytes(
        path,
        payload.encode("utf-8"),
        mode=mode,
        fsync=fsync,
        commit=commit,
    )
