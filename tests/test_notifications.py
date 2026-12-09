"""MacNotifier decision logic with injected fake centers (review P0-3).

The UN authorization/settings callbacks are async in production; the fakes
land settings synchronously and let each test fire the authorization answer
by hand, which is exactly the race the pending queue exists for.
"""

import sys
import types

import pytest

pytest.importorskip("AppKit")

from token_plan_monitor.core.alerts import AlertEvent
from token_plan_monitor.macos import notifications as nt  # noqa: E402


def make_event(kind="five_hour", category="low_quota", percent=8.0):
    return AlertEvent(category, kind, "volcengine", percent, 10, "Agent Plan")


class FakeSettings:
    def __init__(self, status):
        self._status = status

    def authorizationStatus(self):
        return self._status


class FakeUNCenter:
    def __init__(self, status):
        self.status = status
        self.added = []
        self.auth_handlers = []
        self.delegate = None

    def setDelegate_(self, delegate):
        self.delegate = delegate

    def getNotificationSettingsWithCompletionHandler_(self, handler):
        handler(FakeSettings(self.status))

    def requestAuthorizationWithOptions_completionHandler_(self, options, handler):
        self.auth_handlers.append(handler)

    def addNotificationRequest_withCompletionHandler_(self, request, handler):
        self.added.append((request, handler))


class FakeLegacyCenter:
    def __init__(self):
        self.delivered = []
        self.delegate = None

    def setDelegate_(self, delegate):
        self.delegate = delegate

    def deliverNotification_(self, note):
        self.delivered.append(note)


class FakeNote:
    def __init__(self):
        self.title = None
        self.text = None

    def init(self):
        return self

    def setTitle_(self, value):
        self.title = value

    def setInformativeText_(self, value):
        self.text = value


def fake_un_module():
    mod = types.ModuleType("UserNotifications")
    mod.UNAuthorizationStatusNotDetermined = 0
    mod.UNAuthorizationStatusDenied = 1
    mod.UNAuthorizationStatusAuthorized = 2
    mod.UNAuthorizationOptionAlert = 1
    mod.UNAuthorizationOptionSound = 2
    mod.UNNotificationInterruptionLevelTimeSensitive = "time-sensitive"

    class Content:
        def __init__(self):
            self.title = self.body = self.sound = self.interruption = None

        def init(self):
            return self

        def setTitle_(self, value):
            self.title = value

        def setBody_(self, value):
            self.body = value

        def setSound_(self, value):
            self.sound = value

        def setInterruptionLevel_(self, value):
            self.interruption = value

    mod.UNMutableNotificationContent = types.SimpleNamespace(alloc=Content)
    mod.UNNotificationSound = types.SimpleNamespace(defaultSound=lambda: "default-sound")
    mod.UNNotificationRequest = types.SimpleNamespace(
        requestWithIdentifier_content_trigger_=lambda ident, content, trigger: (ident, content, trigger)
    )
    return mod


@pytest.fixture
def cocoa(monkeypatch):
    """Fake AppKit/Foundation: legacy delivery runs synchronously on 'main'."""
    legacy_center = FakeLegacyCenter()
    fake_a = types.SimpleNamespace(
        NSUserNotification=types.SimpleNamespace(alloc=FakeNote),
        NSUserNotificationCenter=types.SimpleNamespace(
            defaultUserNotificationCenter=lambda: legacy_center
        ),
    )
    fake_f = types.SimpleNamespace(
        NSOperationQueue=types.SimpleNamespace(
            mainQueue=lambda: types.SimpleNamespace(
                addOperationWithBlock_=lambda block: block()
            )
        ),
    )
    monkeypatch.setattr(nt, "A", fake_a)
    monkeypatch.setattr(nt, "F", fake_f)
    return legacy_center


def make_notifier(monkeypatch, status, legacy_center=None):
    monkeypatch.setitem(sys.modules, "UserNotifications", fake_un_module())
    center = FakeUNCenter(status)
    notifier = nt.MacNotifier(center=center, legacy_center=legacy_center)
    return notifier, center


def test_undetermined_alert_is_held_then_delivered_on_grant(cocoa, monkeypatch):
    notifier, center = make_notifier(monkeypatch, 0)
    notifier.notify(make_event())
    # Nothing delivered yet, the prompt is up, the alert is held.
    assert center.added == []
    assert len(center.auth_handlers) == 1
    assert len(notifier._pending) == 1

    center.auth_handlers[0](True, None)

    assert notifier.authorization_status() == "authorized"
    assert notifier._pending == []
    assert len(center.added) == 1
    ident, content, _trigger = center.added[0][0]
    assert ident.startswith("low_quota-five_hour-")
    assert content.interruption == "time-sensitive"
    assert content.title


def test_undetermined_alert_flushes_to_legacy_on_denial(cocoa, monkeypatch):
    notifier, center = make_notifier(monkeypatch, 0, legacy_center=cocoa)
    notifier.notify(make_event())
    center.auth_handlers[0](False, None)
    assert center.added == []
    assert len(cocoa.delivered) == 1
    assert cocoa.delivered[0].title
    assert notifier._pending == []


def test_pending_dedupes_by_window_and_is_bounded(cocoa, monkeypatch):
    notifier, center = make_notifier(monkeypatch, 0)
    notifier.notify(make_event(kind="five_hour", percent=8.0))
    notifier.notify(make_event(kind="five_hour", percent=5.0))
    # Newest observation per (category, kind) wins.
    assert len(notifier._pending) == 1
    assert notifier._pending[0].remaining_percent == 5.0
    for index in range(10):
        notifier.notify(make_event(kind=f"window-{index}"))
    assert len(notifier._pending) == notifier._PENDING_LIMIT


def test_un_delivery_error_falls_back_to_legacy(cocoa, monkeypatch):
    notifier, center = make_notifier(monkeypatch, 2, legacy_center=cocoa)
    notifier.notify(make_event())
    assert len(center.added) == 1
    # The cached status said authorized, but the system rejected the request
    # (e.g. the user just denied in System Settings): legacy gets one try.
    center.added[0][1](object())
    assert len(cocoa.delivered) == 1


def test_denied_status_tries_legacy_even_without_a_prebuilt_center(cocoa, monkeypatch):
    notifier, center = make_notifier(monkeypatch, 1, legacy_center=None)
    notifier.notify(make_event())
    assert center.added == []
    # The legacy center is created lazily on the main thread.
    assert len(cocoa.delivered) == 1


def test_authorized_delivery_uses_un_with_unique_ids(cocoa, monkeypatch):
    notifier, center = make_notifier(monkeypatch, 2)
    notifier.notify(make_event(kind="five_hour"))
    notifier.notify(make_event(kind="weekly"))
    assert len(center.added) == 2
    assert cocoa.delivered == []
    ids = [request[0] for request, _handler in center.added]
    assert len(set(ids)) == 2


def test_grant_with_no_pending_alerts_delivers_nothing(cocoa, monkeypatch):
    notifier, center = make_notifier(monkeypatch, 0)
    notifier.request_authorization()
    center.auth_handlers[0](True, None)
    assert center.added == []
    assert notifier.authorization_status() == "authorized"


def test_removed_legacy_api_marks_the_path_dead(cocoa, monkeypatch):
    # A future macOS removes NSUserNotification (deprecated since 11.0): the
    # AttributeError must mark the path dead, not retry on every alert.
    monkeypatch.delattr(nt.A, "NSUserNotification")
    notifier, center = make_notifier(monkeypatch, 1)  # denied -> legacy attempt
    notifier.notify(make_event())
    assert notifier.legacy_dead is True
    assert center.added == []
    # Later alerts degrade silently instead of raising or retrying.
    notifier.notify(make_event())
    assert notifier.legacy_dead is True


def test_denied_authorization_with_dead_legacy_drops_pending(cocoa, monkeypatch):
    notifier, center = make_notifier(monkeypatch, 0)
    notifier.notify(make_event())
    assert len(notifier._pending) == 1
    monkeypatch.delattr(nt.A, "NSUserNotification")
    center.auth_handlers[0](False, None)
    assert notifier.legacy_dead is True
    assert notifier._pending == []


def test_bundle_init_assumes_not_determined_before_async_settings_reply(cocoa, monkeypatch):
    monkeypatch.setitem(sys.modules, "UserNotifications", fake_un_module())
    deferred_handlers = []

    class DeferredCenter(FakeUNCenter):
        def getNotificationSettingsWithCompletionHandler_(self, handler):
            deferred_handlers.append(handler)

    center = DeferredCenter(0)
    sys.modules["UserNotifications"].UNUserNotificationCenter = types.SimpleNamespace(
        currentNotificationCenter=lambda: center
    )
    fake_bundle = types.SimpleNamespace(
        bundleIdentifier=lambda: "com.example.app",
        bundlePath=lambda: "/Applications/Test.app",
    )
    monkeypatch.setattr(
        nt,
        "F",
        types.SimpleNamespace(
            NSBundle=types.SimpleNamespace(mainBundle=lambda: fake_bundle),
            NSOperationQueue=nt.F.NSOperationQueue,
        ),
    )

    changes = []
    notifier = nt.MacNotifier(on_status_change=changes.append)
    assert notifier.authorization_status() == "not_determined"

    # Two simultaneous alerts before settings callback lands enqueue and only prompt once.
    notifier.notify(make_event(kind="five_hour"))
    notifier.notify(make_event(kind="weekly"))
    assert center.added == []
    assert len(center.auth_handlers) == 1
    assert len(notifier._pending) == 2

    center.auth_handlers[0](True, None)
    assert notifier.authorization_status() == "authorized"
    assert changes == ["authorized"]
    assert len(center.added) == 2
    assert len({req[0] for req, _ in center.added}) == 2


def test_metered_alert_notification_copy_and_dedupe_key():
    from decimal import Decimal

    from token_plan_monitor.metered.alerts import MeteredAlertEvent

    ev = MeteredAlertEvent(
        category="low_balance",
        account_id="ds-main",
        account_label="DeepSeek 主力",
        provider="deepseek",
        currency="CNY",
        current_value=Decimal("12.00"),
        threshold_value=Decimal("20.00"),
    )
    assert nt.MacNotifier._event_dedupe_key(ev) == ("low_balance", "ds-main")
    title, body = nt.MacNotifier._event_copy(ev)
    assert "DeepSeek 主力" in title
    assert "¥12.00" in body
    assert nt.MacNotifier._event_request_id(ev).startswith("low_balance-ds-main-")


def test_agent_notification_dedupe_key_separates_main_and_subagents(cocoa, monkeypatch):
    from token_plan_monitor.agent.activity import AgentNotificationEvent

    main_ev = AgentNotificationEvent(
        category="agent_waiting_approval",
        agent_id="claude_code",
        label="Claude Code",
        session_key="hook:claude_code:s1",
        detail="等待确认 · Bash",
        is_subagent=False,
    )
    sub_ev_a = AgentNotificationEvent(
        category="agent_waiting_approval",
        agent_id="claude_code",
        label="Claude Code",
        session_key="hook:claude_code:s1:sub:a1",
        detail="等待确认 · Bash",
        is_subagent=True,
        subagent_type="Explore",
    )
    sub_ev_b = AgentNotificationEvent(
        category="agent_waiting_approval",
        agent_id="claude_code",
        label="Claude Code",
        session_key="hook:claude_code:s1:sub:a2",
        detail="等待确认 · Edit",
        is_subagent=True,
        subagent_type="Plan",
    )
    assert nt.MacNotifier._event_dedupe_key(main_ev) == (
        "agent_waiting_approval", "claude_code", False, "hook:claude_code:s1",
    )
    assert nt.MacNotifier._event_dedupe_key(sub_ev_a) == (
        "agent_waiting_approval", "claude_code", True, "hook:claude_code:s1:sub:a1",
    )
    notifier, _center = make_notifier(monkeypatch, 0)
    notifier.notify_agent(main_ev)
    notifier.notify_agent(sub_ev_a)
    notifier.notify_agent(sub_ev_b)
    assert len(notifier._pending) == 3


def test_quota_alert_dedupe_key_separates_multi_plan_targets(cocoa, monkeypatch):
    ev_a = AlertEvent("low_quota", "five_hour", "volcengine", 8.0, 10, "Agent Plan", target_id="acct_a:agent_plan")
    ev_b = AlertEvent("low_quota", "five_hour", "volcengine", 6.0, 10, "Agent Plan", target_id="acct_b:agent_plan")
    ev_a2 = AlertEvent("low_quota", "five_hour", "volcengine", 4.0, 10, "Agent Plan", target_id="acct_a:agent_plan")
    ev_legacy_v = AlertEvent("low_quota", "five_hour", "volcengine", 7.0, 10, "Agent Plan")
    ev_legacy_b = AlertEvent("low_quota", "five_hour", "bailian", 7.0, 10, "Token Plan")

    assert nt.MacNotifier._event_dedupe_key(ev_a) == ("low_quota", "five_hour", "acct_a:agent_plan")
    assert nt.MacNotifier._event_dedupe_key(ev_b) == ("low_quota", "five_hour", "acct_b:agent_plan")
    assert nt.MacNotifier._event_dedupe_key(ev_legacy_v) == ("low_quota", "five_hour", "volcengine")
    assert nt.MacNotifier._event_dedupe_key(ev_legacy_b) == ("low_quota", "five_hour", "bailian")

    notifier, _center = make_notifier(monkeypatch, 0)
    notifier.notify(ev_a)
    notifier.notify(ev_b)
    notifier.notify(ev_a2)
    assert len(notifier._pending) == 2
    assert {e.target_id: e.remaining_percent for e in notifier._pending} == {
        "acct_a:agent_plan": 4.0,
        "acct_b:agent_plan": 6.0,
    }
