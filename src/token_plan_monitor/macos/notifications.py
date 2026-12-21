"""System notifications for quota alerts: UN first, legacy fallback, guard.

UNUserNotificationCenter needs a real .app bundle: a bare Python process has
no bundle proxy and ``currentNotificationCenter()`` raises
NSInternalInconsistencyException (verified on-device). Source runs and
--preview therefore never touch the UN API -- ``un_available`` says so and
the settings window reports it. Local notifications need no entitlement and
work under the project's ad-hoc signature; a rebuild changes the cdhash and
may reset the authorization, so the status is re-checked (asynchronously)
before every send. Because that refresh lands one runloop turn later, a
stale "authorized" cache cannot be trusted alone: a UN delivery error falls
back to the legacy path, and an alert arriving while authorization is still
undetermined is held and delivered once the user answers -- the monitor
arms once per threshold crossing, so a dropped alert is lost forever.
"""

from __future__ import annotations

import logging
import sys
import threading
import time

import AppKit as A
import Foundation as F
import objc

from ..agent.activity import AgentNotificationEvent
from ..agent.presentation import agent_notification_copy
from ..core.alerts import AlertEvent
from ..core.models import provider_label
from ..core.presentation import alert_notification
from ..metered.alerts import MeteredAlertEvent
from ..metered.presentation import metered_alert_notification

if sys.platform == "darwin":
    try:
        import UserNotifications as _UN_MODULE
    except Exception:
        _UN_MODULE = None
else:
    _UN_MODULE = None

try:
    _UN_PROTOCOL = (
        objc.protocolNamed("UNUserNotificationCenterDelegate")
        if _UN_MODULE is not None and hasattr(objc, "protocolNamed")
        else None
    )
except Exception:
    _UN_PROTOCOL = None

_DELEGATE_CLASS_KWARGS = {"protocols": [_UN_PROTOCOL]} if _UN_PROTOCOL is not None else {}

logger = logging.getLogger(__name__)


def un_available(bundle_id: str | None, bundle_path: str | None) -> bool:
    """Pure guard: only a bundled app with an identifier may use UN."""
    return bool(bundle_id) and bool(bundle_path) and str(bundle_path).endswith(".app")


def delivery_path(center, legacy_center, status: str) -> str:
    """Pure choice between the three delivery paths, testable without OS calls.

    ``status`` is the UN authorization status; a denied center falls back to
    the deprecated NSUserNotification, and no center at all stays silent.
    """
    if center is not None and status != "denied":
        return "un"
    if legacy_center is not None:
        return "legacy"
    return "silent"


class _NotificationDelegate(A.NSObject, **_DELEGATE_CLASS_KWARGS):
    """Routes notification clicks back to the owner on the main thread."""

    def initWithOwner_(self, owner):
        self = objc.super(_NotificationDelegate, self).init()
        if self is None:
            return None
        self._owner = owner
        return self

    # UNUserNotificationCenterDelegate
    def userNotificationCenter_didReceiveNotificationResponse_withCompletionHandler_(
        self, center, response, handler
    ):
        owner = getattr(self, "_owner", None)
        if owner is not None:
            if owner.on_response is not None:
                owner.on_response()
            owner._click_on_main_thread()
        handler()

    def userNotificationCenter_willPresentNotification_withCompletionHandler_(
        self, center, notification, handler
    ):
        import UserNotifications as UN

        owner = getattr(self, "_owner", None)
        if owner is not None and owner.on_present is not None:
            owner.on_present()
        handler(UN.UNNotificationPresentationOptionBanner | UN.UNNotificationPresentationOptionSound)

    # NSUserNotificationCenterDelegate (legacy fallback)
    def userNotificationCenter_didActivateNotification_(self, center, notification):
        owner = getattr(self, "_owner", None)
        if owner is not None:
            owner._click_on_main_thread()


class MacNotifier:
    """Implements the monitor's notifier protocol for macOS."""

    #: Alerts held while authorization is undetermined. Bounded and deduped
    #: by (category, kind): the newest observation per window is the one worth
    #: delivering once the user answers.
    _PENDING_LIMIT = 8

    def __init__(self, on_click=None, *, center=None, legacy_center=None, on_status_change=None):
        self.on_click = on_click
        self.on_status_change = on_status_change
        # Diagnostic hooks (notify probe): system-level present/response
        # callbacks, independent of the main-thread click dispatch.
        self.on_present = None
        self.on_response = None
        self._center = None
        self._legacy_center = None
        self._status = "unavailable"
        self.authorization_error: str | None = None
        # Set when the deprecated NSUserNotification API turns out to be gone
        # (removed by a future macOS): decisions stop attempting the dead path
        # and the settings window says alerts may not be deliverable.
        self.legacy_dead = False
        # notify() runs on the monitor thread; the authorization callback
        # lands on a background queue. Both touch the pending queue.
        self._pending: list[AlertEvent] = []
        self._pending_lock = threading.Lock()
        self._auth_in_flight = False
        self._delegate = _NotificationDelegate.alloc().initWithOwner_(self)
        if center is not None:
            # Test injection: skip bundle discovery and use the given centers.
            import UserNotifications as UN

            self._UN = UN
            self._center = center
            self._legacy_center = legacy_center
            self._status = "not_determined"
            set_delegate = getattr(center, "setDelegate_", None)
            if callable(set_delegate):
                set_delegate(self._delegate)
            self._refresh_status()
            return
        bundle = F.NSBundle.mainBundle()
        if not un_available(bundle.bundleIdentifier(), bundle.bundlePath()):
            logger.info("Notifications unavailable outside an app bundle")
            return
        try:
            import UserNotifications as UN

            self._UN = UN
            self._center = UN.UNUserNotificationCenter.currentNotificationCenter()
            self._center.setDelegate_(self._delegate)
            # Assume undetermined until the async query answers so an early
            # alert holds and requests authorization instead of bypassing it.
            self._status = "not_determined"
            self._refresh_status()
        except Exception:
            logger.exception("UserNotifications unavailable; trying legacy path")
            self._center = None
            self._status = "unavailable"
        if self._center is None:
            try:
                self._legacy_center = A.NSUserNotificationCenter.defaultUserNotificationCenter()
                self._legacy_center.setDelegate_(self._delegate)
                self._status = "legacy"
            except Exception:
                logger.exception("Legacy notifications unavailable too")
                self._legacy_center = None

    def _set_status(self, new_status: str) -> None:
        old_status = self._status
        self._status = new_status
        if (
            new_status != old_status
            and self.on_status_change is not None
            and not getattr(self, "_closed", False)
        ):
            callback = self.on_status_change
            F.NSOperationQueue.mainQueue().addOperationWithBlock_(
                lambda: None if getattr(self, "_closed", False) else callback(new_status)
            )

    def _refresh_status(self) -> None:
        if self._center is None:
            return

        def handler(settings):
            self._set_status({
                self._UN.UNAuthorizationStatusAuthorized: "authorized",
                self._UN.UNAuthorizationStatusDenied: "denied",
                self._UN.UNAuthorizationStatusNotDetermined: "not_determined",
            }.get(settings.authorizationStatus(), "not_determined"))

        self._center.getNotificationSettingsWithCompletionHandler_(handler)

    def authorization_status(self) -> str:
        """authorized / denied / not_determined / legacy / unavailable."""
        return self._status

    def request_authorization(self) -> None:
        if self._center is None:
            return
        with self._pending_lock:
            if self._auth_in_flight:
                return
            self._auth_in_flight = True

        def handler(granted, error):
            with self._pending_lock:
                self._auth_in_flight = False
            self._set_status("authorized" if granted else "denied")
            if error is not None:
                # Surfaced by the notify probe; a denied-with-error request is
                # a system policy answer, not a user decision.
                self.authorization_error = str(error)
                logger.warning("Notification authorization error: %s", error)
            # Alerts held while the prompt was up are delivered now that the
            # answer is in -- granting must not silently consume them.
            self._flush_pending(granted)

        try:
            self._center.requestAuthorizationWithOptions_completionHandler_(
                self._UN.UNAuthorizationOptionAlert | self._UN.UNAuthorizationOptionSound,
                handler,
            )
        except Exception:
            with self._pending_lock:
                self._auth_in_flight = False
            logger.exception("Could not request notification authorization")

    def _click_on_main_thread(self) -> None:
        if self.on_click is None or getattr(self, "_closed", False):
            return
        callback = self.on_click
        F.NSOperationQueue.mainQueue().addOperationWithBlock_(
            lambda: None if getattr(self, "_closed", False) else callback()
        )

    def close(self) -> None:
        """Break delegate retain cycle and suppress queued main-queue callbacks."""
        self._closed = True
        self.on_click = None
        self.on_status_change = None
        delegate = getattr(self, "_delegate", None)
        if delegate is not None:
            delegate._owner = None
        for center in (self._center, self._legacy_center):
            if center is not None:
                set_delegate = getattr(center, "setDelegate_", None)
                if callable(set_delegate):
                    try:
                        set_delegate(None)
                    except Exception:
                        # Teardown best-effort clearing notification center delegate.
                        pass
        self._delegate = None

    def _enqueue_pending(self, event: AlertEvent | AgentNotificationEvent) -> None:
        key = self._event_dedupe_key(event)
        with self._pending_lock:
            self._pending = [
                item for item in self._pending
                if self._event_dedupe_key(item) != key
            ]
            self._pending.append(event)
            if len(self._pending) > self._PENDING_LIMIT:
                self._pending = self._pending[-self._PENDING_LIMIT:]

    @staticmethod
    def _event_dedupe_key(
        event: AlertEvent | AgentNotificationEvent | MeteredAlertEvent,
    ) -> tuple[object, ...]:
        if isinstance(event, AgentNotificationEvent):
            return (event.category, event.agent_id, event.is_subagent, event.session_key)
        if isinstance(event, MeteredAlertEvent):
            return (event.category, event.account_id)
        return (event.category, event.kind, event.target_id or event.provider)

    @staticmethod
    def _event_copy(
        event: AlertEvent | AgentNotificationEvent | MeteredAlertEvent,
    ) -> tuple[str, str]:
        if isinstance(event, AgentNotificationEvent):
            return agent_notification_copy(event)
        if isinstance(event, MeteredAlertEvent):
            return metered_alert_notification(event)
        return alert_notification(event, provider_label(event.provider))

    @staticmethod
    def _event_request_id(
        event: AlertEvent | AgentNotificationEvent | MeteredAlertEvent,
    ) -> str:
        if isinstance(event, AgentNotificationEvent):
            return f"{event.category}-{event.agent_id}-{time.time_ns()}"
        if isinstance(event, MeteredAlertEvent):
            return f"{event.category}-{event.account_id}-{time.time_ns()}"
        return f"{event.category}-{event.kind}-{time.time_ns()}"

    def _flush_pending(self, granted: bool) -> None:
        with self._pending_lock:
            pending, self._pending = self._pending, []
        if not pending:
            return
        if granted:
            for event in pending:
                self._deliver_un(event)
        elif self.legacy_dead:
            logger.warning(
                "Dropping %d pending alert(s): notifications denied and the legacy path is dead",
                len(pending),
            )
        else:
            # Denied: the legacy path may still show the alert (it needs no
            # UN authorization). If it is gone too, _deliver_legacy logs.
            for event in pending:
                self._deliver_legacy(event)

    def notify(self, event: AlertEvent) -> None:
        self._dispatch_notification(event)

    def notify_agent(self, event: AgentNotificationEvent) -> None:
        self._dispatch_notification(event)

    def notify_metered(self, event: MeteredAlertEvent) -> None:
        self._dispatch_notification(event)

    def _dispatch_notification(
        self, event: AlertEvent | AgentNotificationEvent | MeteredAlertEvent
    ) -> None:
        self._refresh_status()
        legacy = None if self.legacy_dead else self._legacy_center
        path = delivery_path(self._center, legacy, self._status)
        if path == "un":
            if self._status == "not_determined":
                # Hold the alert and ask. Dropping it here used to lose the
                # crossing forever: the monitor arms once per crossing and
                # never re-sends, so the pending queue delivers it as soon as
                # the authorization answer lands.
                self._enqueue_pending(event)
                self.request_authorization()
                return
            self._deliver_un(event)
            return
        if path == "legacy":
            self._deliver_legacy(event)
            return
        if self._center is not None and self._status == "denied" and not self.legacy_dead:
            # UN is denied but the legacy center has not been created yet
            # (bundle path): delivery_path says "silent", yet legacy needs no
            # UN authorization and is created lazily -- try it before giving up.
            self._deliver_legacy(event)
            return
        logger.info("Notification suppressed (no delivery path): %s", event.category)

    def _deliver_un(self, event: AlertEvent | AgentNotificationEvent) -> None:
        title, body = self._event_copy(event)
        try:
            content = self._UN.UNMutableNotificationContent.alloc().init()
            content.setTitle_(title)
            content.setBody_(body)
            content.setSound_(self._UN.UNNotificationSound.defaultSound())
            if event.category in (
                "low_quota",
                "low_balance",
                "daily_budget_100",
                "monthly_budget_100",
                "spend_spike",
                "agent_waiting_approval",
            ):
                # Running out of quota mid-session is time-sensitive: under
                # Focus/DND a default-level alert is silently stored (seen
                # in unc:dnd logs as "not intelligentlyBrokethrough"), which
                # defeats the point of the alert. Time-sensitive breaks
                # through when the user allows it (default on).
                content.setInterruptionLevel_(
                    self._UN.UNNotificationInterruptionLevelTimeSensitive
                )
            # Unique identifier per delivery: re-adding a delivered
            # identifier is treated by UNC as a silent update (observed:
            # canDisplayWhileCenterIsClosed=false, no banner), which would
            # swallow exactly the alerts this feature exists for. Alerts
            # are rare events; keeping each in history is the right trade.
            request = self._UN.UNNotificationRequest.requestWithIdentifier_content_trigger_(
                self._event_request_id(event), content, None,
            )

            def delivered(error):
                if error is None:
                    return
                logger.warning("Notification delivery error: %s", error)
                # The cached status can be one refresh behind (the user just
                # denied in System Settings): re-check for the next decision
                # and try the legacy path once so this alert is not lost.
                self._refresh_status()
                self._deliver_legacy(event)

            self._center.addNotificationRequest_withCompletionHandler_(request, delivered)
        except Exception:
            logger.exception("Could not deliver UN notification")
            self._deliver_legacy(event)

    def _deliver_legacy(self, event: AlertEvent | AgentNotificationEvent) -> None:
        if getattr(self, "_closed", False):
            return
        title, body = self._event_copy(event)

        def deliver():
            if getattr(self, "_closed", False):
                return
            try:
                center = self._legacy_center
                if center is None:
                    # Lazily available even in a bundle where UN was the
                    # primary path: a denied/errored UN delivery still has a
                    # chance here. Created on the main thread like delivery.
                    center = A.NSUserNotificationCenter.defaultUserNotificationCenter()
                    center.setDelegate_(self._delegate)
                    self._legacy_center = center
                note = A.NSUserNotification.alloc().init()
                note.setTitle_(title)
                note.setInformativeText_(body)
                center.deliverNotification_(note)
            except AttributeError:
                # The API itself is gone (NSUserNotification, deprecated since
                # 11.0, removed by a future macOS): mark the path dead instead
                # of retrying a missing symbol on every alert.
                self.legacy_dead = True
                logger.warning("Legacy notification API unavailable; path marked dead")
            except Exception:
                logger.exception("Could not deliver legacy notification")

        F.NSOperationQueue.mainQueue().addOperationWithBlock_(deliver)