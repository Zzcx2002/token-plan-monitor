"""Agent monitoring section rendering for the macOS details window."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from ..agent.presentation import (
    PHASE_TONE_ROLES,
    agent_accessibility_summary,
    agent_summary_pill,
    format_session_meta,
    group_agent_sessions,
    subagent_display_role,
)
from . import motion as M
from . import theme as T
from .agent_widgets import (
    PhaseIndicatorView,
    SubagentBadgeView,
    SubagentBranchRailView,
    measure_label_size,
)
from .controller_base import UiController
from .widgets import (
    SECONDARY,
    FlippedView,
    StatusPill,
    button,
    card_surface,
    label,
    rect,
    text_label,
)


def _phase_color(phase: str):
    tone_role = PHASE_TONE_ROLES.get(phase, "muted")
    return SECONDARY if tone_role == "muted" else T.tone(tone_role)


def _add_meta_label(parent, text: str, x: float, y: float, width: float, fg):
    lbl = text_label(
        parent, text, x, y, max(1, width),
        role="caption", color=fg, numeric=True,
    )
    lbl.setAlignment_(A.NSTextAlignmentRight)
    lbl.setMaximumNumberOfLines_(1)
    lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
    return lbl


class AgentDetailsController(UiController):
    def stop_details_agent_animations(self):
        for ind in getattr(self, "_details_agent_indicators", ()):
            ind.set_phase("none", visible=False)
        if hasattr(self, "_details_agent_indicators"):
            self._details_agent_indicators.clear()

    def _render_details_agents_section(self, content, y, content_width, width):
        snapshot = getattr(self, "agent_snapshot", None)
        if not hasattr(self, "_details_agent_indicators"):
            self._details_agent_indicators = []
        x = T.PAGE_INSET + T.GUTTER
        start_y = y
        y += T.GUTTER

        header_lbl = text_label(content, "本机 Agent 状态", x, y + 1, 140, role="kind", bold=True)
        pill_text, pill_role = agent_summary_pill(snapshot)
        pill = StatusPill.alloc().initWithFrame_(rect(x + 120, y, 80, 20))
        pill.set_status(pill_text, pill_role)
        pill_x = x + header_lbl.intrinsicContentSize().width + 10
        pill.setFrameOrigin_(F.NSMakePoint(pill_x, y))
        content.addSubview_(pill)
        pill.set_pulsing(pill_role == "warning" and self.details.isVisible())

        config_btn = button(
            content, "配置…", x + width - 64, y - 2, 64,
            self.actions, "open-agents-settings", bezel="recessed", height=24,
        )
        config_btn.setFont_(T.sized_font(11.5, "medium"))
        config_btn.setAccessibilityLabel_("配置 Agent 运行提示")
        y += max(24, header_lbl.frame().size.height) + 6

        groups = group_agent_sessions(snapshot, include_idle=False)
        collapsed_groups = getattr(self, "collapsed_agent_groups", set())
        just_toggled = getattr(self, "_just_toggled_agent_group", None)
        if hasattr(self, "_just_toggled_agent_group"):
            self._just_toggled_agent_group = None
        is_live_details = bool(self.details.isVisible() and getattr(self, "_live_ui", False))

        if not groups:
            y += label(
                content,
                "未检测到活跃 Agent · 可在设置中配置 Claude Code Hook 获取精确进度与审批提醒",
                x, y, width, role="detail", color=SECONDARY,
            ) + T.GUTTER
        else:
            for index, group in enumerate(groups[:6]):
                if index:
                    T.surface(content, x, y, width, T.SEAM_HEIGHT, fill="seam")
                    y += T.SEAM_HEIGHT + 6

                if group.parent is None:
                    y = self._render_agent_orphan_row(content, x, y, width, group.subagents[0])
                    continue

                y = self._render_agent_parent_row(
                    content, x, y, width, group,
                    collapsed_groups, is_live_details, just_toggled,
                )
                if group.subagents and group.group_key not in collapsed_groups:
                    y = self._render_agent_sub_rows(
                        content, x, y, width, group, is_live_details, just_toggled,
                    )
                else:
                    y += 2

            if len(groups) > 6:
                y += label(
                    content, f"另有 {len(groups) - 6} 组会话未展开", x, y, width,
                    role="caption", color=SECONDARY,
                ) + 4
            y += 4

        card = card_surface(content, start_y, max(1, content_width - T.PAGE_INSET), y - start_y, x=T.PAGE_INSET)
        card.setAccessibilityLabel_(agent_accessibility_summary(snapshot))
        return y + T.GROUP_GAP

    def _render_agent_orphan_row(self, content, x: float, y: float, width: float, sub) -> float:
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(x, y + 3, 14, 14))
        ind.set_phase(sub.phase, visible=self.details.isVisible(), animate=False)
        content.addSubview_(ind)
        self._details_agent_indicators.append(ind)

        name_lbl = text_label(content, sub.label, x + 20, y + 1, 96, role="body", bold=True)
        name_lbl.setMaximumNumberOfLines_(1)
        name_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        role_badge = SubagentBadgeView.alloc().initWithFrame_(rect(x + 118, y + 2, 72, 17))
        rw = role_badge.set_role(subagent_display_role(sub), max_width=108.0)
        name_w = min(112.0, max(44.0, measure_label_size(name_lbl, pad_x=4.0)[0]))
        name_lbl.setFrameSize_(F.NSMakeSize(name_w, name_lbl.frame().size.height))
        badge_x = x + 20 + name_w + 6.0
        role_badge.setFrame_(rect(badge_x, y + 2, rw, 17.0))
        content.addSubview_(role_badge)

        meta_x = badge_x + rw + 8.0
        meta_lbl = _add_meta_label(
            content, format_session_meta(sub, include_source=True),
            meta_x, y + 2, x + width - meta_x, _phase_color(sub.phase),
        )
        return y + max(22, meta_lbl.frame().size.height) + 6

    def _render_agent_parent_row(
        self, content, x: float, y: float, width: float, group,
        collapsed_groups, is_live_details: bool, just_toggled,
    ) -> float:
        session = group.parent
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(x, y + 3, 14, 14))
        ind.set_phase(session.phase, visible=self.details.isVisible(), animate=False)
        content.addSubview_(ind)
        self._details_agent_indicators.append(ind)

        name_lbl = text_label(content, session.label, x + 20, y + 1, 112, role="body", bold=True)
        name_lbl.setMaximumNumberOfLines_(1)
        name_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        meta_start_x = x + 134
        if group.subagents:
            is_expanded = group.group_key not in collapsed_groups
            name_w = min(116.0, max(44.0, measure_label_size(name_lbl, pad_x=4.0)[0]))
            name_lbl.setFrameSize_(F.NSMakeSize(name_w, name_lbl.frame().size.height))
            toggle_x = x + 20 + name_w + 6.0
            sub_badge = SubagentBadgeView.alloc().initWithFrame_(rect(toggle_x, y + 1.5, 58, 18))
            bw = sub_badge.set_count(
                len(group.subagents),
                animate=False,
                on_click=lambda gk=group.group_key: self.toggle_agent_group_collapse(gk),
                collapsible=True,
                expanded=is_expanded,
            )
            sub_badge.setFrame_(rect(toggle_x, y + 1.5, bw, 18.0))
            sub_badge.setAccessibilityLabel_(
                f"{'收起' if is_expanded else '展开'} {session.label} 的 {len(group.subagents)} 个子代理"
            )
            content.addSubview_(sub_badge)
            if is_live_details and just_toggled == (group.group_key, is_expanded):
                M.animate_chevron_rotate(sub_badge._chevron.layer(), expanded=is_expanded)
            meta_start_x = toggle_x + bw + 8.0

        meta_lbl = _add_meta_label(
            content, format_session_meta(session, include_source=True),
            meta_start_x, y + 2, x + width - meta_start_x, _phase_color(session.phase),
        )
        return y + max(22, meta_lbl.frame().size.height) + 4

    def _render_agent_sub_rows(
        self, content, x: float, y: float, width: float, group,
        is_live_details: bool, just_toggled,
    ) -> float:
        shown_subs = group.subagents[:6]
        row_h = 24.0
        extra_sub_h = 18.0 if len(group.subagents) > 6 else 0.0
        sub_wrap_h = len(shown_subs) * row_h + extra_sub_h
        sub_wrap = FlippedView.alloc().initWithFrame_(rect(x, y, width, sub_wrap_h))
        sub_wrap.setWantsLayer_(True)
        content.addSubview_(sub_wrap)

        sub_y = 0.0
        for sub_idx, sub in enumerate(shown_subs):
            rail = SubagentBranchRailView.alloc().initWithFrame_(rect(6.0, sub_y, 16.0, row_h))
            rail.configure(has_more_siblings=(sub_idx < len(shown_subs) - 1), elbow_y=row_h * 0.5)
            sub_wrap.addSubview_(rail)

            row_bg = T.surface(
                sub_wrap, 22.0, sub_y + 1.0, max(1, width - 22.0), row_h - 2.0,
                fill="subagent-tint" if sub.phase != "waiting_approval" else "warning-tint",
                corner=6, behind=False,
            )
            sub_ind = PhaseIndicatorView.alloc().initWithFrame_(rect(6.0, 5.0, 12.0, 12.0))
            sub_ind.set_phase(sub.phase, visible=self.details.isVisible(), animate=False)
            row_bg.addSubview_(sub_ind)
            self._details_agent_indicators.append(sub_ind)

            role_badge = SubagentBadgeView.alloc().initWithFrame_(rect(22.0, 2.5, 84.0, 17.0))
            rw = role_badge.set_role(subagent_display_role(sub), max_width=108.0)
            role_badge.setFrame_(rect(22.0, 2.5, rw, 17.0))
            row_bg.addSubview_(role_badge)

            sub_mx = 22.0 + rw + 8.0
            _add_meta_label(
                row_bg, format_session_meta(sub, include_source=True),
                sub_mx, 3.0, row_bg.frame().size.width - sub_mx - 8.0, _phase_color(sub.phase),
            )
            sub_y += row_h

        if len(group.subagents) > 6:
            text_label(
                sub_wrap, f"另有 {len(group.subagents) - 6} 个子代理未展开",
                24.0, sub_y + 1.0, max(1, width - 24.0), role="caption", color=SECONDARY,
            )
        if is_live_details and just_toggled == (group.group_key, True):
            M.animate_disclosure_reveal(sub_wrap.layer(), opening=True)
        return y + sub_wrap_h + 4
