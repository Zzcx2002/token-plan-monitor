"""Shared Treeview sorting and clipboard-copy helpers for Tk history tables."""
from __future__ import annotations

from tkinter import ttk
from typing import Any

_SORT_SUFFIX_MULT = {"k": 1_000.0, "m": 1_000_000.0, "b": 1_000_000_000.0}


def _parse_sort_key(raw: Any) -> tuple[int, float, str]:
    """Convert cell text or numeric sort value into a homogeneous 3-tuple."""
    if raw is None:
        return (1, 0.0, "")
    if isinstance(raw, (int, float)):
        return (0, float(raw), "")
    text = str(raw).strip()
    if not text or text == "—":
        return (1, 0.0, "")
    cleaned = text.lstrip("≈~+ ").replace(",", "").rstrip("%").strip()
    sign = ""
    if cleaned.startswith("-"):
        sign = "-"
        cleaned = cleaned[1:].lstrip(" ")
    cleaned = sign + cleaned.lstrip("¥$€£").strip()
    mult = 1.0
    if cleaned and cleaned[-1].lower() in _SORT_SUFFIX_MULT:
        mult = _SORT_SUFFIX_MULT[cleaned[-1].lower()]
        cleaned = cleaned[:-1].strip()
    try:
        return (0, float(cleaned) * mult, "")
    except ValueError:
        return (0, 0.0, text.lower())


def sort_treeview_column(tree: ttk.Treeview, col: str) -> None:
    """Sort ``tree`` rows by ``col``, toggling ascending/descending on repeat clicks."""
    prev_col = getattr(tree, "_sort_col", None)
    desc = not getattr(tree, "_sort_desc", False) if prev_col == col else False
    tree._sort_col = col
    tree._sort_desc = desc
    sort_keys: dict[str, dict[str, Any]] = getattr(tree, "_sort_keys", {})

    def _row_key(iid: str) -> tuple[int, float, str]:
        row_map = sort_keys.get(iid)
        if row_map is not None and col in row_map:
            return _parse_sort_key(row_map[col])
        return _parse_sort_key(tree.set(iid, col))

    children = list(tree.get_children(""))
    present = [iid for iid in children if _row_key(iid)[0] == 0]
    missing = [iid for iid in children if _row_key(iid)[0] != 0]
    ordered = sorted(present, key=_row_key, reverse=desc) + missing
    for idx, iid in enumerate(ordered):
        tree.move(iid, "", idx)
        tree.item(iid, tags=("zebra",) if idx % 2 == 1 else ())

    base_titles: dict[str, str] = getattr(tree, "_base_titles", {})
    arrow = " · ▼" if desc else " · ▲"
    for key, title in base_titles.items():
        tree.heading(key, text=f"{title}{arrow}" if key == col else title)


def copy_selected_treeview_rows(tree: ttk.Treeview) -> str:
    """Copy selected Treeview row(s) as tab-separated lines to the clipboard."""
    selected = tree.selection()
    if not selected:
        return ""
    lines = ["\t".join(str(v) for v in tree.item(iid, "values")) for iid in selected]
    text = "\n".join(lines)
    tree.clipboard_clear()
    tree.clipboard_append(text)
    tree.update_idletasks()
    return text


def install_treeview_interactions(
    tree: ttk.Treeview,
    base_titles: dict[str, str],
    sort_keys: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Attach click-to-sort column headings and Ctrl+C row copy to ``tree``."""
    tree._base_titles = dict(base_titles)
    tree._sort_keys = sort_keys or {}
    tree._sort_col = None
    tree._sort_desc = False
    for key in base_titles:
        tree.heading(key, command=lambda k=key: sort_treeview_column(tree, k))

    def _on_copy(_event: Any = None) -> str:
        copy_selected_treeview_rows(tree)
        return "break"

    tree.bind("<Control-c>", _on_copy)
    tree.bind("<Control-C>", _on_copy)
