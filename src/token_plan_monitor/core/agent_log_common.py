"""Shared local AI agent log-directory resolution and symlink-safety helpers."""
from __future__ import annotations

import os
import stat
import sys
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from datetime import datetime, timedelta
from pathlib import Path

_REPARSE_UNSAFE_TAGS = (
    getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
    getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
)


def _is_unsafe_stat(st: os.stat_result) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    reparse_tag = getattr(st, "st_reparse_tag", 0)
    return bool(reparse_tag and reparse_tag in _REPARSE_UNSAFE_TAGS)


def codex_date_prefixes(now_utc: datetime) -> tuple[str, ...]:
    """Return ``YYYY/MM/DD`` prefixes for yesterday, today, and tomorrow (UTC + local)."""
    now_local = now_utc.astimezone()
    dates = {
        (now_utc + timedelta(days=1)).date(),
        now_utc.date(),
        (now_utc - timedelta(days=1)).date(),
        (now_local + timedelta(days=1)).date(),
        now_local.date(),
        (now_local - timedelta(days=1)).date(),
    }
    return tuple(sorted(d.strftime("%Y/%m/%d") for d in dates))


def is_unsafe_path(path: Path) -> bool:
    """Return True if ``path`` is a symlink, Windows junction, or cannot be inspected safely."""
    try:
        if path.is_symlink():
            return True
        isjunction = getattr(os.path, "isjunction", None)
        if callable(isjunction) and isjunction(path):
            return True
        return False
    except OSError:
        return True


def default_agent_log_roots() -> tuple[Path, Path, Path]:
    """Return ``(claude_root, codex_root, antigravity_root)`` honoring env overrides."""
    home = Path.home()
    claude_env = (os.environ.get("CLAUDE_CONFIG_DIR") or "").strip()
    codex_env = (os.environ.get("CODEX_HOME") or "").strip()
    agy_env = (os.environ.get("ANTIGRAVITY_BRAIN_DIR") or "").strip()
    claude_root = (Path(claude_env).expanduser() if claude_env else home / ".claude") / "projects"
    codex_root = (Path(codex_env).expanduser() if codex_env else home / ".codex") / "sessions"
    antigravity_root = (
        Path(agy_env).expanduser()
        if agy_env
        else home / ".gemini" / "antigravity" / "brain"
    )
    return claude_root, codex_root, antigravity_root


def default_sqlite_agent_db_paths() -> tuple[Path, Path]:
    """Return ``(mimocode_db, opencode_db)`` honoring XDG and env overrides."""
    xdg_env = (os.environ.get("XDG_DATA_HOME") or "").strip()
    xdg_data = Path(xdg_env).expanduser() if xdg_env else Path.home() / ".local" / "share"
    mimo_env = (os.environ.get("MIMOCODE_DATA_DIR") or "").strip()
    oc_env = (os.environ.get("OPENCODE_DATA_DIR") or "").strip()
    mimo_dir = Path(mimo_env).expanduser() if mimo_env else xdg_data / "mimocode"
    oc_dir = Path(oc_env).expanduser() if oc_env else xdg_data / "opencode"
    return mimo_dir / "mimocode.db", oc_dir / "opencode.db"


def same_inode(st: os.stat_result, c_dev: int, c_ino: int) -> bool:
    """Return True if ``st`` refers to the same inode as ``(c_dev, c_ino)`` (allowing 0 placeholders)."""
    return (
        (st.st_dev, st.st_ino) == (c_dev, c_ino)
        or (st.st_dev == 0 and st.st_ino == 0)
        or (c_dev == 0 and c_ino == 0)
    )


def dedup_paths(
    paths: Iterable[Path],
    *,
    is_unsafe: Callable[[Path], bool] | None = None,
) -> tuple[Path, ...]:
    """Deduplicate paths using normalized case/slash keys, optionally filtering unsafe paths."""
    out: list[Path] = []
    seen: set[str] = set()
    for p in paths:
        if is_unsafe is not None and is_unsafe(p):
            continue
        key = os.path.normcase(str(p)).replace("\\", "/").rstrip("/")
        if key and key not in seen:
            seen.add(key)
            out.append(p)
    return tuple(out)


def _dedup_safe_paths(candidates: list[Path]) -> tuple[Path, ...]:
    return dedup_paths(
        candidates,
        is_unsafe=lambda p: is_unsafe_path(p) or is_unsafe_path(p.parent),
    )


def default_hermes_db_paths() -> tuple[Path, ...]:
    """Return candidate Hermes ``state.db`` paths honoring ``HERMES_HOME`` and symlink safety."""
    home = Path.home()
    candidates: list[Path] = []
    hermes_env = (os.environ.get("HERMES_HOME") or "").strip()
    if hermes_env:
        candidates.append(Path(hermes_env).expanduser() / "state.db")
    if sys.platform == "win32":
        local_app = (os.environ.get("LOCALAPPDATA") or "").strip()
        base = Path(local_app).expanduser() if local_app else home / "AppData" / "Local"
        candidates.append(base / "hermes" / "state.db")
    candidates.append(home / ".hermes" / "state.db")
    return _dedup_safe_paths(candidates)


def default_trae_db_paths() -> tuple[Path, ...]:
    """Return candidate Trae CLI ``state_5.sqlite`` paths honoring ``TRAE_HOME`` and symlink safety."""
    trae_env = (os.environ.get("TRAE_HOME") or "").strip()
    if trae_env:
        candidates = [Path(trae_env).expanduser() / "cli" / "state_5.sqlite"]
    else:
        home = Path.home()
        candidates = [
            home / ".trae" / "cli" / "state_5.sqlite",
            home / ".trae-cn" / "cli" / "state_5.sqlite",
        ]
    return _dedup_safe_paths(candidates)


def default_qoder_log_roots() -> tuple[Path, ...]:
    """Return candidate Qoder ``logs/sessions`` directories honoring ``QODER_HOME`` and symlink safety."""
    qoder_env = (os.environ.get("QODER_HOME") or "").strip()
    if qoder_env:
        candidates = [Path(qoder_env).expanduser() / "logs" / "sessions"]
    else:
        home = Path.home()
        candidates = [
            home / ".qoder" / "logs" / "sessions",
            home / ".qoder-cn" / "logs" / "sessions",
        ]
    return _dedup_safe_paths(candidates)


def default_openclaw_roots() -> tuple[Path, ...]:
    """Return candidate OpenClaw ``agents`` directories honoring ``OPENCLAW_HOME`` and symlink safety."""
    oc_env = (os.environ.get("OPENCLAW_HOME") or "").strip()
    if oc_env:
        candidates = [Path(oc_env).expanduser() / "agents"]
    else:
        candidates = [Path.home() / ".openclaw" / "agents"]
    return _dedup_safe_paths(candidates)


def normalize_openclaw_agents_dir(home_path: Path) -> Path | None:
    """Resolve and validate ``<OPENCLAW_HOME>/agents`` without following symlinks/junctions."""
    if is_unsafe_path(home_path):
        return None
    agents_dir = home_path / "agents"
    if not is_unsafe_path(agents_dir):
        try:
            if agents_dir.is_dir():
                return agents_dir
        except OSError:
            pass
    if home_path.name.lower() == "agents":
        try:
            if home_path.is_dir():
                return home_path
        except OSError:
            pass
    return None


def discover_openclaw_roots_from_homes(homes: Iterable[Path]) -> tuple[Path, ...]:
    """Normalize, validate, and deduplicate OpenClaw ``agents`` roots from discovered home dirs."""
    resolved: list[Path] = []
    for home in homes:
        agents_dir = normalize_openclaw_agents_dir(home)
        if agents_dir is not None:
            resolved.append(agents_dir)
    return dedup_paths(resolved, is_unsafe=is_unsafe_path)


def _date_prefix_allowed(
    name: str,
    depth: int,
    rel_parts: tuple[str, ...],
    allowed_date_prefixes: tuple[str, ...],
) -> bool:
    if depth == 0:
        return any(p.startswith(f"{name}/") or p == name for p in allowed_date_prefixes)
    if depth == 1:
        rel_ym = f"{rel_parts[0]}/{name}"
        return any(p.startswith(f"{rel_ym}/") or p == rel_ym for p in allowed_date_prefixes)
    if depth == 2:
        rel_ymd = f"{rel_parts[0]}/{rel_parts[1]}/{name}"
        return rel_ymd in allowed_date_prefixes
    return True


def safe_walk_jsonl(
    root: Path,
    *,
    allowed_date_prefixes: tuple[str, ...] | None = None,
) -> Iterator[tuple[Path, os.stat_result]]:
    """Yield ``(path, stat_result)`` for ``*.jsonl`` files without traversing symlinks/junctions.

    When ``allowed_date_prefixes`` is provided (e.g. for date-partitioned
    ``YYYY/MM/DD`` roots), top-level year/month/day subtrees outside those
    prefixes are pruned without descending.
    """
    if is_unsafe_path(root):
        return
    try:
        if not root.is_dir():
            return
    except OSError:
        return

    def _walk(directory: Path, depth: int, rel_parts: tuple[str, ...]) -> Iterator[tuple[Path, os.stat_result]]:
        try:
            with os.scandir(directory) as it:
                entries = list(it)
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if _is_unsafe_stat(st):
                continue
            if stat.S_ISDIR(st.st_mode):
                name = entry.name
                if allowed_date_prefixes is not None and not _date_prefix_allowed(
                    name, depth, rel_parts, allowed_date_prefixes
                ):
                    continue
                yield from _walk(Path(entry.path), depth + 1, (*rel_parts, name))
            elif stat.S_ISREG(st.st_mode) and entry.name.endswith(".jsonl"):
                yield Path(entry.path), st

    yield from _walk(root, 0, ())


class MtimeDirCache:
    """Thread-safe per-directory ``st_mtime_ns`` cache for ``*.jsonl`` tree walks."""

    COLD_AGE_SECONDS = 3600.0
    COLD_SWEEP_SECONDS = 60.0

    def __init__(
        self,
        max_dirs: int = 2048,
        *,
        cold_age_seconds: float = COLD_AGE_SECONDS,
        cold_sweep_seconds: float = COLD_SWEEP_SECONDS,
    ) -> None:
        self._max_dirs = max_dirs
        self._cold_age_seconds = cold_age_seconds
        self._cold_sweep_seconds = cold_sweep_seconds
        self._lock = threading.Lock()
        # dir -> (mtime_ns, subdirs: tuple[(name, path, sub_mtime_ns, checked_ts)], files: tuple[(path, last_st, checked_ts)], subtree_cache)
        self._dirs: dict[
            Path,
            tuple[
                int,
                tuple[tuple[str, Path, int, float], ...],
                list[tuple[Path, os.stat_result, float]],
            ],
        ] = {}
        self._cold_subtrees: dict[
            tuple[Path, tuple[str, ...] | None],
            tuple[float, bool, tuple[tuple[Path, os.stat_result], ...]],
        ] = {}

    def clear(self) -> None:
        with self._lock:
            self._dirs.clear()
            self._cold_subtrees.clear()

    def walk_jsonl(
        self,
        root: Path,
        *,
        allowed_date_prefixes: tuple[str, ...] | None = None,
        now_ts: float | None = None,
    ) -> list[tuple[Path, os.stat_result]]:
        if is_unsafe_path(root):
            return []
        try:
            root_st = root.stat(follow_symlinks=False)
        except OSError:
            return []
        if _is_unsafe_stat(root_st) or not stat.S_ISDIR(root_st.st_mode):
            return []

        now = now_ts if now_ts is not None else time.time()
        results: list[tuple[Path, os.stat_result]] = []

        def _is_cold(st_obj: os.stat_result) -> bool:
            return (now - (st_obj.st_mtime_ns / 1_000_000_000.0)) > self._cold_age_seconds

        def _walk(
            directory: Path,
            dir_st: os.stat_result,
            depth: int,
            rel_parts: tuple[str, ...],
        ) -> bool:
            """Walk ``directory`` and return True if any file/dir inside is warm."""
            with self._lock:
                cached = self._dirs.get(directory)
                if cached is not None and cached[0] == dir_st.st_mtime_ns:
                    subdirs = cached[1]
                    files_snapshot = tuple(cached[2])
                else:
                    cached = None
                    subdirs = ()
                    files_snapshot = ()
            any_warm = not _is_cold(dir_st)
            if cached is not None:
                for idx, (fp, prev_st, checked_ts) in enumerate(files_snapshot):
                    file_cold = _is_cold(prev_st)
                    if file_cold and 0.0 <= (now - checked_ts) < self._cold_sweep_seconds:
                        results.append((fp, prev_st))
                        continue
                    if is_unsafe_path(fp):
                        continue
                    try:
                        st = fp.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not _is_unsafe_stat(st) and stat.S_ISREG(st.st_mode):
                        with self._lock:
                            cur = self._dirs.get(directory)
                            if cur is not None and cur[0] == dir_st.st_mtime_ns:
                                cur_files = cur[2]
                                if idx < len(cur_files) and cur_files[idx][0] == fp:
                                    cur_files[idx] = (fp, st, now)
                        if not _is_cold(st):
                            any_warm = True
                        results.append((fp, st))
                subdir_stats: list[tuple[str, Path, os.stat_result | None, float]] = [
                    (name, sp, None, sub_checked_ts)
                    for name, sp, _sub_mtime_ns, sub_checked_ts in subdirs
                ]
            else:
                try:
                    with os.scandir(directory) as it:
                        entries = list(it)
                except OSError:
                    return any_warm
                new_subdirs: list[tuple[str, Path, int, float]] = []
                new_files: list[tuple[Path, os.stat_result, float]] = []
                subdir_stats = []
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        ep = Path(entry.path)
                        if is_unsafe_path(ep):
                            continue
                        st = entry.stat(follow_symlinks=False)
                        if _is_unsafe_stat(st):
                            continue
                        if sys.platform == "win32" and stat.S_ISDIR(st.st_mode):
                            st = ep.stat(follow_symlinks=False)
                            if _is_unsafe_stat(st) or not stat.S_ISDIR(st.st_mode):
                                continue
                    except OSError:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        new_subdirs.append((entry.name, ep, st.st_mtime_ns, now))
                        subdir_stats.append((entry.name, ep, st, now))
                    elif stat.S_ISREG(st.st_mode) and entry.name.endswith(".jsonl"):
                        new_files.append((ep, st, now))
                        if not _is_cold(st):
                            any_warm = True
                        results.append((ep, st))
                with self._lock:
                    if len(self._dirs) >= self._max_dirs and directory not in self._dirs:
                        self._dirs.clear()
                        self._cold_subtrees.clear()
                    self._dirs[directory] = (dir_st.st_mtime_ns, tuple(new_subdirs), new_files)

            for name, sp, st_opt, _sub_checked_ts in subdir_stats:
                if allowed_date_prefixes is not None and not _date_prefix_allowed(
                    name, depth, rel_parts, allowed_date_prefixes
                ):
                    continue
                cache_sub_key = (sp, None if depth >= 2 else allowed_date_prefixes)
                if st_opt is None:
                    with self._lock:
                        cold_sub = self._cold_subtrees.get(cache_sub_key)
                    if (
                        cold_sub is not None
                        and not cold_sub[1]
                        and 0.0 <= (now - cold_sub[0]) < self._cold_sweep_seconds
                    ):
                        results.extend(cold_sub[2])
                        continue
                    if is_unsafe_path(sp):
                        continue
                    try:
                        st_opt = sp.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if _is_unsafe_stat(st_opt) or not stat.S_ISDIR(st_opt.st_mode):
                        continue
                before_len = len(results)
                sub_warm = _walk(sp, st_opt, depth + 1, (*rel_parts, name))
                if sub_warm:
                    any_warm = True
                if allowed_date_prefixes is None or depth >= 2:
                    sub_items = tuple(results[before_len:])
                    with self._lock:
                        if len(self._cold_subtrees) >= self._max_dirs and cache_sub_key not in self._cold_subtrees:
                            self._cold_subtrees.clear()
                        self._cold_subtrees[cache_sub_key] = (now, sub_warm or not _is_cold(st_opt), sub_items)
            return any_warm

        _walk(root, root_st, 0, ())
        return results


class AgyRootTierTracker:
    """Hot/cold directory tiering for Orca ``agy-sessions/*/brain`` roots.

    Hot roots (live-lease hints + dirs modified within ``hot_age_seconds``) are
    returned every poll; cold roots are skipped until ``parent_dir`` mtime changes
    or ``cold_sweep_seconds`` elapses.
    """

    HOT_AGE_SECONDS = 86400.0
    COLD_SWEEP_SECONDS = 60.0

    def __init__(
        self,
        *,
        hot_age_seconds: float = HOT_AGE_SECONDS,
        cold_sweep_seconds: float = COLD_SWEEP_SECONDS,
    ) -> None:
        self._hot_age_seconds = float(hot_age_seconds)
        self._cold_sweep_seconds = float(cold_sweep_seconds)
        self._lock = threading.Lock()
        self._parent_mtime_ns: int = -1
        self._last_cold_sweep_mono: float = -1e9
        self._root_mtime_ns: dict[str, int] = {}

    @staticmethod
    def _key(path: Path) -> str:
        return os.path.normcase(os.path.normpath(str(path)))

    def clear(self) -> None:
        with self._lock:
            self._parent_mtime_ns = -1
            self._last_cold_sweep_mono = -1e9
            self._root_mtime_ns.clear()

    def record_root_mtime(self, root: Path, mtime_ns: int) -> None:
        key = self._key(root)
        with self._lock:
            self._root_mtime_ns[key] = max(0, int(mtime_ns))

    def select_due_roots(
        self,
        roots: Sequence[Path],
        *,
        hot_roots: Collection[Path] = (),
        parent_dir: Path | None = None,
        now_mono: float | None = None,
        now_wall: float | None = None,
    ) -> list[Path]:
        if not roots:
            return []
        mono = time.monotonic() if now_mono is None else now_mono
        wall = time.time() if now_wall is None else now_wall
        parent_mtime = -1
        if parent_dir is not None and not is_unsafe_path(parent_dir):
            try:
                parent_mtime = parent_dir.stat(follow_symlinks=False).st_mtime_ns
            except OSError:
                parent_mtime = -1
        hot_keys = {self._key(p) for p in hot_roots}
        with self._lock:
            parent_changed = parent_dir is not None and parent_mtime != self._parent_mtime_ns
            cold_due = (
                self._last_cold_sweep_mono < 0.0
                or not (0.0 <= (mono - self._last_cold_sweep_mono) < self._cold_sweep_seconds)
            )
            do_cold = parent_changed or cold_due
            active_keys: set[str] = set()
            due: list[Path] = []
            for root in roots:
                key = self._key(root)
                active_keys.add(key)
                last_m = self._root_mtime_ns.get(key)
                if (
                    do_cold
                    or key in hot_keys
                    or last_m is None
                    or (wall - (last_m / 1_000_000_000.0)) <= self._hot_age_seconds
                ):
                    due.append(root)
            if do_cold:
                self._parent_mtime_ns = parent_mtime
                self._last_cold_sweep_mono = mono
            for stale_key in [k for k in self._root_mtime_ns if k not in active_keys]:
                self._root_mtime_ns.pop(stale_key, None)
        return due
