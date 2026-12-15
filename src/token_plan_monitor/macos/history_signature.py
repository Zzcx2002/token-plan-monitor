"""AppKit-free signature over the inputs that shape the macOS history document.

The macOS history window re-lays out its charts, KPI row and disclosure table on
every monitor publish and every filter edit. :func:`history_document_signature`
folds those inputs into one hashable tuple so the controller can skip that
rebuild when nothing the document renders has changed. It lives in its own
module with no AppKit import so the rule stays unit-testable on Windows.
"""
from __future__ import annotations


def history_document_signature(
    *,
    view_mode: str,
    target: tuple,
    status: str,
    error: str | None,
    snapshot_plan: str | None,
    history_tail: tuple | None,
    history_length: int,
    alert_threshold: int,
    range_key: str,
    plan: str | None,
    kind: str | None,
    table_expanded: tuple,
    metered: tuple,
    width: int,
    theme: str,
    day: object,
) -> tuple:
    """Return the tuple identifying the currently drawn history document.

    ``target`` is ``(target_id, provider, region, revision)``; ``history_tail``
    is the newest row's identity; ``metered`` is the metered-mode state/filter
    key; ``width`` is the rounded plot width; ``day`` is the local calendar
    bucket the chart's right edge falls in, so a midnight rollover rebuilds.
    """
    return (
        view_mode, target, status, error, snapshot_plan, history_tail,
        history_length, alert_threshold, range_key, plan, kind,
        table_expanded, metered, width, theme, day,
    )
