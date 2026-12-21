"""Shared Tk Canvas test helpers."""
from __future__ import annotations

from typing import Any


def canvas_text_items(canvas: Any) -> list[tuple[int, str]]:
    """Return ``(item_id, text)`` pairs for both native ``text`` and ``aa_text`` items."""
    meta = getattr(canvas, "_aa_text_meta", None)
    aa_meta = meta if isinstance(meta, dict) else {}
    items: list[tuple[int, str]] = []
    for item_id in canvas.find_all():
        if item_id in aa_meta:
            items.append((item_id, str(aa_meta[item_id][0])))
        elif canvas.type(item_id) == "text":
            items.append((item_id, str(canvas.itemcget(item_id, "text"))))
    return items
