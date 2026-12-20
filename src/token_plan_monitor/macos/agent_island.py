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
import os
import time
from dataclasses import replace
from datetime import UTC, datetime

import AppKit as A
import Foundation as F
import Quartz
from objc import super

from ..agent.presentation import (
    agent_accessibility_summary,
    format_elapsed,
    group_agent_sessions,
    island_headline_info,
    visible_hud_sessions,
)
from ..agent.presentation import plan_island_rows as _plan_island_rows
from ..core.island_snap import clamp_island_position, evaluate_top_center_snap
from . import agent_island_tokens as IT
from . import motion as M
from . import theme as T
from .agent_island_notch import (
    CANVAS_MIN_HEIGHT,
    CANVAS_PAD_X,
    ISLAND_EXPANDED_MAX_WIDTH,
    ISLAND_WINDOW_LEVEL_OFFSET,
    NOTCH_WING_MAX_W,
    NOTCH_WING_MIN_W,
    NotchScreenMetrics,
    appkit_origin_to_top_left_pos,
    appkit_rect_to_top_left_work_area,
    build_dormant_shape_for_metrics,
    compute_notch_layout,
    extract_screen_metrics,
    is_borderless_fullscreen_on_screen,
    point_in_rect,
    resolve_island_screen,
    screen_display_key,
    top_left_pos_to_appkit_origin,
)
from .agent_island_rows import AgentIslandRowsMixin
from .agent_island_view import AgentIslandPanel, AgentIslandPillButton, AgentIslandView
from .agent_widgets import PhaseIndicatorView, SubagentBadgeView, measure_label_size
from .brand_icons import BrandIconView, layout_island_brand_icon
from .controller_base import UiController
from .widgets import SECONDARY, FlippedView, rect, text_label

ISLAND_MAX_ROWS = 6
ISLAND_LEAVE_GRACE_SEC = 0.26
ISLAND_HOVER_WAKE_SEC = 0.18
_FOOTER_HEIGHT = 34.0
_BRAND_ICON_RESERVE_PT = 17.0

_WHITE_TEXT = A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.94)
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


def _int_flag(mod, name: str, default: int = 0) -> int:
    val = getattr(mod, name, default)
    return val if isinstance(val, int) else default


def _fallback_screen_metrics() -> NotchScreenMetrics:
    return NotchScreenMetrics(
        screen_name="Display",
        screen_id=0,
        frame=(0.0, 0.0, 1440.0, 900.0),
        visible_frame=(0.0, 0.0, 1440.0, 875.0),
        has_notch=False,
        notch_width=0.0,
        notch_height=32.0,
        notch_center_x=720.0,
        menu_bar_height=25.0,
        aux_left_width=720.0,
        aux_right_width=720.0,
    )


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
        screens = list(A.NSScreen.screens() or ())
        return [extract_screen_metrics(s) for s in screens]

    def _primary_screen_height(self) -> float:
        all_metrics = self._all_screen_metrics()
        if all_metrics:
            pf = all_metrics[0].frame
            return float(pf[1] + pf[3])
        fallback = self._current_island_screen_metrics()
        return float(fallback.frame[1] + fallback.frame[3])

    def _floating_pos_pref(self) -> tuple[int | None, int | None] | None:
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is None:
            return None
        ix = getattr(prefs, "island_x", None)
        iy = getattr(prefs, "island_y", None)
        if ix is not None and iy is not None:
            return (int(ix), int(iy))
        return None

    def _screen_metrics_for_point(self, ax: float, ay: float) -> tuple[NotchScreenMetrics, bool]:
        all_metrics = self._all_screen_metrics()
        for idx, m in enumerate(all_metrics):
            fx, fy, fw, fh = m.frame
            if fx <= ax <= fx + fw and fy <= ay <= fy + fh:
                return m, (idx == 0)
        current = self._current_island_screen_metrics()
        is_prim = bool(all_metrics and screen_display_key(current) == screen_display_key(all_metrics[0]))
        return current, is_prim

    def _save_island_prefs(self, prefs) -> None:
        self._ui.agent_preferences = prefs
        try:
            self._ui.storage.save_agent_preferences(prefs)
        except Exception:
            _log.warning("Failed to persist Agent Island preferences", exc_info=True)
        if hasattr(self._ui, "agent_monitor") and self._ui.agent_monitor is not None:
            self._ui.agent_monitor.update_preferences(prefs)

    def _current_island_screen_metrics(self, *, refresh: bool = False) -> NotchScreenMetrics:
        cached = getattr(self._ui, "_island_metrics_cache", None)
        if not refresh and cached is not None:
            return cached
        all_metrics = self._all_screen_metrics()
        prefs = getattr(self._ui, "agent_preferences", None)
        preferred = getattr(prefs, "island_display", None) if prefs is not None else None
        resolved = resolve_island_screen(all_metrics, preferred)
        result = resolved if resolved is not None else _fallback_screen_metrics()
        self._ui._island_metrics_cache = result
        return result

    def _island_screen_menu_entries(self) -> list[tuple[str, str, bool]]:
        all_metrics = self._all_screen_metrics()
        prefs = getattr(self._ui, "agent_preferences", None)
        preferred = getattr(prefs, "island_display", None) if prefs is not None else None
        entries: list[tuple[str, str, bool]] = []
        for idx, m in enumerate(all_metrics):
            key = screen_display_key(m)
            tag = " (刘海)" if m.has_notch else (" (主屏)" if idx == 0 else "")
            label = f"{m.screen_name}{tag}"
            selected = bool(
                preferred
                and (
                    preferred == key
                    or preferred == m.screen_name
                    or (":" in preferred and preferred.split(":", 1)[1] == m.screen_name)
                )
            )
            entries.append((key, label, selected))
        return entries

    def _island_sessions(self):
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is None or not prefs.enabled or not prefs.show_floating_island:
            return ()
        return visible_hud_sessions(
            getattr(self._ui, "agent_snapshot", None),
            include_idle=prefs.island_show_idle,
        )

    def _is_island_fullscreen_blocked(self, metrics: NotchScreenMetrics | None = None, *, force: bool = False) -> bool:
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is None or not getattr(prefs, "island_hide_in_fullscreen", False):
            return False
        now_mono = time.monotonic()
        cached = getattr(self._ui, "_island_fs_cache", None)
        if not force and cached is not None and (now_mono - cached[0]) < 0.4:
            return bool(cached[1])
        if not hasattr(Quartz, "CGWindowListCopyWindowInfo"):
            return False
        try:
            opt = getattr(Quartz, "kCGWindowListOptionOnScreenOnly", 1)
            null_id = getattr(Quartz, "kCGNullWindowID", 0)
            cg_wins = Quartz.CGWindowListCopyWindowInfo(opt, null_id) or ()
        except Exception:
            return False
        target = metrics or self._current_island_screen_metrics()
        screens = list(A.NSScreen.screens() or ())
        if screens:
            pf = screens[0].frame()
            primary_top = float(pf.origin.y + pf.size.height)
        else:
            primary_top = target.frame[1] + target.frame[3]
        blocked = is_borderless_fullscreen_on_screen(
            target, cg_wins, own_pid=os.getpid(), primary_top=primary_top,
        )
        self._ui._island_fs_cache = (now_mono, blocked)
        return blocked

    def _desired_island_state(self, sessions, *, force_fs: bool = False) -> str:
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is None or not prefs.enabled or not prefs.show_floating_island:
            return "hidden"
        if self._is_island_fullscreen_blocked(force=force_fs):
            return "hidden"
        if sessions:
            return "expanded" if getattr(self._ui, "_island_expanded", False) else "compact"
        if getattr(self._ui, "_island_dormant_woken", False) and getattr(self._ui, "_island_expanded", False):
            return "expanded"
        return "dormant"

    def _compute_island_geometry(self, sessions, *, summary=None, now=None):
        snap = getattr(self._ui, "agent_snapshot", None)
        include_idle = self._ui.agent_preferences.island_show_idle
        metrics = self._current_island_screen_metrics()
        state = self._desired_island_state(sessions)
        has_sessions = bool(sessions)

        info = island_headline_info(snap, include_idle=include_idle, now=now)
        if has_sessions:
            self._ui.island_headline.setStringValue_(info.headline or "Agent 运行中")
            head_cell_w = self._ui.island_headline.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width
            head_w = max(44.0, self._ui.island_headline.intrinsicContentSize().width, head_cell_w) + 4.0
        else:
            head_w = 72.0

        right_consumed = 0.0
        if has_sessions and info.elapsed:
            right_consumed += 46.0
        if has_sessions and info.overflow > 0:
            self._ui.island_overflow_label.setStringValue_(f"+{info.overflow}")
            over_cell_w = self._ui.island_overflow_label.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width
            over_w = max(self._ui.island_overflow_label.intrinsicContentSize().width, over_cell_w) + 4.0
            right_consumed += max(26.0, over_w + 10.0) + 5.0
        if has_sessions and info.subagent_count > 0:
            bw = self._ui.island_subagent_badge.set_count(info.subagent_count, animate=False)
            right_consumed += bw + 5.0
        if has_sessions:
            right_consumed += IT.compact_token_extra_width(self._ui, summary=summary)
            tok_txt_need = IT.format_island_compact_token_text(
                summary or IT.current_island_token_summary(self._ui), working=IT._is_working(self._ui)
            )
            if tok_txt_need:
                right_consumed += 6.0

        brand_w = _BRAND_ICON_RESERVE_PT if (has_sessions and info.lead_agent_id) else 0.0
        left_wing_need = 10.0 + 14.0 + 5.0 + brand_w + min(116.0, head_w) + 6.0
        right_wing_need = 10.0 + right_consumed + 6.0
        compact_single_need = 10.0 + 14.0 + 6.0 + brand_w + min(190.0, head_w) + right_consumed + 12.0

        if has_sessions:
            groups = group_agent_sessions(snap, include_idle=include_idle)
            rows, omitted = _plan_island_rows(groups)
            rows_h = sum(32.0 if r[0] in ("parent", "orphan") else 26.0 for r in rows)
            if not rows_h:
                rows_h = 32.0
            extra_h = 18.0 if omitted > 0 else 0.0
            header_band = 24.0 if metrics.has_notch else 26.0
        else:
            rows_h = 32.0
            extra_h = 0.0
            header_band = 24.0 if metrics.has_notch else 26.0

        token_h = IT.expanded_token_height(self._ui, summary=summary)
        expanded_content_h = header_band + 4.0 + rows_h + extra_h + token_h + _FOOTER_HEIGHT

        cur_frame = self._ui.agent_island.frame() if self._ui.agent_island is not None else rect(0, 0, 0, 0)
        plan = compute_notch_layout(
            metrics,
            state,
            left_wing_need=left_wing_need,
            right_wing_need=right_wing_need,
            compact_single_need=compact_single_need,
            expanded_content_h=expanded_content_h,
            canvas_min_w=float(cur_frame.size.width),
            canvas_min_h=max(CANVAS_MIN_HEIGHT, float(cur_frame.size.height)),
            floating_pos=self._floating_pos_pref(),
            primary_height=self._primary_screen_height(),
        )
        self._ui._island_layout_plan = plan
        return plan.body_width, plan.body_height

    def _clear_island_rows(self):
        for ind in getattr(self._ui, "_island_row_indicators", ()):
            ind.set_phase("none", visible=False)
        if hasattr(self._ui, "_island_row_indicators"):
            self._ui._island_row_indicators.clear()
        if hasattr(self._ui, "_island_row_elapsed_labels"):
            self._ui._island_row_elapsed_labels.clear()
        for view in getattr(self._ui, "_island_rows_views", ()):
            if hasattr(view, "removeFromSuperview"):
                view.removeFromSuperview()
        if hasattr(self._ui, "_island_rows_views"):
            self._ui._island_rows_views.clear()
        IT.clear_token_views(self._ui)

    def _fallback_plan(self, width: float, height: float):
        metrics = self._current_island_screen_metrics()
        expanded = bool(getattr(self._ui, "_island_expanded", False))
        return compute_notch_layout(
            metrics,
            "expanded" if expanded else "compact",
            left_wing_need=max(NOTCH_WING_MIN_W, min(NOTCH_WING_MAX_W, (width - metrics.notch_width) * 0.5)),
            right_wing_need=max(NOTCH_WING_MIN_W, min(NOTCH_WING_MAX_W, (width - metrics.notch_width) * 0.5)),
            compact_single_need=width,
            expanded_content_h=max(80.0, height - (metrics.notch_height + 6.0 if metrics.has_notch else 10.0)),
            floating_pos=self._floating_pos_pref(),
            primary_height=self._primary_screen_height(),
        )

    @staticmethod
    def _semantic_island_colors(info, *, has_sessions: bool):
        if not has_sessions:
            return _WHITE_TEXT, None
        if info.phase == "waiting_approval" or getattr(info, "subagent_waiting_count", 0) > 0:
            amber = T.tone("warning")
            return amber, amber
        if info.lead_is_subagent or info.subagent_count > 0:
            purple = T.tone("subagent")
            return purple, purple
        return _WHITE_TEXT, None

    def _layout_island_header(self, width: float, info, *, visible: bool, summary=None, has_sessions: bool = True):
        plan = getattr(self._ui, "_island_layout_plan", None) or self._fallback_plan(width, 32.0)
        expanded = bool(getattr(self._ui, "_island_expanded", False))
        pinned = bool(getattr(self._ui, "_island_pinned", False))
        pin_icon = getattr(self._ui, "island_pin_icon", None)
        head_color, rim_color = self._semantic_island_colors(info, has_sessions=has_sessions)
        self._ui.island_headline.setTextColor_(head_color)
        view = getattr(self._ui, "island_view", None)
        if view is not None and hasattr(view, "set_rim_tint"):
            view.set_rim_tint(rim_color)

        if not expanded and plan.has_notch:
            lx0, _ly, lw, lh = plan.left_wing_rect
            rx0, _ry, rw, rh = plan.right_wing_rect
            mid_y = lh * 0.5

            self._ui.island_indicator.set_phase(
                info.phase, visible=visible, animate=True, is_subagent=info.lead_is_subagent,
            )
            self._ui.island_indicator.setFrame_(rect(lx0 + 10.0, mid_y - 7.0, 14.0, 14.0))

            head_max_x = min(lx0 + lw - 4.0, plan.notch_dead_x0)
            head_x = layout_island_brand_icon(
                self._ui, info.lead_agent_id, lx0 + 27.0, mid_y - 6.5, lx0 + 28.0,
                avail_after_shift=head_max_x - (lx0 + 44.0),
            )
            self._ui.island_headline.setStringValue_(info.headline or "Agent 运行中")
            self._ui.island_headline.setFrame_(rect(head_x, mid_y - 8.5, max(12.0, head_max_x - head_x), 17.0))

            min_rx = max(rx0 + 4.0, plan.notch_dead_x1)
            right_edge = rx0 + rw - 10.0
            avail_rx = max(0.0, right_edge - min_rx)

            # Prioritize compact live token readout > overflow > subagent badge > elapsed
            eff_summary = summary or IT.current_island_token_summary(self._ui)
            tok_text = IT.format_island_compact_token_text(eff_summary, working=IT._is_working(self._ui))
            tok_reserve = 0.0
            tok_lbl = getattr(self._ui, "island_compact_token", None)
            if tok_text and tok_lbl is not None:
                tok_lbl.setStringValue_(tok_text)
                tw_raw, _ = measure_label_size(tok_lbl, pad_x=2.0)
                tok_reserve = min(112.0, max(36.0, tw_raw)) + 6.0

            want_sub = info.subagent_count > 0
            sub_bw = self._ui.island_subagent_badge.set_count(info.subagent_count, animate=False) if want_sub else 0.0
            sub_need = (sub_bw + 5.0) if want_sub else 0.0

            want_elapsed = bool(info.elapsed)
            el_need = 46.0 if want_elapsed else 0.0

            want_over = info.overflow > 0
            over_w = 0.0
            ow = 0.0
            if want_over:
                self._ui.island_overflow_label.setStringValue_(f"+{info.overflow}")
                over_w, _ = measure_label_size(self._ui.island_overflow_label, pad_x=4.0)
                ow = max(26.0, over_w + 10.0)
            over_need = (ow + 5.0) if want_over else 0.0

            # Always keep compact live token readout alongside overflow & subagent badges;
            # elapsed is the lowest-priority item that hides first on narrow notch wings.
            badges_need = (over_need if want_over else 0.0) + (sub_need if want_sub else 0.0)
            tok_budget = max(36.0, avail_rx - badges_need) if badges_need > 0 else avail_rx
            show_tok = bool(tok_text and avail_rx >= 34.0 and tok_budget >= 34.0)
            tok_used = min(tok_budget, tok_reserve) if show_tok else 0.0
            rem = max(0.0, avail_rx - tok_used)
            show_over = want_over and rem >= over_need
            if show_over:
                rem -= over_need
            show_sub = want_sub and rem >= sub_need
            if show_sub:
                rem -= sub_need
            show_elapsed = want_elapsed and rem >= el_need

            if show_elapsed:
                self._ui.island_elapsed.setStringValue_(info.elapsed)
                self._ui.island_elapsed.setHidden_(False)
                self._ui.island_elapsed.setFrame_(rect(right_edge - 42.0, mid_y - 8.0, 42.0, 16.0))
                right_edge -= 46.0
            else:
                self._ui.island_elapsed.setHidden_(True)

            if show_sub:
                live_anim = bool(visible and getattr(self._ui, "_live_ui", False))
                prev_sub_count = getattr(self._ui, "_last_island_subagent_count", 0)
                self._ui.island_subagent_badge.setFrame_(rect(right_edge - sub_bw, mid_y - 9.0, sub_bw, 18.0))
                self._ui.island_subagent_badge.setHidden_(False)
                if live_anim and prev_sub_count > 0 and info.subagent_count != prev_sub_count:
                    M.animate_badge_bump(self._ui.island_subagent_badge.layer())
                self._ui._last_island_subagent_count = info.subagent_count
                right_edge -= sub_bw + 5.0
            else:
                self._ui.island_subagent_badge.setHidden_(True)
                if not want_sub:
                    self._ui._last_island_subagent_count = 0

            if show_over:
                self._ui.island_overflow.setFrame_(rect(right_edge - ow, mid_y - 9.0, ow, 18.0))
                self._ui.island_overflow_label.setAlignment_(A.NSTextAlignmentCenter)
                self._ui.island_overflow_label.setFrame_(rect(5.0, 1.5, over_w, 15.0))
                self._ui.island_overflow.setHidden_(False)
                right_edge -= ow + 5.0
            else:
                self._ui.island_overflow.setHidden_(True)

            IT.layout_compact_token(
                self._ui, right_edge, min_x=min_rx, top_y=mid_y - 7.5, summary=eff_summary,
            )
            if pin_icon is not None:
                pin_icon.setHidden_(True)
            return

        if not expanded:
            bx = plan.body_x
            bw_total = plan.body_width
            mid_y = plan.top_offset + plan.body_height * 0.5
            self._ui.island_indicator.set_phase(
                info.phase, visible=visible, animate=True, is_subagent=info.lead_is_subagent,
            )
            self._ui.island_indicator.setFrame_(rect(bx + 10.0, mid_y - 7.0, 14.0, 14.0))
            self._ui.island_headline.setStringValue_(info.headline or "Agent 运行中")

            right_edge = bx + bw_total - 12.0
            if info.elapsed:
                self._ui.island_elapsed.setStringValue_(info.elapsed)
                self._ui.island_elapsed.setHidden_(False)
                self._ui.island_elapsed.setFrame_(rect(right_edge - 42.0, mid_y - 8.0, 42.0, 16.0))
                right_edge -= 46.0
            else:
                self._ui.island_elapsed.setHidden_(True)

            if info.overflow > 0:
                self._ui.island_overflow_label.setStringValue_(f"+{info.overflow}")
                over_w, _ = measure_label_size(self._ui.island_overflow_label, pad_x=4.0)
                ow = max(26.0, over_w + 10.0)
                self._ui.island_overflow.setFrame_(rect(right_edge - ow, mid_y - 9.0, ow, 18.0))
                self._ui.island_overflow_label.setAlignment_(A.NSTextAlignmentCenter)
                self._ui.island_overflow_label.setFrame_(rect(5.0, 1.5, over_w, 15.0))
                self._ui.island_overflow.setHidden_(False)
                right_edge -= ow + 5.0
            else:
                self._ui.island_overflow.setHidden_(True)

            if info.subagent_count > 0:
                live_anim = bool(visible and getattr(self._ui, "_live_ui", False))
                prev_sub_count = getattr(self._ui, "_last_island_subagent_count", 0)
                bw = self._ui.island_subagent_badge.set_count(info.subagent_count, animate=False)
                self._ui.island_subagent_badge.setFrame_(rect(right_edge - bw, mid_y - 9.0, bw, 18.0))
                self._ui.island_subagent_badge.setHidden_(False)
                if live_anim and prev_sub_count > 0 and info.subagent_count != prev_sub_count:
                    M.animate_badge_bump(self._ui.island_subagent_badge.layer())
                self._ui._last_island_subagent_count = info.subagent_count
                right_edge -= bw + 5.0
            else:
                self._ui.island_subagent_badge.setHidden_(True)
                self._ui._last_island_subagent_count = 0

            right_edge = IT.layout_compact_token(
                self._ui, right_edge, min_x=bx + 58.0, top_y=mid_y - 7.5, summary=summary,
            )
            head_x = layout_island_brand_icon(
                self._ui, info.lead_agent_id, bx + 28.0, mid_y - 6.5, bx + 30.0,
                avail_after_shift=right_edge - (bx + 45.0),
            )
            self._ui.island_headline.setFrame_(rect(head_x, mid_y - 8.5, max(20.0, right_edge - head_x), 17.0))
            if pin_icon is not None:
                pin_icon.setHidden_(True)
            return

        # Expanded header layout
        bx = plan.body_x
        bw_total = plan.body_width
        phase = info.phase if has_sessions else "idle"
        self._ui.island_indicator.set_phase(
            phase, visible=visible, animate=has_sessions, is_subagent=info.lead_is_subagent if has_sessions else False,
        )
        headline_txt = (info.headline or "Agent 运行中") if has_sessions else "灵动岛 · 待机"
        self._ui.island_headline.setStringValue_(headline_txt)

        if plan.has_notch:
            notch_mid_y = max(14.0, (plan.content_top_y - 6.0) * 0.5)
            self._ui.island_indicator.setFrame_(rect(bx + 14.0, notch_mid_y - 7.0, 14.0, 14.0))
            notch_right_edge = bx + bw_total - 14.0
            if has_sessions and info.elapsed:
                self._ui.island_elapsed.setStringValue_(info.elapsed)
                self._ui.island_elapsed.setHidden_(False)
                self._ui.island_elapsed.setFrame_(rect(notch_right_edge - 42.0, notch_mid_y - 8.0, 42.0, 16.0))
                notch_right_edge -= 46.0
            else:
                self._ui.island_elapsed.setHidden_(True)
            if pin_icon is not None:
                if pinned:
                    pin_icon.setFrame_(rect(notch_right_edge - 12.0, notch_mid_y - 5.5, 11.0, 11.0))
                    pin_icon.setHidden_(False)
                else:
                    pin_icon.setHidden_(True)
            hy = plan.content_top_y
            head_right_edge = bx + bw_total - 14.0
            if has_sessions and info.overflow > 0:
                self._ui.island_overflow_label.setStringValue_(f"+{info.overflow}")
                over_w, _ = measure_label_size(self._ui.island_overflow_label, pad_x=4.0)
                ow = max(26.0, over_w + 10.0)
                self._ui.island_overflow.setFrame_(rect(head_right_edge - ow, hy, ow, 18.0))
                self._ui.island_overflow_label.setAlignment_(A.NSTextAlignmentCenter)
                self._ui.island_overflow_label.setFrame_(rect(5.0, 1.5, over_w, 15.0))
                self._ui.island_overflow.setHidden_(False)
                head_right_edge -= ow + 5.0
            else:
                self._ui.island_overflow.setHidden_(True)
            if has_sessions and info.subagent_count > 0:
                live_anim = bool(visible and getattr(self._ui, "_live_ui", False))
                prev_sub_count = getattr(self._ui, "_last_island_subagent_count", 0)
                bw_sub = self._ui.island_subagent_badge.set_count(info.subagent_count, animate=False)
                self._ui.island_subagent_badge.setFrame_(rect(head_right_edge - bw_sub, hy, bw_sub, 18.0))
                self._ui.island_subagent_badge.setHidden_(False)
                if live_anim and prev_sub_count > 0 and info.subagent_count != prev_sub_count:
                    M.animate_badge_bump(self._ui.island_subagent_badge.layer())
                self._ui._last_island_subagent_count = info.subagent_count
                head_right_edge -= bw_sub + 5.0
            else:
                self._ui.island_subagent_badge.setHidden_(True)
                self._ui._last_island_subagent_count = 0
            head_x = layout_island_brand_icon(self._ui, info.lead_agent_id if has_sessions else None, bx + 14.0, hy + 2.5, bx + 14.0)
            self._ui.island_headline.setFrame_(rect(head_x, hy, max(40.0, head_right_edge - head_x - 4.0), 18.0))
        else:
            hy = plan.content_top_y
            self._ui.island_indicator.setFrame_(rect(bx + 14.0, hy + 2.0, 14.0, 14.0))
            right_edge = bx + bw_total - 14.0
            if has_sessions and info.elapsed:
                self._ui.island_elapsed.setStringValue_(info.elapsed)
                self._ui.island_elapsed.setHidden_(False)
                self._ui.island_elapsed.setFrame_(rect(right_edge - 42.0, hy + 1.0, 42.0, 16.0))
                right_edge -= 46.0
            else:
                self._ui.island_elapsed.setHidden_(True)
            if pin_icon is not None:
                if pinned:
                    pin_icon.setFrame_(rect(right_edge - 12.0, hy + 3.5, 11.0, 11.0))
                    pin_icon.setHidden_(False)
                    right_edge -= 16.0
                else:
                    pin_icon.setHidden_(True)
            if has_sessions and info.overflow > 0:
                self._ui.island_overflow_label.setStringValue_(f"+{info.overflow}")
                over_w, _ = measure_label_size(self._ui.island_overflow_label, pad_x=4.0)
                ow = max(26.0, over_w + 10.0)
                self._ui.island_overflow.setFrame_(rect(right_edge - ow, hy, ow, 18.0))
                self._ui.island_overflow_label.setAlignment_(A.NSTextAlignmentCenter)
                self._ui.island_overflow_label.setFrame_(rect(5.0, 1.5, over_w, 15.0))
                self._ui.island_overflow.setHidden_(False)
                right_edge -= ow + 5.0
            else:
                self._ui.island_overflow.setHidden_(True)
            if has_sessions and info.subagent_count > 0:
                live_anim = bool(visible and getattr(self._ui, "_live_ui", False))
                prev_sub_count = getattr(self._ui, "_last_island_subagent_count", 0)
                bw_sub = self._ui.island_subagent_badge.set_count(info.subagent_count, animate=False)
                self._ui.island_subagent_badge.setFrame_(rect(right_edge - bw_sub, hy, bw_sub, 18.0))
                self._ui.island_subagent_badge.setHidden_(False)
                if live_anim and prev_sub_count > 0 and info.subagent_count != prev_sub_count:
                    M.animate_badge_bump(self._ui.island_subagent_badge.layer())
                self._ui._last_island_subagent_count = info.subagent_count
                right_edge -= bw_sub + 5.0
            else:
                self._ui.island_subagent_badge.setHidden_(True)
                self._ui._last_island_subagent_count = 0
            head_x = layout_island_brand_icon(self._ui, info.lead_agent_id if has_sessions else None, bx + 32.0, hy + 2.5, bx + 34.0)
            self._ui.island_headline.setFrame_(rect(head_x, hy + 0.5, max(24.0, right_edge - head_x - 4.0), 18.0))

    def _layout_island_contents(self, width: float, height: float, sessions, *, visible: bool | None = None, summary=None, now=None):
        snap = getattr(self._ui, "agent_snapshot", None)
        include_idle = self._ui.agent_preferences.island_show_idle
        info = island_headline_info(snap, include_idle=include_idle, now=now)
        if visible is None:
            visible = self._ui.agent_island is not None and self._ui.agent_island.isVisible()
        has_sessions = bool(sessions)

        self._layout_island_header(width, info, visible=visible, summary=summary, has_sessions=has_sessions)
        self._clear_island_rows()

        if not self._ui._island_expanded:
            self._ui.island_rows_container.setHidden_(True)
            self._ui.island_details_btn.setHidden_(True)
            self._ui.island_settings_btn.setHidden_(True)
            self._ui._island_known_sub_keys = {s.session_key for s in sessions if s.is_subagent}
            return

        plan = getattr(self._ui, "_island_layout_plan", None) or self._fallback_plan(width, height)
        bx = plan.body_x
        bw = plan.body_width
        bh = plan.body_height
        body_bottom_y = plan.top_offset + bh
        rows_y = plan.content_top_y + (24.0 if plan.has_notch else 26.0)
        row_w = max(80.0, bw - 24.0)

        if has_sessions:
            groups = group_agent_sessions(snap, include_idle=include_idle)
            rows, omitted = _plan_island_rows(groups)
            total_rows_h = sum(32.0 if r[0] in ("parent", "orphan") else 26.0 for r in rows) + (18.0 if omitted > 0 else 0.0)
            self._ui.island_rows_container.setFrame_(rect(bx + 12.0, rows_y, row_w, max(28.0, total_rows_h)))
            self._ui.island_rows_container.setHidden_(False)

            known_subs = getattr(self._ui, "_island_known_sub_keys", set())
            new_sub_anim_idx = 0
            next_known_subs: set[str] = set()
            live_ui = bool(visible and getattr(self._ui, "_live_ui", False))

            ry = 0.0
            for kind, grp, session, has_more_siblings in rows:
                if kind == "parent":
                    ry = self._render_island_parent_row(ry, row_w, grp, session, visible=visible)
                elif kind == "sub":
                    next_known_subs.add(session.session_key)
                    delay: float | None = None
                    if live_ui and session.session_key not in known_subs and new_sub_anim_idx < 4:
                        delay = new_sub_anim_idx * 0.035
                        new_sub_anim_idx += 1
                    ry = self._render_island_subagent_row(
                        ry, row_w, session,
                        has_more_siblings=has_more_siblings,
                        visible=visible,
                        animate_delay=delay,
                    )
                else:
                    next_known_subs.add(session.session_key)
                    ry = self._render_island_orphan_row(ry, row_w, grp, session, visible=visible)

            self._ui._island_known_sub_keys = next_known_subs

            if omitted > 0:
                more_lbl = text_label(
                    self._ui.island_rows_container, f"另有 {omitted} 个会话未展开",
                    2.0, ry + 1.0, row_w - 4.0, size=10.0, color=SECONDARY,
                )
                self._ui._island_rows_views.append(more_lbl)
        else:
            self._ui.island_rows_container.setFrame_(rect(bx + 12.0, rows_y, row_w, 32.0))
            self._ui.island_rows_container.setHidden_(False)
            self._render_island_idle_row(0.0, row_w)
            self._ui._island_known_sub_keys = set()

        btn_y = body_bottom_y - 30.0
        self._ui.island_details_btn.setFrame_(rect(bx + 12.0, btn_y, 84.0, 22.0))
        self._ui.island_settings_btn.setFrame_(rect(bx + bw - 12.0 - 74.0, btn_y, 74.0, 22.0))
        self._ui.island_details_btn.setHidden_(False)
        self._ui.island_settings_btn.setHidden_(False)
        IT.layout_token_section(
            self._ui, bw, body_bottom_y, expanded=True, summary=summary,
            origin_x=bx, footer_height=_FOOTER_HEIGHT,
        )

    def _sync_overscan_panel_frame(self, canvas_frame: tuple[float, float, float, float]) -> None:
        panel = getattr(self._ui, "agent_island", None)
        if panel is None:
            return
        tx, ty, tw, th = canvas_frame
        cur = panel.frame()
        if (
            abs(cur.origin.x - tx) > 0.5
            or abs(cur.origin.y - ty) > 0.5
            or abs(cur.size.width - tw) > 0.5
            or abs(cur.size.height - th) > 0.5
        ):
            panel.setFrame_display_(rect(tx, ty, tw, th), True)

    def _position_agent_island(self, width: float, height: float, *, animate: bool = False, redock: bool = False):
        _ = redock
        if getattr(self._ui, "agent_island", None) is None:
            return
        plan = getattr(self._ui, "_island_layout_plan", None) or self._fallback_plan(width, height)
        self._sync_overscan_panel_frame(plan.canvas_frame)
        view = getattr(self._ui, "island_view", None)
        if view is not None and hasattr(view, "apply_notch_shape"):
            spring = M.ISLAND_SPRING_EXPAND if plan.state == "expanded" else M.ISLAND_SPRING_BLOOM
            ws = A.NSWorkspace.sharedWorkspace()
            contrast = bool(
                hasattr(ws, "accessibilityDisplayShouldIncreaseContrast")
                and ws.accessibilityDisplayShouldIncreaseContrast()
            )
            do_anim = bool(
                animate
                and self._ui.agent_island.isVisible()
                and getattr(self._ui, "_live_ui", False)
                and not M.prefers_reduced_motion()
            )
            view.apply_notch_shape(plan.shape, animate=do_anim, spring=spring, contrast_boost=contrast)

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
        panel = getattr(self._ui, "agent_island", None)
        if panel is None:
            return
        sessions = self._island_sessions()
        desired = self._desired_island_state(sessions)
        prev_state = getattr(self._ui, "_island_state", "hidden")
        self._ui._island_state = desired
        was_visible = panel.isVisible()

        if desired in ("compact", "expanded"):
            self._ui._island_retract_token = getattr(self._ui, "_island_retract_token", 0) + 1
            self._cancel_retract_timer()
            M.cancel_window_fade(panel)
            plan = getattr(self._ui, "_island_layout_plan", None)
            if plan is None:
                w, h = geometry if geometry is not None else self._compute_island_geometry(sessions)
                plan = getattr(self._ui, "_island_layout_plan", None) or self._fallback_plan(w, h)

            self._sync_overscan_panel_frame(plan.canvas_frame)
            view = getattr(self._ui, "island_view", None)
            metrics = self._current_island_screen_metrics()
            live = bool(animate and getattr(self._ui, "_live_ui", False) and not M.prefers_reduced_motion())
            content_view = getattr(self._ui, "island_content_view", None)
            if content_view is not None:
                c_layer = M.ensure_layer(content_view)
                Quartz.CATransaction.begin()
                Quartz.CATransaction.setDisableActions_(True)
                try:
                    c_layer.removeAnimationForKey_("motion.island-content-fade")
                    c_layer.setOpacity_(1.0)
                finally:
                    Quartz.CATransaction.commit()

            if not was_visible:
                if view is not None and hasattr(view, "apply_notch_shape"):
                    dormant_spec = build_dormant_shape_for_metrics(metrics, plan.canvas_frame[2])
                    view.apply_notch_shape(dormant_spec, animate=False)
                panel.setAlphaValue_(1.0)
                panel.orderFrontRegardless()
                if view is not None and hasattr(view, "apply_notch_shape"):
                    spring = M.ISLAND_SPRING_EXPAND if desired == "expanded" else M.ISLAND_SPRING_BLOOM
                    view.apply_notch_shape(plan.shape, animate=live, spring=spring)
                if live and content_view is not None:
                    M.animate_notch_reveal(
                        M.ensure_layer(content_view),
                        dy=-4.0, duration=M.DUR_STANDARD, key="motion.island-show",
                    )
            else:
                if reassert_order and getattr(self._ui.agent_preferences, "island_follow_active_space", True):
                    status_lvl = int(getattr(A, "NSStatusWindowLevel", 25))
                    panel.setLevel_(status_lvl + ISLAND_WINDOW_LEVEL_OFFSET)
                    panel.orderFrontRegardless()
                if prev_state != desired and live:
                    if content_view is not None:
                        M.animate_notch_reveal(
                            M.ensure_layer(content_view),
                            dy=-4.0 if desired == "expanded" else 0.0,
                            duration=M.DUR_FAST, key="motion.island-morph-reveal",
                        )
            self.poll_island_hover_state()
            return

        # Hidden or Dormant transition
        already_dormant = desired == "dormant" and prev_state == "dormant" and not was_visible
        self._ui._island_layout_plan = None
        if not already_dormant:
            self._ui._island_hovered = False
            self._ui._island_pinned = False
            self._ui._island_dormant_woken = False
            self._cancel_island_hover_timer()
        self._ui._last_island_subagent_count = 0
        if hasattr(self._ui, "island_indicator"):
            self._ui.island_indicator.set_phase("none", visible=False)
        panel.setIgnoresMouseEvents_(True)

        metrics = self._current_island_screen_metrics()
        cur_w = float(panel.frame().size.width) or (ISLAND_EXPANDED_MAX_WIDTH + 2.0 * CANVAS_PAD_X)
        dormant_spec = build_dormant_shape_for_metrics(metrics, cur_w)
        view = getattr(self._ui, "island_view", None)

        if (
            desired == "dormant"
            and was_visible
            and animate
            and getattr(self._ui, "_live_ui", False)
            and not M.prefers_reduced_motion()
        ):
            token = getattr(self._ui, "_island_retract_token", 0) + 1
            self._ui._island_retract_token = token
            self._cancel_retract_timer()
            content_view = getattr(self._ui, "island_content_view", None)
            if content_view is not None:
                c_layer = M.ensure_layer(content_view)
                Quartz.CATransaction.begin()
                Quartz.CATransaction.setDisableActions_(True)
                try:
                    c_layer.setOpacity_(0.0)
                finally:
                    Quartz.CATransaction.commit()
                M.animate_scalar(
                    c_layer, "opacity", 1.0, 0.0,
                    M.DUR_EXIT, M.curve_exit(), key="motion.island-content-fade",
                )
            settle = 0.24
            if view is not None and hasattr(view, "apply_notch_shape"):
                settle = view.apply_notch_shape(
                    dormant_spec, animate=True, spring=M.ISLAND_SPRING_COLLAPSE,
                )
            delay = min(0.36, max(0.18, settle * 0.65))

            def _finish_retract(_t=None):
                if getattr(self._ui, "_island_retract_token", 0) != token:
                    return
                self._ui._island_retract_timer = None
                panel.orderOut_(None)
                self._clear_island_rows()

            timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                delay, False, _finish_retract,
            )
            F.NSRunLoop.mainRunLoop().addTimer_forMode_(timer, F.NSRunLoopCommonModes)
            self._ui._island_retract_timer = timer
            return

        self._cancel_retract_timer()
        if view is not None and hasattr(view, "apply_notch_shape"):
            view.apply_notch_shape(dormant_spec, animate=False)
        if was_visible:
            panel.orderOut_(None)
        self._clear_island_rows()

    def toggle_agent_island_expanded(
        self,
        expanded: bool | None = None,
        *,
        from_click: bool = False,
        dormant_wake: bool = False,
    ):
        sessions = self._island_sessions()
        woken = bool(dormant_wake or getattr(self._ui, "_island_dormant_woken", False))
        if not sessions and not woken:
            return
        if dormant_wake and not sessions:
            self._ui._island_dormant_woken = True
        if from_click:
            if not self._ui._island_expanded:
                self._ui._island_pinned = True
                next_state = True
            elif not getattr(self._ui, "_island_pinned", False):
                self._ui._island_pinned = True
                self.render_agent_island(animate=False)
                return
            else:
                self._ui._island_pinned = False
                next_state = False
        else:
            next_state = (not self._ui._island_expanded) if expanded is None else bool(expanded)
            if not next_state:
                self._ui._island_pinned = False
        if next_state == self._ui._island_expanded:
            return
        self._ui._island_expanded = next_state
        if not next_state and not sessions:
            self._ui._island_dormant_woken = False
        self.render_agent_island(animate=True)

    def _on_island_mouse_entered(self):
        self._ui._island_hovered = True
        self._cancel_island_hover_timer()
        if not self._ui._island_expanded and getattr(self._ui, "_live_ui", False):
            is_dormant = getattr(self._ui, "_island_state", "hidden") == "dormant"
            cb = (lambda _t: self._wake_dormant_if_still_hovered()) if is_dormant else (lambda _t: self._expand_if_still_hovered())
            self._ui._island_hover_timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                ISLAND_HOVER_WAKE_SEC, False, cb,
            )
            F.NSRunLoop.mainRunLoop().addTimer_forMode_(self._ui._island_hover_timer, F.NSRunLoopCommonModes)

    def _expand_if_still_hovered(self):
        self._ui._island_hover_timer = None
        if self._ui._island_hovered and not self._ui._island_expanded:
            self.toggle_agent_island_expanded(True)

    def _wake_dormant_if_still_hovered(self):
        self._ui._island_hover_timer = None
        if getattr(self._ui, "_island_hovered", False) and not self._ui._island_expanded:
            if not self._is_island_fullscreen_blocked():
                self.toggle_agent_island_expanded(True, dormant_wake=True)

    def _on_island_mouse_exited(self):
        if getattr(self._ui, "_island_menu_open", False):
            return
        self._ui._island_hovered = False
        self._cancel_island_hover_timer()
        if self._ui._island_expanded and not getattr(self._ui, "_island_pinned", False):
            if getattr(self._ui, "_live_ui", False):
                self._ui._island_leave_timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                    ISLAND_LEAVE_GRACE_SEC, False, lambda _t: self._collapse_if_unpinned(),
                )
                F.NSRunLoop.mainRunLoop().addTimer_forMode_(self._ui._island_leave_timer, F.NSRunLoopCommonModes)
            else:
                self.toggle_agent_island_expanded(False)

    def _collapse_if_unpinned(self):
        self._ui._island_leave_timer = None
        if getattr(self._ui, "_island_menu_open", False):
            return
        if not self._ui._island_hovered and not getattr(self._ui, "_island_pinned", False) and self._ui._island_expanded:
            self.toggle_agent_island_expanded(False)

    def _cancel_island_hover_timer(self):
        for attr in ("_island_hover_timer", "_island_leave_timer"):
            timer = getattr(self._ui, attr, None)
            if timer is not None:
                timer.invalidate()
                setattr(self._ui, attr, None)

    def _install_island_mouse_monitors(self) -> None:
        if not getattr(self._ui, "_live_ui", False):
            return
        self._remove_island_mouse_monitors()
        if not hasattr(A.NSEvent, "addGlobalMonitorForEventsMatchingMask_handler_"):
            return
        move_mask = _int_flag(A, "NSEventMaskMouseMoved")
        click_mask = _int_flag(A, "NSEventMaskLeftMouseDown") | _int_flag(A, "NSEventMaskRightMouseDown")
        left_down = _int_flag(A, "NSEventTypeLeftMouseDown", 1)
        right_down = _int_flag(A, "NSEventTypeRightMouseDown", 3)

        def _on_global(event):
            try:
                etype = event.type() if hasattr(event, "type") else None
                if etype in (left_down, right_down):
                    self._on_global_mouse_down()
                else:
                    self.poll_island_hover_state()
            except Exception:
                pass

        def _on_local(event):
            try:
                etype = event.type() if hasattr(event, "type") else None
                if etype in (left_down, right_down):
                    self._on_global_mouse_down()
                else:
                    self.poll_island_hover_state()
            except Exception:
                pass
            return event

        self._ui._island_global_monitor = A.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
            move_mask | click_mask, _on_global,
        )
        if hasattr(A.NSEvent, "addLocalMonitorForEventsMatchingMask_handler_"):
            self._ui._island_local_monitor = A.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                move_mask | click_mask, _on_local,
            )

    def _remove_island_mouse_monitors(self) -> None:
        if not hasattr(A.NSEvent, "removeMonitor_"):
            return
        for attr in ("_island_global_monitor", "_island_local_monitor"):
            mon = getattr(self._ui, attr, None)
            if mon is not None:
                try:
                    A.NSEvent.removeMonitor_(mon)
                except Exception:
                    pass
                setattr(self._ui, attr, None)

    def _on_global_mouse_down(self) -> None:
        if not getattr(self._ui, "_island_expanded", False):
            return
        if not getattr(self._ui, "_island_pinned", False):
            return
        if getattr(self._ui, "_island_menu_open", False):
            return
        plan = getattr(self._ui, "_island_layout_plan", None)
        if plan is None:
            return
        pt = A.NSEvent.mouseLocation()
        if not point_in_rect(float(pt.x), float(pt.y), plan.active_screen_rect):
            self._ui._island_pinned = False
            self.toggle_agent_island_expanded(False)

    def poll_island_hover_state(self, mouse_pt=None) -> None:
        panel = getattr(self._ui, "agent_island", None)
        if panel is None or getattr(self._ui, "_island_dragging", False):
            return
        if getattr(self._ui, "_live_ui", False) and getattr(self._ui, "_island_global_monitor", None) is None:
            self._install_island_mouse_monitors()
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is None or not prefs.enabled or not prefs.show_floating_island:
            panel.setIgnoresMouseEvents_(True)
            return

        state = getattr(self._ui, "_island_state", "hidden")
        blocked = self._is_island_fullscreen_blocked()
        if blocked:
            if state in ("compact", "expanded"):
                self.render_agent_island(animate=False)
            panel.setIgnoresMouseEvents_(True)
            return
        if state == "hidden":
            self.render_agent_island(animate=False)
            state = getattr(self._ui, "_island_state", "hidden")
            if state == "hidden":
                panel.setIgnoresMouseEvents_(True)
                return
        if panel.isVisible() and hasattr(panel, "isOnActiveSpace"):
            try:
                if not panel.isOnActiveSpace():
                    panel.setIgnoresMouseEvents_(True)
                    return
            except Exception:
                pass

        pt = mouse_pt if mouse_pt is not None else A.NSEvent.mouseLocation()
        px, py = float(pt.x), float(pt.y)
        metrics = self._current_island_screen_metrics()
        plan = getattr(self._ui, "_island_layout_plan", None)
        if plan is None:
            plan = compute_notch_layout(
                metrics, state,
                left_wing_need=NOTCH_WING_MIN_W,
                right_wing_need=NOTCH_WING_MIN_W,
                compact_single_need=184.0,
                expanded_content_h=120.0,
            )

        if state == "dormant":
            panel.setIgnoresMouseEvents_(True)
            in_wake = point_in_rect(px, py, plan.wake_screen_rect)
            if in_wake and not getattr(self._ui, "_island_hovered", False):
                self._ui._island_hovered = True
                if getattr(self._ui, "_island_hover_timer", None) is None and getattr(self._ui, "_live_ui", False):
                    self._ui._island_hover_timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                        ISLAND_HOVER_WAKE_SEC, False, lambda _t: self._wake_dormant_if_still_hovered(),
                    )
                    F.NSRunLoop.mainRunLoop().addTimer_forMode_(self._ui._island_hover_timer, F.NSRunLoopCommonModes)
            elif not in_wake and getattr(self._ui, "_island_hovered", False):
                self._ui._island_hovered = False
                timer = getattr(self._ui, "_island_hover_timer", None)
                if timer is not None:
                    timer.invalidate()
                    self._ui._island_hover_timer = None
            return

        inside = point_in_rect(px, py, plan.active_screen_rect)
        panel.setIgnoresMouseEvents_(not inside)
        if inside and not getattr(self._ui, "_island_hovered", False):
            self._on_island_mouse_entered()
        elif not inside and getattr(self._ui, "_island_hovered", False):
            self._on_island_mouse_exited()

    def _reassert_island_space_order(self) -> None:
        self._ui._island_space_timer = None
        panel = getattr(self._ui, "agent_island", None)
        prefs = getattr(self._ui, "agent_preferences", None)
        if panel is None or not panel.isVisible():
            return
        if not bool(getattr(prefs, "island_follow_active_space", True)):
            return
        status_lvl = int(getattr(A, "NSStatusWindowLevel", 25))
        panel.setLevel_(status_lvl + ISLAND_WINDOW_LEVEL_OFFSET)
        panel.orderFrontRegardless()
        self.poll_island_hover_state()

    def on_island_space_changed(self) -> None:
        self._ui._island_fs_cache = None
        self._ui._island_metrics_cache = None
        self._ui._island_layout_plan = None
        self._cancel_space_timer()
        panel = getattr(self._ui, "agent_island", None)
        if (
            panel is not None
            and panel.isVisible()
            and getattr(self._ui, "_island_dormant_woken", False)
            and hasattr(panel, "isOnActiveSpace")
        ):
            try:
                if not panel.isOnActiveSpace():
                    self._ui._island_dormant_woken = False
                    self._ui._island_expanded = False
                    self._ui._island_pinned = False
            except Exception:
                pass
        self.render_agent_island(animate=False, redock=True, reposition=True)
        prefs = getattr(self._ui, "agent_preferences", None)
        if (
            panel is not None
            and panel.isVisible()
            and bool(getattr(prefs, "island_follow_active_space", True))
            and getattr(self._ui, "_live_ui", False)
        ):
            timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                0.25, False, lambda _t: self._reassert_island_space_order(),
            )
            F.NSRunLoop.mainRunLoop().addTimer_forMode_(timer, F.NSRunLoopCommonModes)
            self._ui._island_space_timer = timer

    def _sync_island_settings_checkboxes(self) -> None:
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is None:
            return
        on_val = getattr(A, "NSControlStateValueOn", 1)
        off_val = getattr(A, "NSControlStateValueOff", 0)
        for attr, val in (
            ("agent_island_btn", bool(getattr(prefs, "show_floating_island", True))),
            ("agent_island_follow_space_btn", bool(getattr(prefs, "island_follow_active_space", True))),
            ("agent_island_fullscreen_btn", bool(getattr(prefs, "island_hide_in_fullscreen", False))),
        ):
            btn = getattr(self._ui, attr, None)
            if btn is not None and hasattr(btn, "setState_"):
                btn.setState_(on_val if val else off_val)

    def toggle_island_follow_space_pref(self) -> None:
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is None:
            return
        next_follow = not bool(getattr(prefs, "island_follow_active_space", True))
        self._ui.agent_preferences = replace(prefs, island_follow_active_space=next_follow)
        try:
            self._ui.storage.save_agent_preferences(self._ui.agent_preferences)
        except Exception:
            pass
        if hasattr(self._ui, "agent_monitor") and self._ui.agent_monitor is not None:
            self._ui.agent_monitor.update_preferences(self._ui.agent_preferences)
        self._sync_island_settings_checkboxes()
        self._ui._island_render_sig = None
        self._sync_island_collection_behavior()
        self.render_agent_island(animate=False, redock=True, reposition=True)

    def toggle_island_hide_fullscreen_pref(self) -> None:
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is None:
            return
        next_hide = not bool(getattr(prefs, "island_hide_in_fullscreen", False))
        self._ui.agent_preferences = replace(prefs, island_hide_in_fullscreen=next_hide)
        try:
            self._ui.storage.save_agent_preferences(self._ui.agent_preferences)
        except Exception:
            pass
        if hasattr(self._ui, "agent_monitor") and self._ui.agent_monitor is not None:
            self._ui.agent_monitor.update_preferences(self._ui.agent_preferences)
        self._sync_island_settings_checkboxes()
        self._ui._island_fs_cache = None
        self._ui._island_render_sig = None
        self._sync_island_collection_behavior()
        self.render_agent_island(animate=False, redock=True, reposition=True)

    def _on_island_drag_move(self, target_panel_ax: float, target_panel_ay: float) -> None:
        panel = getattr(self._ui, "agent_island", None)
        plan = getattr(self._ui, "_island_layout_plan", None)
        if panel is None or plan is None or plan.has_notch:
            return
        self._cancel_island_hover_timer()
        self._ui._island_dragging = True
        canvas_h = float(panel.frame().size.height)
        bw = float(plan.body_width)
        bh = float(plan.body_height)
        primary_h = self._primary_screen_height()
        body_ax = float(target_panel_ax) + float(plan.body_x)
        body_ay = float(target_panel_ay) + (canvas_h - float(plan.top_offset) - bh)
        raw_tl_x, raw_tl_y = appkit_origin_to_top_left_pos(body_ax, body_ay, bh, primary_h)

        target_metrics, is_primary = self._screen_metrics_for_point(body_ax + bw * 0.5, body_ay + bh * 0.5)
        work_area = appkit_rect_to_top_left_work_area(target_metrics.visible_frame, primary_h)
        was_engaged = bool(getattr(self._ui, "_island_snap_engaged", False))
        ev = evaluate_top_center_snap(
            raw_tl_x, raw_tl_y, round(bw), round(bh), round(bw),
            work_area, 1.0, was_engaged=was_engaged, is_primary=is_primary,
        )
        self._ui._island_snap_engaged = ev.engaged
        self._ui._island_snap_eval = ev
        disp_body_ax, disp_body_ay = top_left_pos_to_appkit_origin(ev.display_x, ev.display_y, bh, primary_h)
        disp_panel_ax = disp_body_ax - float(plan.body_x)
        disp_panel_ay = disp_body_ay - (canvas_h - float(plan.top_offset) - bh)
        if hasattr(panel, "setFrameOrigin_"):
            panel.setFrameOrigin_(F.NSMakePoint(disp_panel_ax, disp_panel_ay))
        else:
            sz = panel.frame().size
            panel.setFrame_display_(rect(disp_panel_ax, disp_panel_ay, float(sz.width), float(sz.height)), True)
        if ev.engaged != was_engaged:
            view = getattr(self._ui, "island_view", None)
            if view is not None and hasattr(view, "set_snap_highlight"):
                view.set_snap_highlight(ev.engaged)

    def _on_island_drag_end(self) -> None:
        panel = getattr(self._ui, "agent_island", None)
        plan = getattr(self._ui, "_island_layout_plan", None)
        was_engaged = bool(getattr(self._ui, "_island_snap_engaged", False))
        ev = getattr(self._ui, "_island_snap_eval", None)
        self._ui._island_dragging = False
        self._ui._island_snap_engaged = False
        self._ui._island_snap_eval = None
        view = getattr(self._ui, "island_view", None)
        if view is not None and hasattr(view, "set_snap_highlight"):
            view.set_snap_highlight(False)
        prefs = getattr(self._ui, "agent_preferences", None)
        if panel is None or plan is None or plan.has_notch or prefs is None:
            return
        frame = panel.frame()
        canvas_h = float(frame.size.height)
        bw = float(plan.body_width)
        bh = float(plan.body_height)
        primary_h = self._primary_screen_height()
        body_ax = float(frame.origin.x) + float(plan.body_x)
        body_ay = float(frame.origin.y) + (canvas_h - float(plan.top_offset) - bh)
        target_metrics, _ = self._screen_metrics_for_point(body_ax + bw * 0.5, body_ay + bh * 0.5)
        target_display = screen_display_key(target_metrics)
        if was_engaged and ev is not None:
            new_prefs = replace(prefs, island_display=target_display, island_x=None, island_y=None)
            self._save_island_prefs(new_prefs)
            self._ui._island_render_sig = None
            self.render_agent_island(animate=True, redock=True, reposition=True)
            return
        tl_x, tl_y = appkit_origin_to_top_left_pos(body_ax, body_ay, bh, primary_h)
        work_area = appkit_rect_to_top_left_work_area(target_metrics.visible_frame, primary_h)
        clamped_x, clamped_y = clamp_island_position(tl_x, tl_y, round(bw), round(bh), work_area)
        new_prefs = replace(prefs, island_display=target_display, island_x=clamped_x, island_y=clamped_y)
        self._save_island_prefs(new_prefs)
        self._ui._island_render_sig = None
        self.render_agent_island(animate=False, redock=True, reposition=True)

    def set_island_display(self, display_key: str | None) -> None:
        cleaned = display_key.strip() if isinstance(display_key, str) else None
        cleaned = cleaned or None
        prefs = getattr(self._ui, "agent_preferences", None)
        if prefs is None:
            return
        self._save_island_prefs(replace(prefs, island_display=cleaned, island_x=None, island_y=None))
        self._ui._island_metrics_cache = None
        self._ui._island_layout_plan = None
        self._ui._island_render_sig = None
        self.render_agent_island(animate=False, redock=True, reposition=True)

    def toggle_agent_island_pref(self):
        next_show = not self._ui.agent_preferences.show_floating_island
        self._save_island_prefs(replace(
            self._ui.agent_preferences,
            show_floating_island=next_show,
            enabled=True if next_show else self._ui.agent_preferences.enabled,
        ))
        self._sync_island_settings_checkboxes()
        self.render_agent_island(animate=True)

    def open_details_from_island(self):
        self.toggle_agent_island_expanded(False)
        self._ui.show_details()

    def open_agent_settings_from_island(self):
        self.toggle_agent_island_expanded(False)
        self._ui.open_settings("agents")

    def hide_agent_island_pref(self):
        if self._ui.agent_preferences.show_floating_island:
            self.toggle_agent_island_pref()
