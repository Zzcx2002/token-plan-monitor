"""Atomic file write helpers shared across storage, hooks, and config writers."""
from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_ADVISORY_LOCK_GUARD = threading.Lock()
_ADVISORY_PATH_LOCKS: dict[Path, threading.Lock] = {}


@contextmanager
def advisory_lock(path: Path) -> Iterator[None]:
    """Serialize read-modify-write on ``path`` across threads and processes."""
    resolved = path.resolve()
    with _ADVISORY_LOCK_GUARD:
        tlock = _ADVISORY_PATH_LOCKS.setdefault(resolved, threading.Lock())
    with tlock:
        lock_file = resolved.with_name(f".{resolved.name.lstrip('.')}.lock")
        handle = None
        try:
            resolved.parent.mkdir(parents=True, exist_ok=True)
            handle = lock_file.open("a+b")
            if sys.platform != "win32":
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            else:
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        except OSError as exc:
            logger.warning("Could not acquire advisory lock for %s: %s", resolved.name, exc)
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass
                handle = None
        try:
            yield
        finally:
            if handle is not None:
                try:
                    if sys.platform != "win32":
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                    else:
                        import msvcrt
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                try:
                    handle.close()
                except OSError:
                    pass


def atomic_replace(src: Path, dst: Path, *, retries: int = 6) -> None:
    """Replace ``dst`` with ``src``, retrying transient Windows sharing locks."""
    if sys.platform != "win32":
        os.replace(src, dst)
        return
    attempts = max(1, retries)
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            if not (isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32, 33, 1224)):
                raise
            if attempt >= attempts - 1:
                raise
            time.sleep(0.02 * (attempt + 1))


def atomic_write_bytes(
    path: Path,
    data: bytes,
    *,
    mode: int | None = None,
    fsync: bool = True,
    commit: Callable[[Path, Path], bool | None] = atomic_replace,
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
    commit: Callable[[Path, Path], bool | None] = atomic_replace,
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
    commit: Callable[[Path, Path], bool | None] = atomic_replace,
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
