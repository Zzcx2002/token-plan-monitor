"""Atomic file write helpers shared across storage, hooks, and config writers."""
from __future__ import annotations

import hashlib
import importlib
import inspect
import json
import logging
import os
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_ADVISORY_LOCK_GUARD = threading.Lock()
_ADVISORY_PATH_LOCKS: dict[Path, threading.Lock] = {}
_DARWIN_OS_ROOT_SYMLINKS = frozenset({"/var", "/tmp", "/etc"})


def guard_safe_config_path(
    path: Path,
    *,
    unsafe_fn: Callable[[Path], bool] | None = None,
) -> None:
    """Reject symlinks, Windows junctions, or uninspectable ancestors on ``path``."""
    if unsafe_fn is None:
        from .agent_log_common import is_unsafe_path

        unsafe_fn = is_unsafe_path

    abs_path = Path(os.path.abspath(path))
    for candidate in (abs_path, *abs_path.parents):
        if sys.platform == "darwin" and candidate.as_posix() in _DARWIN_OS_ROOT_SYMLINKS:
            continue
        if unsafe_fn(candidate):
            raise PermissionError(f"拒绝修改符号链接或不可信路径：{path}")


@contextmanager
def external_config_lock(
    path: Path,
    *,
    timeout: float = 10.0,
    lock_fn: Callable[..., Any] | None = None,
    unsafe_fn: Callable[[Path], bool] | None = None,
) -> Iterator[None]:
    """Validate ``path`` against symlinks/junctions and acquire a fail-closed lock."""
    guard_safe_config_path(path, unsafe_fn=unsafe_fn)
    from .paths import data_directory

    lock_impl = advisory_lock if lock_fn is None else lock_fn
    lock_kwargs: dict[str, Any] = {
        "lock_dir": data_directory() / "locks",
        "fail_closed": True,
    }
    if lock_fn is None:
        lock_kwargs["timeout"] = timeout
    else:
        params: Mapping[str, inspect.Parameter]
        try:
            params = inspect.signature(lock_impl).parameters
        except (TypeError, ValueError):
            params = {}
        if "timeout" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            lock_kwargs["timeout"] = timeout
    with lock_impl(path, **lock_kwargs):
        yield


@contextmanager
def advisory_lock(
    path: Path,
    *,
    lock_dir: Path | None = None,
    timeout: float = 10.0,
    fail_closed: bool = True,
) -> Iterator[None]:
    """Serialize read-modify-write on ``path`` across threads and processes."""
    if lock_dir is not None:
        target_abs = os.path.normcase(os.path.abspath(os.fspath(path)))
        if sys.platform == "darwin":
            target_abs = target_abs.replace("\\", "/")
            for prefix in _DARWIN_OS_ROOT_SYMLINKS:
                if target_abs == prefix or target_abs.startswith(prefix + "/"):
                    target_abs = "/private" + target_abs
                    break
        digest = hashlib.sha256(target_abs.encode("utf-8")).hexdigest()[:16]
        lock_file = lock_dir / f".{path.name.lstrip('.')}.{digest}.lock"
        lock_key = Path(os.path.normcase(os.path.abspath(os.fspath(lock_file))))
        prepare_dir = lock_dir
    else:
        resolved = path.resolve()
        lock_file = resolved.with_name(f".{resolved.name.lstrip('.')}.lock")
        lock_key = resolved
        prepare_dir = resolved.parent

    with _ADVISORY_LOCK_GUARD:
        tlock = _ADVISORY_PATH_LOCKS.setdefault(lock_key, threading.Lock())

    deadline = time.monotonic() + max(0.0, timeout)
    if not tlock.acquire(timeout=max(0.0, timeout)):
        if fail_closed:
            raise OSError(f"Timed out waiting for advisory lock for {path.name}")
        logger.warning("Timed out waiting for advisory thread lock for %s", path.name)
        yield
        return

    handle = None
    try:
        try:
            prepare_dir.mkdir(parents=True, exist_ok=True)
            handle = lock_file.open("a+b")
            delay = 0.005
            while True:
                try:
                    if sys.platform != "win32":
                        try:
                            _fcntl_mod: Any = importlib.import_module("fcntl")
                        except ModuleNotFoundError:
                            import msvcrt
                            handle.seek(0)
                            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        else:
                            _fcntl_mod.flock(handle.fileno(), _fcntl_mod.LOCK_EX | _fcntl_mod.LOCK_NB)
                    else:
                        try:
                            import msvcrt
                        except ModuleNotFoundError:
                            _fcntl_mod = importlib.import_module("fcntl")
                            _fcntl_mod.flock(handle.fileno(), _fcntl_mod.LOCK_EX | _fcntl_mod.LOCK_NB)
                        else:
                            handle.seek(0)
                            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise OSError(
                            f"Could not acquire advisory lock for {path.name}: {exc}"
                        ) from exc
                    time.sleep(min(delay, remaining))
                    delay = min(0.05, delay * 1.5)
        except OSError as exc:
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass
                handle = None
            if fail_closed:
                raise
            logger.warning("Could not acquire advisory lock for %s: %s", path.name, exc)
        try:
            yield
        finally:
            if handle is not None:
                try:
                    if sys.platform != "win32":
                        try:
                            _fcntl_mod = importlib.import_module("fcntl")
                        except ModuleNotFoundError:
                            import msvcrt
                            handle.seek(0)
                            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            _fcntl_mod.flock(handle.fileno(), _fcntl_mod.LOCK_UN)
                    else:
                        try:
                            import msvcrt
                        except ModuleNotFoundError:
                            _fcntl_mod = importlib.import_module("fcntl")
                            _fcntl_mod.flock(handle.fileno(), _fcntl_mod.LOCK_UN)
                        else:
                            handle.seek(0)
                            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                try:
                    handle.close()
                except OSError:
                    pass
    finally:
        tlock.release()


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


BACKUP_KEEP_COUNT = 5


def _backup_sort_key(path: Path) -> tuple[int, int] | None:
    ts_part, sep, seq_part = path.name.rsplit(".bak.", 1)[-1].partition(".")
    if ts_part.isdigit() and (not sep or seq_part.isdigit()):
        return (int(ts_part), int(seq_part) if sep else 0)
    return None


def _tighten_legacy_backups(path: Path) -> None:
    for stale in path.parent.glob(f"{path.name}.bak.*"):
        if _backup_sort_key(stale) is None:
            continue
        try:
            os.chmod(stale, 0o600)
        except OSError:
            pass


def _prune_old_backups(path: Path, keep_count: int = BACKUP_KEEP_COUNT) -> None:
    owned = sorted(
        ((k, c) for c in path.parent.glob(f"{path.name}.bak.*") if (k := _backup_sort_key(c)) is not None),
        key=lambda p: p[0],
        reverse=True,
    )
    for _, stale in owned[keep_count:]:
        try:
            stale.unlink()
        except OSError:
            pass


def backup_file(
    path: Path,
    now: float,
    *,
    content: bytes | None = None,
    keep_count: int = BACKUP_KEEP_COUNT,
) -> Path | None:
    """Copy ``path`` aside at owner-only permissions, then tighten and prune older copies."""
    if content is None:
        if not path.exists():
            return None
        payload = path.read_bytes()
    else:
        payload = content
    ts = int(now)
    target = path.with_name(f"{path.name}.bak.{ts}")
    if target.exists():
        seq = max(1, int((now % 1.0) * 1000))
        while (target := path.with_name(f"{path.name}.bak.{ts}.{seq}")).exists():
            seq += 1
    atomic_write_bytes(target, payload, mode=0o600, fsync=True)
    _tighten_legacy_backups(path)
    _prune_old_backups(path, keep_count=keep_count)
    return target


def backup_corrupt_json(path: Path) -> None:
    """Move a corrupt JSON file aside to ``<name>.bak`` on best effort."""
    if not path.is_file():
        return
    backup = path.with_name(f"{path.name}.bak")
    try:
        path.replace(backup)
    except OSError:
        logger.warning("Could not back up corrupt %s", path.name)
