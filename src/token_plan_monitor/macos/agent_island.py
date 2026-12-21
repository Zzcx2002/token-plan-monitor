"""True hardware-notch-integrated Dynamic Island controller for macOS AppKit.

- Anchors at ``NSStatusWindowLevel + 3`` directly onto the top screen bezel
  (hardware notch on MacBooks, top bezel center on external displays).
- Uses a fixed transparent overscan NSPanel with dynamic ``ignoresMouseEvents``
  click-through outside the active island silhouette.
- Renders a pitch-black ``#000000`` shell with concave top ears via 4
  ``CAShapeLayer``s (zero ``drawRect_`` / zero ``NSBezierPath``) and morphs
  interruptibly with ``CASpringAnimation(keyPath="path")``.
- Retracts into the notch when idle and wakes on 180ms hover; hides cleanly
  in native and borderless fullscreen spaces when enabled.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime

import AppKit as A
import Foundation as F
from objc import super

import token_plan_monitor.macos.agent_island_geometry as _geom
import token_plan_monitor.macos.agent_island_header as _hdr
import token_plan_monitor.macos.agent_island_hover as _hov

from ..agent.presentation import (
    agent_accessibility_summary,
    format_elapsed,
    island_headline_info,
)
from . import agent_island_tokens as IT
from . import motion as M
from . import theme as T
from .agent_island_geometry import _fallback_screen_metrics as _fallback_screen_metrics
from .agent_island_header import _FOOTER_HEIGHT, _WHITE_TEXT
from .agent_island_hover import (
    ISLAND_HOVER_WAKE_SEC as ISLAND_HOVER_WAKE_SEC,
)
from .agent_island_hover import (
    ISLAND_LEAVE_GRACE_SEC as ISLAND_LEAVE_GRACE_SEC,
)
from .agent_island_hover import (
    _int_flag,
)
from .agent_island_notch import (
    CANVAS_MIN_HEIGHT,
    CANVAS_PAD_X,
    ISLAND_EXPANDED_MAX_WIDTH,
    ISLAND_WINDOW_LEVEL_OFFSET,
    NotchScreenMetrics,
)
from .agent_island_rows import AgentIslandRowsMixin
from .agent_island_view import AgentIslandPanel, AgentIslandPillButton, AgentIslandView
from .agent_widgets import PhaseIndicatorView, SubagentBadgeView
from .brand_icons import BrandIconView
from .controller_base import UiController
from .widgets import SECONDARY, FlippedView, rect, text_label

ISLAND_MAX_ROWS = 6
_BRAND_ICON_RESERVE_PT = 17.0
_log = logging.getLogger(__name__)


class _IslandActionTarget(F.NSObject):
    """Lightweight target handling island-only buttons without modifying global command maps."""

    def init(self):
        self = super().init()
        if self is None:
            return None
        self._controller = None
        return self

    def openAgentSettings_(self, _sender):
        ctrl = getattr(self, "_controller", None)
        if ctrl is not None:
            ctrl.open_agent_settings_from_island()


class AgentIslandController(UiController, AgentIslandRowsMixin):
    """Lifecycle, notch geometry, hover-wake, and state transitions for macOS Dynamic Island."""

    def create_agent_island(self):
        self._ui._island_state = "hidden"
        self._ui._island_expanded = False
        self._ui._island_pinned = False
        self._ui._island_dormant_woken = False
        self._ui._island_hovered = False
        self._ui._island_menu_open = False
        self._ui._island_dragging = False
        self._ui._island_snap_engaged = False
        self._ui._island_snap_eval = None
        self._ui._island_hover_timer = None
        self._ui._island_leave_timer = None
        self._ui._island_retract_timer = None
        self._ui._island_space_timer = None
        self._ui._island_retract_token = 0
        self._ui._island_applied_behavior = None
        self._ui._island_rows_views = []
        self._ui._island_row_indicators = []
        self._ui._island_row_elapsed_labels = []
        self._ui._island_known_sub_keys = set()
        self._ui._last_island_subagent_count = 0
        self._ui._island_layout_plan = None
        self._ui._island_metrics_cache = None
        self._ui._island_fs_cache = None
        self._ui._island_global_monitor = None
        self._ui._island_local_monitor = None

        init_w = ISLAND_EXPANDED_MAX_WIDTH + 2.0 * CANVAS_PAD_X
        init_h = CANVAS_MIN_HEIGHT
        self._ui.agent_island = AgentIslandPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0.0, 0.0, init_w, init_h),
            A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel,
            A.NSBackingStoreBuffered,
            False,
        )
        self._ui.agent_island.setReleasedWhenClosed_(False)
        self._ui.agent_island.setOpaque_(False)
        self._ui.agent_island.setBackgroundColor_(A.NSColor.clearColor())
        self._ui.agent_island.setHasShadow_(False)
        self._ui.agent_island.setHidesOnDeactivate_(False)
        if hasattr(self._ui.agent_island, "setCanHide_"):
            self._ui.agent_island.setCanHide_(False)
        self._ui.agent_island.setIgnoresMouseEvents_(True)
        status_lvl = int(getattr(A, "NSStatusWindowLevel", 25))
        self._ui.agent_island.setLevel_(status_lvl + ISLAND_WINDOW_LEVEL_OFFSET)
        if hasattr(self._ui.agent_island, "setAppearance_") and hasattr(A, "NSAppearanceNameDarkAqua"):
            dark = A.NSAppearance.appearanceNamed_(A.NSAppearanceNameDarkAqua)
            if dark is not None:
                self._ui.agent_island.setAppearance_(dark)
        self._sync_island_collection_behavior()

        self._ui.island_view = AgentIslandView.alloc().initWithFrame_(rect(0.0, 0.0, init_w, init_h))
        self._ui.island_view.owner = getattr(self, "_ui", self)
        self._ui.agent_island.setContentView_(self._ui.island_view)
        self._ui.island_content_view = self._ui.island_view.content_view

        cv = self._ui.island_content_view
        self._ui.island_indicator = PhaseIndicatorView.alloc().initWithFrame_(rect(10, 9, 14, 14))
        cv.addSubview_(self._ui.island_indicator)
        self._ui.island_brand_icon = BrandIconView.alloc().initWithFrame_(rect(27, 9.5, 13, 13))
        self._ui.island_brand_icon.setHidden_(True)
        cv.addSubview_(self._ui.island_brand_icon)

        self._ui.island_headline = text_label(
            cv, "", 29, 7, 130, size=12, bold=True, color=_WHITE_TEXT,
        )
        self._ui.island_headline.setMaximumNumberOfLines_(1)
        self._ui.island_headline.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        self._ui.island_subagent_badge = SubagentBadgeView.alloc().initWithFrame_(rect(0, 7, 34, 18))
        self._ui.island_subagent_badge.setHidden_(True)
        cv.addSubview_(self._ui.island_subagent_badge)

        self._ui.island_overflow = T.surface(
            cv, 160, 7, 26, 18, fill="slot", corner="pill", border="hairline", border_width=0.5, behind=False,
        )
        self._ui.island_overflow.setHidden_(True)
        self._ui.island_overflow_label = text_label(
            self._ui.island_overflow, "", 6, 1, 18, size=10.5, bold=True, color=SECONDARY, numeric=True,
        )

        self._ui.island_elapsed = text_label(
            cv, "", 190, 8, 44, size=11, color=SECONDARY, numeric=True,
        )
        self._ui.island_elapsed.setAlignment_(A.NSTextAlignmentRight)

        self._ui.island_pin_icon = A.NSImageView.alloc().initWithFrame_(rect(0, 0, 11, 11))
        self._ui.island_pin_icon.setImageScaling_(A.NSImageScaleProportionallyDown)
        pin_img = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("pin.fill", "已固定")
        if pin_img is not None:
            cfg = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(9.5, A.NSFontWeightSemibold)
            self._ui.island_pin_icon.setImage_(pin_img.imageWithSymbolConfiguration_(cfg))
        self._ui.island_pin_icon.setContentTintColor_(T.tone("info"))
        self._ui.island_pin_icon.setHidden_(True)
        self._ui.island_pin_icon.setAccessibilityElement_(False)
        cv.addSubview_(self._ui.island_pin_icon)

        self._ui.island_rows_container = FlippedView.alloc().initWithFrame_(rect(12, 34, 320, 10))
        self._ui.island_rows_container.setHidden_(True)
        cv.addSubview_(self._ui.island_rows_container)

        self._ui._island_action_target = _IslandActionTarget.alloc().init()
        self._ui._island_action_target._controller = self

        self._ui.island_details_btn = AgentIslandPillButton.alloc().initWithFrame_(rect(12, 0, 84, 22))
        self._ui.island_details_btn.setTitle_("打开详情")
        self._ui.island_details_btn.setTarget_(self._ui.actions)
        self._ui.island_details_btn.setAction_("menuAction:")
        self._ui.island_details_btn.setIdentifier_("island-open-details")

        self._ui.island_settings_btn = AgentIslandPillButton.alloc().initWithFrame_(rect(0, 0, 74, 22))
        self._ui.island_settings_btn.setTitle_("配置…")
        self._ui.island_settings_btn.setTarget_(self._ui._island_action_target)
        self._ui.island_settings_btn.setAction_("openAgentSettings:")
        self._ui.island_settings_btn.setIdentifier_("island-open-agent-settings")

        for btn in (self._ui.island_details_btn, self._ui.island_settings_btn):
            btn.setFont_(T.sized_font(11, "medium"))
            btn.setHidden_(True)
            cv.addSubview_(btn)

        IT.ensure_token_views(self._ui)
        self._install_island_mouse_monitors()
        self.apply_island_materials()
        self.sync_agent_island_visibility(animate=False)

    def _sync_island_collection_behavior(self) -> None:
        panel = getattr(self._ui, "agent_island", None)
        if panel is None or not hasattr(panel, "setCollectionBehavior_"):
            return
        prefs = getattr(self._ui, "agent_preferences", None)
        follow_space = bool(getattr(prefs, "island_follow_active_space", True))
        hide_fs = bool(getattr(prefs, "island_hide_in_fullscreen", False))
        beh = (
            _int_flag(A, "NSWindowCollectionBehaviorStationary")
            | _int_flag(A, "NSWindowCollectionBehaviorIgnoresCycle")
        )
        if follow_space:
            beh |= _int_flag(A, "NSWindowCollectionBehaviorCanJoinAllSpaces")
        if hide_fs:
            beh |= _int_flag(A, "NSWindowCollectionBehaviorFullScreenNone")
        else:
            beh |= _int_flag(A, "NSWindowCollectionBehaviorFullScreenAuxiliary")
        if getattr(self._ui, "_island_applied_behavior", None) == beh:
            return
        self._ui._island_applied_behavior = beh
        on_active = (not hasattr(panel, "isOnActiveSpace")) or bool(panel.isOnActiveSpace())
        if panel.isVisible() and (follow_space or on_active):
            panel.orderOut_(None)
            panel.setCollectionBehavior_(beh)
            panel.orderFrontRegardless()
        else:
            panel.setCollectionBehavior_(beh)

    def apply_island_materials(self):
        panel = getattr(self._ui, "agent_island", None)
        view = getattr(self._ui, "island_view", None)
        if panel is None or view is None:
            return
        if hasattr(panel, "setAppearance_") and hasattr(A, "NSAppearanceNameDarkAqua"):
            dark = A.NSAppearance.appearanceNamed_(A.NSAppearanceNameDarkAqua)
            if dark is not None:
                panel.setAppearance_(dark)
        plan = getattr(self._ui, "_island_layout_plan", None)
        if plan is not None and hasattr(view, "apply_notch_shape"):
            ws = A.NSWorkspace.sharedWorkspace()
            contrast = bool(
                hasattr(ws, "accessibilityDisplayShouldIncreaseContrast")
                and ws.accessibilityDisplayShouldIncreaseContrast()
            )
            view.apply_notch_shape(plan.shape, animate=False, contrast_boost=contrast)

    def _all_screen_metrics(self) -> list[NotchScreenMetrics]:
        return _geom.all_screen_metrics()

    def _primary_screen_height(self) -> float:
        return _geom.primary_screen_height(self)

    def _floating_pos_pref(self) -> tuple[int | None, int | None] | None:
        return _geom.floating_pos_pref(self._ui)

    def _screen_metrics_for_point(self, ax: float, ay: float) -> tuple[NotchScreenMetrics, bool]:
        return _geom.screen_metrics_for_point(self, ax, ay)

    def _save_island_prefs(self, prefs) -> None:
        _geom.save_island_prefs(self._ui, prefs)

    def _current_island_screen_metrics(self, *, refresh: bool = False) -> NotchScreenMetrics:
        return _geom.current_island_screen_metrics(self, refresh=refresh)

    def _island_screen_menu_entries(self) -> list[tuple[str, str, bool]]:
        return _geom.island_screen_menu_entries(self)

    def _island_sessions(self):
        return _geom.island_sessions(self._ui)

    def _is_island_fullscreen_blocked(self, metrics: NotchScreenMetrics | None = None, *, force: bool = False) -> bool:
        return _geom.is_island_fullscreen_blocked(self, metrics, force=force)

    def _desired_island_state(self, sessions, *, force_fs: bool = False) -> str:
        return _geom.desired_island_state(self, sessions, force_fs=force_fs)

    def _compute_island_geometry(self, sessions, *, summary=None, now=None):
        return _geom.compute_island_geometry(self, sessions, summary=summary, now=now)

    def _clear_island_rows(self):
        _hdr.clear_island_rows(self._ui)

    def _fallback_plan(self, width: float, height: float):
        return _geom.fallback_plan(self, width, height)

    @staticmethod
    def _semantic_island_colors(info, *, has_sessions: bool):
        return _hdr._semantic_island_colors(info, has_sessions=has_sessions)

    def _layout_island_header(self, width: float, info, *, visible: bool, summary=None, has_sessions: bool = True):
        _hdr._layout_island_header(self, width, info, visible=visible, summary=summary, has_sessions=has_sessions)

    def _layout_island_contents(self, width: float, height: float, sessions, *, visible: bool | None = None, summary=None, now=None):
        _hdr._layout_island_contents(self, width, height, sessions, visible=visible, summary=summary, now=now)

    def _sync_overscan_panel_frame(self, canvas_frame: tuple[float, float, float, float]) -> None:
        _geom.sync_overscan_panel_frame(self._ui, canvas_frame)

    def _position_agent_island(self, width: float, height: float, *, animate: bool = False, redock: bool = False):
        _geom.position_agent_island(self, width, height, animate=animate, redock=redock)

    def render_agent_island(self, *, animate: bool = True, redock: bool = False, reposition: bool = False):
        if not hasattr(self._ui, "agent_island") or self._ui.agent_island is None:
            return
        if redock:
            self._ui._island_layout_plan = None
            self._ui._island_metrics_cache = None
        self._sync_island_collection_behavior()
        sessions = self._island_sessions()
        if sessions:
            self._ui._island_dormant_woken = False

        desired = self._desired_island_state(sessions, force_fs=True)
        if desired in ("hidden", "dormant"):
            self._ui._island_render_sig = None
            self._ui._island_rows_sig = None
            self._ui._island_token_sig = None
            self._ui._island_token_live = False
            self._ui._island_expanded = False
            self._ui._island_pinned = False
            self._ui._island_dormant_woken = False
            self.sync_agent_island_visibility(animate=animate)
            return

        was_visible = self._ui.agent_island.isVisible()
        now_utc = datetime.now(UTC)
        local_date = datetime.now().date()
        summary = IT.current_island_token_summary(self._ui, now=now_utc)
        try:
            width, height = self._compute_island_geometry(sessions, summary=summary, now=now_utc)
        except TypeError:
            width, height = self._compute_island_geometry(sessions)
        tok_sig = IT.token_signature(self._ui, summary=summary)
        sessions_sig = tuple(
            (s.session_key, s.agent_id, s.label, s.phase, s.detail,
             getattr(s, "is_subagent", False), getattr(s, "subagent_type", ""),
             getattr(s, "parent_session_id", None), getattr(s, "subagent_id", None),
             getattr(s, "source", ""), getattr(s, "host_app", ""), getattr(s, "workspace_label", ""),
             getattr(s, "started_at", None))
            for s in sessions
        )
        prefs = self._ui.agent_preferences
        plan = getattr(self._ui, "_island_layout_plan", None)
        plan_key = (plan.state, plan.has_notch, plan.canvas_frame) if plan is not None else None
        rows_sig = (
            was_visible,
            bool(self._ui._island_expanded),
            bool(getattr(self._ui, "_island_pinned", False)),
            bool(getattr(self._ui, "_island_dormant_woken", False)),
            bool(prefs.island_show_idle),
            getattr(prefs, "island_display", None),
            getattr(prefs, "island_x", None),
            getattr(prefs, "island_y", None),
            bool(getattr(prefs, "island_follow_active_space", True)),
            bool(getattr(prefs, "island_hide_in_fullscreen", False)),
            getattr(self._ui, "theme_mode", None),
            M.prefers_reduced_motion(),
            round(width, 1),
            round(height, 1),
            plan_key,
            sessions_sig,
            local_date,
        )
        sig = (*rows_sig, tok_sig)
        m_state = getattr(self._ui, "metered_state", None)
        m_rev = getattr(m_state, "revision", None)
        rt = getattr(self._ui, "runtime", None)
        sess_start = getattr(rt, "session_started_at", None) if rt is not None else None
        is_tok_live = bool(summary.is_live or summary.recent_delta > 0)
        if not redock and getattr(self._ui, "_island_render_sig", None) == sig:
            if reposition and was_visible:
                self._position_agent_island(width, height, animate=animate, redock=redock)
            self.refresh_agent_island_clock()
            return

        only_tokens_changed = (
            not redock
            and was_visible
            and getattr(self._ui, "_island_rows_sig", None) == rows_sig
        )
        self._ui._island_render_sig = sig
        self._ui._island_rows_sig = rows_sig
        self._ui._island_token_sig = tok_sig
        self._ui._island_token_live = is_tok_live
        self._ui._island_tok_clock_key = (m_rev, sess_start, local_date, is_tok_live)
        if only_tokens_changed:
            include_idle = prefs.island_show_idle
            info = island_headline_info(getattr(self._ui, "agent_snapshot", None), include_idle=include_idle, now=now_utc)
            self._layout_island_header(width, info, visible=True, summary=summary, has_sessions=bool(sessions))
            if self._ui._island_expanded:
                use_plan = plan or self._fallback_plan(width, height)
                IT.layout_token_section(
                    self._ui, use_plan.body_width, use_plan.top_offset + use_plan.body_height,
                    expanded=True, summary=summary, origin_x=use_plan.body_x, footer_height=_FOOTER_HEIGHT,
                )
        else:
            try:
                self._layout_island_contents(width, height, sessions, visible=True, summary=summary, now=now_utc)
            except TypeError:
                self._layout_island_contents(width, height, sessions, visible=True)
            self._ui.island_view.setAccessibilityLabel_(agent_accessibility_summary(self._ui.agent_snapshot))
            self.apply_island_materials()
        if was_visible:
            self._position_agent_island(width, height, animate=animate, redock=redock)
        try:
            self.sync_agent_island_visibility(
                animate=animate, geometry=(width, height), reassert_order=bool(redock or reposition),
            )
        except TypeError:
            self.sync_agent_island_visibility(animate=animate, geometry=(width, height))

    def refresh_agent_island_clock(self):
        panel = getattr(self._ui, "agent_island", None)
        if panel is None:
            return
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is not None and prefs.enabled and prefs.show_floating_island:
            state = getattr(self._ui, "_island_state", "hidden")
            blocked = self._is_island_fullscreen_blocked()
            if blocked and state in ("compact", "expanded"):
                self.render_agent_island(animate=False)
                return
            if not blocked and state == "hidden":
                self.render_agent_island(animate=False)
                return
        if not panel.isVisible():
            return
        sessions = self._island_sessions()
        if not sessions and not getattr(self._ui, "_island_dormant_woken", False):
            return
        now = datetime.now(UTC)
        local_date = datetime.now().date()
        m_state = getattr(self._ui, "metered_state", None)
        m_rev = getattr(m_state, "revision", None)
        rt = getattr(self._ui, "runtime", None)
        sess_start = getattr(rt, "session_started_at", None) if rt is not None else None
        was_tok_live = getattr(self._ui, "_island_token_live", False)
        tok_clock_key = (m_rev, sess_start, local_date, was_tok_live)
        if was_tok_live or tok_clock_key != getattr(self._ui, "_island_tok_clock_key", None):
            summary = IT.current_island_token_summary(self._ui, now=now)
            is_tok_live = bool(summary.is_live or summary.recent_delta > 0)
            self._ui._island_tok_clock_key = (m_rev, sess_start, local_date, is_tok_live)
            new_tok_sig = IT.token_signature(self._ui, summary=summary)
            if new_tok_sig != getattr(self._ui, "_island_token_sig", None) or is_tok_live != was_tok_live:
                self.render_agent_island(animate=False)
                return
        if not sessions:
            return
        info = island_headline_info(
            self._ui.agent_snapshot, include_idle=self._ui.agent_preferences.island_show_idle, now=now,
        )
        if info.elapsed:
            if self._ui.island_elapsed.isHidden():
                plan = getattr(self._ui, "_island_layout_plan", None)
                pw = float(plan.body_width) if plan is not None else 220.0
                summary = IT.current_island_token_summary(self._ui, now=now)
                self._layout_island_header(pw, info, visible=True, summary=summary, has_sessions=True)
            else:
                self._ui.island_elapsed.setStringValue_(info.elapsed)
        if getattr(self._ui, "_island_expanded", False):
            for lbl, prefix, started_at in getattr(self._ui, "_island_row_elapsed_labels", ()):
                if lbl.superview() is None:
                    continue
                text = format_elapsed(started_at, now)
                if text:
                    lbl.setStringValue_(f"{prefix} · {text}" if prefix else text)

    def _cancel_retract_timer(self) -> None:
        timer = getattr(self._ui, "_island_retract_timer", None)
        if timer is not None:
            timer.invalidate()
            self._ui._island_retract_timer = None

    def _cancel_space_timer(self) -> None:
        timer = getattr(self._ui, "_island_space_timer", None)
        if timer is not None:
            timer.invalidate()
            self._ui._island_space_timer = None

    def sync_agent_island_visibility(
        self,
        *,
        animate: bool = True,
        geometry: tuple[float, float] | None = None,
        reassert_order: bool = False,
    ):
        _hov.sync_agent_island_visibility(
            self, animate=animate, geometry=geometry, reassert_order=reassert_order,
        )

    def toggle_agent_island_expanded(
        self,
        expanded: bool | None = None,
        *,
        from_click: bool = False,
        dormant_wake: bool = False,
    ):
        _hov.toggle_agent_island_expanded(self, expanded, from_click=from_click, dormant_wake=dormant_wake)

    def _on_island_mouse_entered(self):
        _hov.on_island_mouse_entered(self)

    def _expand_if_still_hovered(self):
        _hov.expand_if_still_hovered(self)

    def _wake_dormant_if_still_hovered(self):
        _hov.wake_dormant_if_still_hovered(self)

    def _on_island_mouse_exited(self):
        _hov.on_island_mouse_exited(self)

    def _collapse_if_unpinned(self):
        _hov.collapse_if_unpinned(self)

    def _cancel_island_hover_timer(self):
        _hov.cancel_island_hover_timer(self._ui)

    def _install_island_mouse_monitors(self) -> None:
        _hov.install_island_mouse_monitors(self)

    def _remove_island_mouse_monitors(self) -> None:
        _hov.remove_island_mouse_monitors(self._ui)

    def _on_global_mouse_down(self) -> None:
        _hov.on_global_mouse_down(self)

    def poll_island_hover_state(self, mouse_pt=None) -> None:
        _hov.poll_island_hover_state(self, mouse_pt=mouse_pt)

    def _reassert_island_space_order(self) -> None:
        _hov.reassert_island_space_order(self)

    def on_island_space_changed(self) -> None:
        _hov.on_island_space_changed(self)

    def _sync_island_settings_checkboxes(self) -> None:
        _hov.sync_island_settings_checkboxes(self._ui)

    def toggle_island_follow_space_pref(self) -> None:
        _hov.toggle_island_follow_space_pref(self)

    def toggle_island_hide_fullscreen_pref(self) -> None:
        _hov.toggle_island_hide_fullscreen_pref(self)

    def _on_island_drag_move(self, target_panel_ax: float, target_panel_ay: float) -> None:
        _hov.on_island_drag_move(self, target_panel_ax, target_panel_ay)

    def _on_island_drag_end(self) -> None:
        _hov.on_island_drag_end(self)

    def set_island_display(self, display_key: str | None) -> None:
        _hov.set_island_display(self, display_key)

    def toggle_agent_island_pref(self):
        _hov.toggle_agent_island_pref(self)

    def open_details_from_island(self):
        self.toggle_agent_island_expanded(False)
        self._ui.details_ctrl.show_details()

    def open_agent_settings_from_island(self):
        self.toggle_agent_island_expanded(False)
        self._ui.settings_ctrl.open_settings("agents")

    def hide_agent_island_pref(self):
        if self._ui.agent_preferences.show_floating_island:
            self.toggle_agent_island_pref()
