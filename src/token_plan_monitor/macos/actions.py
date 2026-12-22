"""Objective-C delegate and action target for the macOS AppKit shell."""
from __future__ import annotations

import logging

import AppKit as A
import Foundation as F

from .widgets import status_tone_role

logger = logging.getLogger(__name__)


class Actions(F.NSObject):
    def statusClick_(self, sender):
        event = A.NSApplication.sharedApplication().currentEvent()
        if event is not None and (
            event.type() == A.NSEventTypeRightMouseUp
            or event.modifierFlags() & A.NSEventModifierFlagControl
        ):
            A.NSMenu.popUpContextMenu_withEvent_forView_(
                self.owner.make_menu(), event, self.owner.status_item.button()
            )
        else:
            self.owner.details_ctrl.show_details()

    def menuAction_(self, sender):
        command = sender.representedObject() if isinstance(sender, A.NSMenuItem) else sender.identifier()
        self.owner._last_action_sender = sender
        self.owner.command(str(command))

    def selectPlanTarget_(self, sender):
        target_id = sender.representedObject() if isinstance(sender, A.NSMenuItem) else sender.identifier()
        if target_id:
            self.owner.select_plan_target(str(target_id))

    def prevPlan_(self, sender):
        self.owner.cycle_plan_target(-1)

    def nextPlan_(self, sender):
        self.owner.cycle_plan_target(1)

    def toggleCardPlanMode_(self, sender):
        self.owner.toggle_card_plan_mode()

    def toggleCardMeteredMode_(self, sender):
        self.owner.toggle_card_metered_mode()

    def planSegmentChanged_(self, sender):
        self.owner.details_ctrl.handle_details_plan_switcher(sender)

    def windowWillStartLiveResize_(self, notification):
        self.owner._live_resizing = True

    def windowDidEndLiveResize_(self, notification):
        self.owner._live_resizing = False
        self.windowDidResize_(notification)
        if hasattr(self.owner, "save_window_geometry"):
            self.owner.save_window_geometry(notification.object())

    def windowDidResize_(self, notification):
        live = getattr(self.owner, "_live_resizing", False)
        if notification.object() == self.owner.details:
            self.owner.details_ctrl.layout_details()
            if not live:
                self.owner.details_ctrl.render_details_document()
        elif notification.object() == getattr(self.owner, "settings", None):
            self.owner.settings_ctrl.layout_settings()
        elif notification.object() == getattr(self.owner, "history", None):
            if not live and hasattr(self.owner, "history_ctrl"):
                self.owner.history_ctrl.handle_history_resize()
            else:
                self.owner.history_ctrl.layout_history()
        elif notification.object() == getattr(self.owner, "token_stats_window", None):
            try:
                self.owner.token_stats_ctrl.layout_token_stats(rebuild_charts=not live)
            except TypeError:
                self.owner.token_stats_ctrl.layout_token_stats()

    def tick_(self, timer):
        steps = (
            ("drain_events", self.owner.drain_events),
            ("refresh_display_clock", self.owner.refresh_display_clock),
            ("poll_island_hover_state", getattr(getattr(self.owner, "island_ctrl", None), "poll_island_hover_state", None)),
            ("flush_settings_rebuild", self.owner.settings_ctrl.flush_settings_rebuild),
            ("drain_model_catalog", self.owner.claude_ctrl.drain_model_catalog),
            ("drain_codex_model_catalog", self.owner.codex_ctrl.drain_codex_model_catalog),
            ("drain_hookup_model_catalog", self.owner.hookup_ctrl.drain_model_catalog),
            ("drain_metered_test", self.owner.metered_settings_ctrl.drain_metered_test),
            ("drain_plan_test", self.owner.settings_ctrl.drain_plan_test),
        )
        for name, fn in steps:
            if not callable(fn):
                continue
            try:
                fn()
            except Exception:
                logger.exception("tick step %s failed", name)

    def activeSpaceChanged_(self, notification):
        if hasattr(self.owner, "island_ctrl"):
            self.owner.island_ctrl.on_island_space_changed()

    def wake_(self, notification):
        self.owner.monitor.refresh_if_due()
        if hasattr(self.owner, "metered_monitor") and self.owner.metered_monitor is not None:
            self.owner.metered_monitor.refresh_if_due()
        self.owner.card_ctrl.position_card()
        self.owner.island_ctrl.render_agent_island(animate=False, redock=True, reposition=True)

    def screenChanged_(self, notification):
        self.owner.card_ctrl.position_card()
        self.owner.island_ctrl.render_agent_island(animate=False, redock=True, reposition=True)

    def accessibilityChanged_(self, notification):
        self.owner.card_ctrl.apply_materials()
        self.owner.island_ctrl.apply_island_materials()
        if self.owner.card is not None and self.owner.card.isVisible():
            self.owner.card_ctrl.render_card()
        if self.owner.details is not None and self.owner.details.isVisible():
            _, tone_role = status_tone_role(self.owner.state, self.owner.display)
            if hasattr(self.owner, "header_status_pill"):
                self.owner.header_status_pill.set_pulsing(tone_role in ("info", "subagent", "warning"))
            for pill in getattr(self.owner, "_details_document_pills", ()):
                pill.set_pulsing(getattr(pill, "_tone", None) in ("info", "subagent", "warning"))
            for ind in getattr(self.owner, "_details_agent_indicators", ()):
                ind.set_phase(
                    getattr(ind, "_phase", "none"),
                    visible=True,
                    animate=False,
                    is_subagent=getattr(ind, "_is_subagent", False),
                )
        ts_win = getattr(self.owner, "token_stats_window", None)
        if ts_win is not None and ts_win.isVisible() and hasattr(self.owner, "token_stats_ctrl"):
            self.owner.token_stats_ctrl.sync_accessibility_animations()
        self.owner.island_ctrl.render_agent_island(animate=False)

    def focusChanged_(self, notification):
        if self.owner.settings is not None and self.owner.settings.isVisible():
            self.owner.settings_ctrl.refresh_field_focus()
            from .hookup_source_bar import sync_mimo_reuse_for_current_url
            sync_mimo_reuse_for_current_url(self.owner)

    def controlTextDidChange_(self, notification):
        if self.owner.settings is not None and self.owner.settings.isVisible():
            from .hookup_source_bar import sync_mimo_reuse_for_current_url
            sync_mimo_reuse_for_current_url(self.owner)

    def themeChanged_(self, notification):
        self.owner.card_ctrl.apply_materials()
        self.owner.island_ctrl.apply_island_materials()

    def applicationShouldTerminateAfterLastWindowClosed_(self, application):
        return False

    def applicationShouldHandleReopen_hasVisibleWindows_(self, application, visible):
        self.owner.details_ctrl.show_details()
        return True

    def applicationWillTerminate_(self, notification):
        self.owner.shutdown()

    def windowShouldClose_(self, window):
        if hasattr(self.owner, "save_window_geometry"):
            self.owner.save_window_geometry(window)
        if window == self.owner.settings:
            self.owner.settings_ctrl.close_settings()
        else:
            if window == self.owner.details:
                if hasattr(self.owner, "header_status_pill"):
                    self.owner.header_status_pill.set_pulsing(False)
                if hasattr(self.owner, "details_ctrl"):
                    self.owner.details_ctrl.stop_details_pills()
                if hasattr(self.owner, "agent_details_ctrl"):
                    self.owner.agent_details_ctrl.stop_details_agent_animations()
                self.owner._details_doc_sig = None
            elif window == getattr(self.owner, "token_stats_window", None):
                if hasattr(self.owner, "token_stats_ctrl"):
                    self.owner.token_stats_ctrl.stop_token_stats_animations()
            window.orderOut_(None)
        return False
