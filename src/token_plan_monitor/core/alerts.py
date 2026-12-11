"""Pure alert trigger rules: when a low-quota or reset event fires.

The armed map lives in the monitor's memory (cleared on provider/account
switches, not persisted): a window fires once per downward crossing and
re-arms when its remaining quota climbs back to the threshold -- which a
window reset does naturally. Restarting the app while still low reminds
once more, a deliberate trade-off against a persisted state file.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .models import AlertSettings, UsageSnapshot
from .trends import is_reset_boundary


@dataclass(frozen=True)
class AlertEvent:
    category: str  # "low_quota" | "reset"
    kind: str
    provider: str
    remaining_percent: float
    threshold_percent: int
    plan_name: str | None = None
    #: Optional trend context, attached by the monitor when available.
    exhausted_at: datetime | None = None
    resets_before_exhaustion: bool | None = None
    account_label: str = ""
    plan_type: str = ""
    window_label: str | None = None
    target_id: str = ""


def evaluate(
    previous: UsageSnapshot | None,
    current: UsageSnapshot,
    alert: AlertSettings,
    armed: dict[str, bool],
    provider: str,
    *,
    account_label: str = "",
    target_id: str = "",
) -> tuple[list[AlertEvent], dict[str, bool]]:
    """Return (events, new armed map). Never mutates the input map."""
    next_armed = dict(armed)
    events: list[AlertEvent] = []
    previous_windows = (
        {window.kind: window for window in previous.windows} if previous else {}
    )
    for window in current.windows:
        before = previous_windows.get(window.kind)
        if before is None:
            new_cycle = False
        else:
            drop = before.used_percent - window.used_percent
            if before.reset_at is not None and window.reset_at is not None:
                new_cycle = (
                    is_reset_boundary(before.reset_at, window.reset_at)
                    or (window.reset_at != before.reset_at and drop >= 5.0)
                    or drop >= 20.0
                )
            elif before.reset_at is None and window.reset_at is None:
                new_cycle = drop >= 20.0
            else:
                new_cycle = drop >= 5.0
        if new_cycle:
            next_armed[window.kind] = True
        if window.remaining_percent < alert.threshold_percent:
            # Missing entry means armed: the first observation already low
            # deserves a reminder too.
            if alert.enabled and next_armed.get(window.kind, True):
                events.append(
                    AlertEvent(
                        category="low_quota",
                        kind=window.kind,
                        provider=provider,
                        remaining_percent=window.remaining_percent,
                        threshold_percent=alert.threshold_percent,
                        plan_name=current.plan_name,
                        account_label=account_label,
                        plan_type=current.plan_type,
                        window_label=window.label,
                        target_id=target_id,
                    )
                )
                next_armed[window.kind] = False
        else:
            next_armed[window.kind] = True
        if alert.enabled and new_cycle and alert.notify_on_reset:
            events.append(
                AlertEvent(
                    category="reset",
                    kind=window.kind,
                    provider=provider,
                    remaining_percent=window.remaining_percent,
                    threshold_percent=alert.threshold_percent,
                    plan_name=current.plan_name,
                    account_label=account_label,
                    plan_type=current.plan_type,
                    window_label=window.label,
                    target_id=target_id,
                )
            )
    return events, next_armed