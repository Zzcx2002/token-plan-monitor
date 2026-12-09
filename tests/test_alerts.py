from datetime import UTC, datetime, timedelta

from token_plan_monitor.core.alerts import evaluate
from token_plan_monitor.core.models import AlertSettings, QuotaWindow, UsageSnapshot

BASE_TIME = datetime(2026, 11, 16, 8, tzinfo=UTC)


def snapshot(percent, reset=None, kind="five_hour"):
    return UsageSnapshot(
        plan_type="agent_plan",
        plan_name="Agent Plan Large",
        queried_at=BASE_TIME,
        windows=(QuotaWindow(kind, percent, reset),),
    )


def kinds(events):
    return [(event.category, event.kind) for event in events]


def test_downward_crossing_fires_once_and_recovery_rearms():
    alert = AlertSettings(threshold_percent=10)
    armed = {}
    events, armed = evaluate(snapshot(50), snapshot(95), alert, armed, "volcengine")
    # 95% used = 5% remaining: below the threshold, first crossing fires.
    assert kinds(events) == [("low_quota", "five_hour")]
    assert events[0].remaining_percent == 5.0
    assert events[0].threshold_percent == 10
    assert events[0].provider == "volcengine"
    # Still low on the next refresh: no repeat.
    events, armed = evaluate(snapshot(95), snapshot(96), alert, armed, "volcengine")
    assert events == []
    # Recovery above the threshold re-arms silently.
    events, armed = evaluate(snapshot(96), snapshot(20), alert, armed, "volcengine")
    assert events == []
    # A window reset jumps remaining back up, so the next dip fires again.
    events, armed = evaluate(snapshot(20), snapshot(97), alert, armed, "volcengine")
    assert kinds(events) == [("low_quota", "five_hour")]


def test_first_observation_already_low_reminds_once():
    events, armed = evaluate(None, snapshot(95), AlertSettings(), {}, "volcengine")
    assert kinds(events) == [("low_quota", "five_hour")]
    events, _ = evaluate(snapshot(95), snapshot(95), AlertSettings(), armed, "volcengine")
    assert events == []


def test_disabled_alerts_emit_nothing_and_keep_armed_state():
    armed = {"five_hour": False}
    events, next_armed = evaluate(
        snapshot(95), snapshot(96), AlertSettings(enabled=False), armed, "volcengine"
    )
    assert events == []
    assert next_armed == armed


def test_reset_reminder_is_opt_in_and_needs_a_changed_known_reset():
    old_reset = BASE_TIME + timedelta(hours=4)
    new_reset = BASE_TIME + timedelta(hours=9)
    previous = snapshot(20, reset=old_reset)
    current = snapshot(5, reset=new_reset)
    events, _ = evaluate(previous, current, AlertSettings(notify_on_reset=False), {}, "volcengine")
    assert kinds(events) == []
    events, _ = evaluate(previous, current, AlertSettings(notify_on_reset=True), {}, "volcengine")
    assert kinds(events) == [("reset", "five_hour")]
    # Same reset, or an unknown one with < 5% drop: no reset event.
    events, _ = evaluate(current, current, AlertSettings(notify_on_reset=True), {}, "volcengine")
    assert kinds(events) == []
    events, _ = evaluate(snapshot(7), current, AlertSettings(notify_on_reset=True), {}, "volcengine")
    assert kinds(events) == []
    # Unknown -> known reset with >= 5% drop triggers reset.
    events, _ = evaluate(snapshot(20), current, AlertSettings(notify_on_reset=True), {}, "volcengine")
    assert kinds(events) == [("reset", "five_hour")]


def test_each_window_arms_independently_and_input_map_is_not_mutated():
    alert = AlertSettings(threshold_percent=10)
    previous = UsageSnapshot(
        plan_type="agent_plan", queried_at=BASE_TIME,
        windows=(QuotaWindow("five_hour", 20), QuotaWindow("weekly", 20)),
    )
    current = UsageSnapshot(
        plan_type="agent_plan", queried_at=BASE_TIME,
        windows=(QuotaWindow("five_hour", 95), QuotaWindow("weekly", 20)),
    )
    armed = {"weekly": True}
    events, next_armed = evaluate(previous, current, alert, armed, "bailian")
    assert kinds(events) == [("low_quota", "five_hour")]
    assert next_armed == {"weekly": True, "five_hour": False}
    assert armed == {"weekly": True}

def test_low_before_and_after_sleep_alerts_once_per_cycle():
    old = snapshot(95, BASE_TIME + timedelta(hours=1))
    new = snapshot(94, BASE_TIME + timedelta(hours=6))
    for notify_reset in (False, True):
        alert = AlertSettings(threshold_percent=10, notify_on_reset=notify_reset)
        _, armed = evaluate(None, old, alert, {}, "volcengine")
        events, armed = evaluate(old, new, alert, armed, "volcengine")
        assert [e.category for e in events] == (["low_quota", "reset"] if notify_reset else ["low_quota"])
        assert evaluate(new, new, alert, armed, "volcengine")[0] == []


def test_reset_jitter_within_60s_ignored_and_disabled_alert_rearms():
    old = snapshot(95, BASE_TIME + timedelta(hours=1))
    jittered = snapshot(94, BASE_TIME + timedelta(hours=1, seconds=45))
    events, armed = evaluate(
        old, jittered, AlertSettings(threshold_percent=10, notify_on_reset=True), {"five_hour": False}, "volcengine"
    )
    assert events == []
    assert armed == {"five_hour": False}

    # Recovery re-arms even when alert.enabled is False.
    events2, armed2 = evaluate(
        jittered, snapshot(10, BASE_TIME + timedelta(hours=1, seconds=45)),
        AlertSettings(enabled=False, threshold_percent=10), armed, "volcengine",
    )
    assert events2 == []
    assert armed2 == {"five_hour": True}



def test_evaluate_reset_transitions_and_none_threshold():
    alert = AlertSettings(enabled=True, threshold_percent=20, notify_on_reset=True)
    t0 = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)

    # Both reset_at None: requires >= 20% drop (10% drop does not reset).
    prev_none = UsageSnapshot("agent_plan", t0, (QuotaWindow("five_hour", 50.0, reset_at=None),))
    curr_small = UsageSnapshot("agent_plan", t0, (QuotaWindow("five_hour", 40.0, reset_at=None),))
    events, _ = evaluate(prev_none, curr_small, alert, {}, "volcengine")
    assert [e.category for e in events] == []

    curr_big = UsageSnapshot("agent_plan", t0, (QuotaWindow("five_hour", 20.0, reset_at=None),))
    events, _ = evaluate(prev_none, curr_big, alert, {}, "volcengine")
    assert [e.category for e in events] == ["reset"]

    # <= 60s reset_at drift with >= 5% drop triggers reset.
    prev_dt = UsageSnapshot("agent_plan", t0, (QuotaWindow("five_hour", 50.0, reset_at=t0),))
    curr_drift = UsageSnapshot(
        "agent_plan", t0, (QuotaWindow("five_hour", 44.0, reset_at=t0 + timedelta(seconds=30)),)
    )
    events, _ = evaluate(prev_dt, curr_drift, alert, {}, "volcengine")
    assert [e.category for e in events] == ["reset"]

    # None <-> datetime transition with >= 5% drop triggers reset.
    events, _ = evaluate(prev_none, curr_drift, alert, {}, "volcengine")
    assert [e.category for e in events] == ["reset"]
