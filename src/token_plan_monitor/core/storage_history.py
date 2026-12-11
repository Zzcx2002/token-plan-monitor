"""Append-only usage history storage mixin with in-memory tail cache and throttled pruning."""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..providers import get_provider
from .atomic_io import atomic_write_bytes
from .history import (
    HISTORY_MAX_ROWS,
    HistoryEntry,
    QuotaSource,
    parse_line,
    prune,
    should_append,
)
from .models import DEFAULT_REGION, CacheError, ConfigurationError, validate_region

logger = logging.getLogger(__name__)

HISTORY_PRUNE_EVERY_APPENDS = 200
HISTORY_PRUNE_GROWTH_BYTES = 2 * 1024 * 1024


def _effective_max_rows() -> int:
    storage_mod = sys.modules.get("token_plan_monitor.core.storage")
    if storage_mod is not None:
        return int(getattr(storage_mod, "HISTORY_MAX_ROWS", HISTORY_MAX_ROWS))
    return HISTORY_MAX_ROWS


class HistoryStorageMixin:
    """Mixin providing JSONL history persistence for ``Storage``."""

    data_dir: Path
    _lock_for: Any
    _read_json: Any
    _write_json: Any

    def _init_history_cache(self) -> None:
        # Tail entry per (provider, region, account, plan_type) for O(1) dedup
        self._history_tail_cache: dict[tuple[str, str, str, str], HistoryEntry] = {}
        # Cached entries per history file path (invalidated/updated on _write_history)
        self._history_entries_cache: dict[Path, list[HistoryEntry]] = {}
        self._history_file_stat: dict[Path, tuple[int, int] | None] = {}
        self._history_append_counts: dict[Path, int] = {}
        self._history_last_prune_size: dict[Path, int] = {}
        self._legacy_assignment_cache: dict[Path, tuple[tuple[int, int] | None, dict[str, Any] | None]] = {}
        self._legacy_rows_cache: dict[tuple[Path, str], tuple[tuple[int, int] | None, list[HistoryEntry]]] = {}

    @staticmethod
    def _history_stat_key(path: Path) -> tuple[int, int] | None:
        try:
            st = path.stat()
            return (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            return None

    def _invalidate_history_cache(self, path: Path, provider: str, region: str) -> None:
        self._history_entries_cache.pop(path, None)
        self._history_file_stat.pop(path, None)
        for k in [k for k in self._history_tail_cache if k[0] == provider and k[1] == region]:
            self._history_tail_cache.pop(k, None)

    def history_path(self, provider: str, region: str = DEFAULT_REGION) -> Path:
        get_provider(provider)
        region = validate_region(provider, region)
        return self.data_dir / "history" / f"{provider}.{region}.jsonl"

    def _legacy_rows(self, source: QuotaSource) -> list[HistoryEntry]:
        path = self.data_dir / "history" / f"{source.provider}.jsonl"
        try:
            return prune(self._read_history(path, source.account), datetime.now(UTC))
        except OSError as exc:
            raise CacheError("无法读取旧版用量历史") from exc

    def _assignment_path(self, source: QuotaSource) -> Path:
        return self.data_dir / "history" / "assignments" / source.provider / f"{source.account}.json"

    def unassigned_history_count(self, source: QuotaSource) -> int:
        with self._lock_for("history"):
            if self._read_json(self._assignment_path(source)):
                return 0
            return len(self._legacy_rows(source))

    def assign_legacy_history(self, source: QuotaSource, region: str) -> None:
        region = validate_region(source.provider, region)
        with self._lock_for("history"):
            path = self._assignment_path(source)
            saved = self._read_json(path)
            if saved is not None:
                if saved.get("region") != region:
                    raise ConfigurationError("这批旧记录已归入其他地域")
                return
            if self._cached_legacy_rows(source):
                self._write_json(path, {"region": region})
                self._legacy_assignment_cache.pop(path, None)

    def _cached_assignment(self, source: QuotaSource) -> dict[str, Any] | None:
        path = self._assignment_path(source)
        stat_key = self._history_stat_key(path)
        cached = self._legacy_assignment_cache.get(path)
        if cached is not None and cached[0] == stat_key:
            return cached[1]
        value = self._read_json(path)
        self._legacy_assignment_cache[path] = (stat_key, value)
        return value

    def _cached_legacy_rows(self, source: QuotaSource) -> list[HistoryEntry]:
        path = self.data_dir / "history" / f"{source.provider}.jsonl"
        stat_key = self._history_stat_key(path)
        key = (path, source.account)
        cached = self._legacy_rows_cache.get(key)
        if cached is not None and cached[0] == stat_key:
            return list(cached[1])
        rows = self._legacy_rows(source)
        self._legacy_rows_cache[key] = (stat_key, rows)
        return list(rows)

    def _include_legacy(self, entries: list[HistoryEntry], source: QuotaSource) -> list[HistoryEntry]:
        assignment = self._cached_assignment(source) or {}
        if assignment.get("region") != source.region:
            return entries
        combined = dict.fromkeys((*self._cached_legacy_rows(source), *entries))
        return sorted(combined, key=lambda row: row.queried_at)

    def _populate_tail_cache(
        self, path: Path, provider: str, region: str, entries: list[HistoryEntry]
    ) -> None:
        stale_keys = [k for k in self._history_tail_cache if k[0] == provider and k[1] == region]
        for k in stale_keys:
            self._history_tail_cache.pop(k, None)
        self._history_entries_cache[path] = entries
        for item in entries:
            self._history_tail_cache[(provider, region, item.account, item.plan_type)] = item

    @staticmethod
    def _append_rows_to_file(path: Path, rows: Sequence[HistoryEntry]) -> int:
        """Append serialized rows without per-append fsync, repairing any torn tail."""
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = "".join(row.to_line() + "\n" for row in rows).encode("utf-8")
        with path.open("a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() > 0:
                handle.seek(-1, os.SEEK_END)
                if handle.read(1) != b"\n":
                    handle.write(b"\n")
            handle.write(payload)
            handle.flush()
            return handle.tell()

    def append_history(
        self, entry: HistoryEntry, provider: str, *, region: str = DEFAULT_REGION
    ) -> list[HistoryEntry]:
        """Append one observation and return the retained rows (all accounts)."""
        return self.append_history_batch((entry,), provider, region=region)

    def append_history_batch(
        self,
        new_entries: Sequence[HistoryEntry],
        provider: str,
        *,
        region: str = DEFAULT_REGION,
    ) -> list[HistoryEntry]:
        """Append a batch of observations for one provider/region using the tail cache."""
        items = list(new_entries)
        path = self.history_path(provider, region)
        region = validate_region(provider, region)
        if not items:
            return self.load_history(provider, limit=_effective_max_rows(), region=region)

        max_rows = _effective_max_rows()
        with self._lock_for("history"):
            try:
                current_stat = self._history_stat_key(path)
                cold_cache = (
                    path not in self._history_entries_cache
                    or self._history_file_stat.get(path) != current_stat
                )
                if cold_cache:
                    entries = self._read_history(path)
                    self._populate_tail_cache(path, provider, region, entries)
                    stat_key = self._history_stat_key(path)
                    self._history_file_stat[path] = stat_key
                    self._history_last_prune_size[path] = stat_key[1] if stat_key else 0
                else:
                    entries = self._history_entries_cache[path]

                to_write: list[HistoryEntry] = []
                pending_tail: dict[tuple[str, str, str, str], HistoryEntry] = {}
                for item in items:
                    key = (provider, region, item.account, item.plan_type)
                    last = pending_tail.get(key) or self._history_tail_cache.get(key)
                    if should_append(last, item):
                        to_write.append(item)
                        pending_tail[key] = item

                file_size = self._history_last_prune_size.get(path, 0)
                if to_write:
                    file_size = self._append_rows_to_file(path, to_write)
                    entries.extend(to_write)
                    self._history_tail_cache.update(pending_tail)
                    self._history_file_stat[path] = self._history_stat_key(path)
                    self._history_append_counts[path] = (
                        self._history_append_counts.get(path, 0) + len(to_write)
                    )

                max_ts = max(item.queried_at for item in items)
                append_count = self._history_append_counts.get(path, 0)
                growth = file_size - self._history_last_prune_size.get(path, 0)
                should_prune = (
                    cold_cache
                    or append_count >= HISTORY_PRUNE_EVERY_APPENDS
                    or growth >= HISTORY_PRUNE_GROWTH_BYTES
                    or len(entries) > max_rows + HISTORY_PRUNE_EVERY_APPENDS
                    or max_rows <= HISTORY_PRUNE_EVERY_APPENDS
                )
                if should_prune:
                    kept = prune(entries, max_ts, max_rows=max_rows)
                    if len(kept) != len(entries):
                        self._write_history(path, kept)
                        self._populate_tail_cache(path, provider, region, kept)
                        stat_key = self._history_stat_key(path)
                        self._history_file_stat[path] = stat_key
                        self._history_last_prune_size[path] = stat_key[1] if stat_key else file_size
                    else:
                        self._history_append_counts[path] = 0
                        stat_key = self._history_stat_key(path)
                        self._history_file_stat[path] = stat_key
                        self._history_last_prune_size[path] = stat_key[1] if stat_key else file_size
                    view_entries = kept
                else:
                    view_entries = prune(entries, max_ts, max_rows=max_rows)

                return self._include_legacy(
                    list(view_entries), QuotaSource(provider, region, items[-1].account)
                )
            except OSError as exc:
                self._invalidate_history_cache(path, provider, region)
                raise CacheError(f"无法写入用量历史：{path.name}") from exc

    def _load_cached_history(
        self, path: Path, provider: str, region: str, account: str | None = None
    ) -> list[HistoryEntry]:
        current_stat = self._history_stat_key(path)
        if (
            path in self._history_entries_cache
            and self._history_file_stat.get(path) == current_stat
        ):
            entries = self._history_entries_cache[path]
        else:
            entries = self._read_history(path)
            self._populate_tail_cache(path, provider, region, entries)
            self._history_file_stat[path] = current_stat
            self._history_last_prune_size[path] = current_stat[1] if current_stat else 0
        if account is None:
            return list(entries)
        return [entry for entry in entries if entry.account == account]

    def load_history(
        self,
        provider: str,
        account: str | None = None,
        limit: int = 2000,
        *,
        region: str = DEFAULT_REGION,
    ) -> list[HistoryEntry]:
        """Newest observations for a provider, optionally one account only."""
        path = self.history_path(provider, region)
        with self._lock_for("history"):
            try:
                entries = self._load_cached_history(path, provider, region, account)
            except OSError as exc:
                raise CacheError(f"无法读取用量历史：{path.name}") from exc
            if account:
                entries = self._include_legacy(entries, QuotaSource(provider, region, account))
            return entries[-limit:] if limit > 0 else []

    def load_history_with_unassigned(
        self,
        provider: str,
        account: str,
        limit: int = 2000,
        *,
        region: str = DEFAULT_REGION,
    ) -> tuple[list[HistoryEntry], int]:
        """Load account history and unassigned legacy row count in a single pass."""
        path = self.history_path(provider, region)
        source = QuotaSource(provider, region, account)
        with self._lock_for("history"):
            try:
                entries = self._load_cached_history(path, provider, region, account)
            except OSError as exc:
                raise CacheError(f"无法读取用量历史：{path.name}") from exc
            assignment = self._cached_assignment(source)
            if assignment:
                unassigned = 0
                if assignment.get("region") == source.region:
                    combined = dict.fromkeys((*self._cached_legacy_rows(source), *entries))
                    entries = sorted(combined, key=lambda row: row.queried_at)
            else:
                unassigned = len(self._cached_legacy_rows(source))
            return (entries[-limit:] if limit > 0 else []), unassigned

    def _read_history(self, path: Path, account: str | None = None) -> list[HistoryEntry]:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                entries: list[HistoryEntry] = []
                for line in handle:
                    entry = parse_line(line)
                    if entry is not None and (account is None or entry.account == account):
                        entries.append(entry)
                return entries
        except FileNotFoundError:
            if path.parent.exists() and not path.parent.is_dir():
                raise
            return []

    def _write_history(self, path: Path, entries: list[HistoryEntry]) -> None:
        try:
            payload = "".join(entry.to_line() + "\n" for entry in entries).encode("utf-8")
            atomic_write_bytes(path, payload, fsync=True)
            self._history_entries_cache.pop(path, None)
            self._history_append_counts[path] = 0
            try:
                self._history_last_prune_size[path] = path.stat().st_size
            except OSError:
                self._history_last_prune_size[path] = len(payload)
        except OSError as exc:
            raise CacheError(f"无法写入用量历史：{path.name}") from exc
