"""Bounded per-file scan state helpers for the local agent log reader.

Kept in a standalone stdlib-only module so ``log_reader`` can import it without
creating a cycle (this module must never import ``log_reader``).
"""
from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from collections.abc import ItemsView
from pathlib import Path
from typing import Any, Generic, TypeVar

T = TypeVar("T")


def content_fingerprint(line: str) -> str:
    """Return the sha256 hex digest of a raw JSONL line, independent of offset."""
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


class CursorLRU(Generic[T]):
    """Bounded per-file cursor cache with oldest-access eviction.

    ``get`` refreshes recency so steady-state scans of active files keep their
    cursors hot. Eviction only drops the in-memory copy; committed cursors are
    still merged from ``cursor_path`` by :func:`merge_cursor_entries`.
    """

    def __init__(self, max_entries: int) -> None:
        self._max_entries = max(1, int(max_entries))
        self._entries: OrderedDict[Any, T] = OrderedDict()

    def touch(self, key: Any, value: T) -> None:
        entries = self._entries
        entries[key] = value
        entries.move_to_end(key)
        while len(entries) > self._max_entries:
            entries.popitem(last=False)

    def get(self, key: Any) -> T | None:
        value = self._entries.get(key)
        if value is not None:
            self._entries.move_to_end(key)
        return value

    def items(self) -> ItemsView[Any, T]:
        return self._entries.items()

    def snapshot(self) -> OrderedDict[Any, T]:
        return OrderedDict(self._entries)

    def restore(self, snapshot: OrderedDict[Any, T]) -> None:
        self._entries = OrderedDict(snapshot)

    def __contains__(self, key: Any) -> bool:
        return key in self._entries

    def __len__(self) -> int:
        return len(self._entries)


def _entry_mtime_ns(info: Any) -> int:
    value = info.get("mtime_ns") if isinstance(info, dict) else None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return -1


def merge_cursor_entries(
    cursor_path: Path,
    current: dict[str, dict[str, Any]],
    max_entries: int,
) -> dict[str, dict[str, Any]]:
    """Merge in-memory cursor updates with committed entries from ``cursor_path``.

    Entries already on disk are retained (``setdefault``) so evicting a cursor
    from the hot LRU never loses a previously committed cursor. The result is
    ordered newest ``mtime_ns`` first and bounded to ``max_entries``.
    """
    merged: dict[str, dict[str, Any]] = dict(current)
    try:
        raw = json.loads(cursor_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        raw = None
    entries = raw.get("cursors") if isinstance(raw, dict) else None
    if isinstance(entries, dict):
        for key, info in entries.items():
            if isinstance(key, str) and isinstance(info, dict):
                merged.setdefault(key, info)

    newest_first = sorted(merged.items(), key=lambda kv: _entry_mtime_ns(kv[1]), reverse=True)
    return dict(newest_first[: max(1, int(max_entries))])
