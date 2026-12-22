"""Agent monitoring section rendering for the macOS details window."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from ..agent.presentation import (
    PHASE_PRIORITY,
    PHASE_TONE_ROLES,
    agent_accessibility_summary,
    agent_summary_pill,
    format_session_meta,
    group_agent_sessions,
    subagent_display_role,
)
from ..core.brand_icons import agent_brand_icon
from . import motion as M
from . import theme as T
from .agent_widgets import (
    PhaseIndicatorView,
    SubagentBadgeView,
    SubagentBranchRailView,
    measure_label_size,
)
from .brand_icons import add_brand_icon
from .controller_base import UiController
from .widgets import (
    SECONDARY,
    FlippedView,
    FocusButton,
    StatusPill,
    button,
    card_surface,
    label,
    rect,
    text_label,
)

DETAILS_MAX_DEFAULT_GROUPS = 24
DETAILS_MAX_DEFAULT_SUBAGENTS = 12


def _phase_color(phase: str):
    tone_role = PHASE_TONE_ROLES.get(phase, "muted")
    return SECONDARY if tone_role == "muted" else T.tone(tone_role)


def _add_meta_label(parent, text: str, x: float, y: float, width: float, fg):
    safe_w = max(1.0, float(width))
    lbl = text_label(
        parent, text, x, y, safe_w,
        role="caption", color=fg, numeric=True,
    )
    lbl.setAlignment_(A.NSTextAlignmentRight)
    lbl.setUsesSingleLineMode_(False)
    lbl.setMaximumNumberOfLines_(0)
    lbl.setLineBreakMode_(A.NSLineBreakByWordWrapping)
    bounds = lbl.attributedStringValue().boundingRectWithSize_options_(
        F.NSMakeSize(safe_w, 100000.0),
        A.NSStringDrawingUsesLineFragmentOrigin | A.NSStringDrawingUsesFontLeading,
    )
    h = max(15.0, float(bounds.size.height) + 4.0)
    lbl.setFrame_(rect(x, y, safe_w, h))
    return lbl


class _AgentGroupsToggleTarget(F.NSObject):
    """Objective-C action target toggling expanded state for >24 groups or >12 subagents."""

    def initWithController_(self, ctrl):
        self = self.init()
        if self is None:
            return None
        self._ctrl = ctrl
        return self

    def toggleAllGroups_(self, _sender):
        if self._ctrl is not None:
            self._ctrl.toggle_all_agent_groups()

    def toggleSubagentGroup_(self, sender):
        if self._ctrl is not None and sender is not None and hasattr(sender, "identifier"):
            ident = str(sender.identifier() or "")
            if ident.startswith("toggle-subagents:"):
                self._ctrl.toggle_subagent_group_expand(ident[len("toggle-subagents:"):])


class AgentDetailsController(UiController):
    @staticmethod
    def _agent_details_signature(
        snapshot,
        collapsed_groups,
        *,
        enabled: bool = True,
        expanded_all: bool = False,
        expanded_subagent_groups=(),
    ):
        if snapshot is None:
            return None
        return (
            bool(enabled),
            tuple(
                (
                    s.session_key,
                    s.label,
                    s.phase,
                    s.is_subagent,
                    s.parent_session_id,
                    s.subagent_id,
                    s.subagent_type,
                    s.source,
                    getattr(s, "host_app", ""),
                    getattr(s, "workspace_label", ""),
                    s.started_at,
                )
                for s in snapshot.sessions
            ),
            tuple(sorted(collapsed_groups)),
            bool(expanded_all),
            tuple(sorted(expanded_subagent_groups)),
        )

    def _rerender_preserving_scroll(self, focus: str) -> None:
        scroll = getattr(self._ui, "details_scroll", None)
        saved_origin = None
        if scroll is not None and hasattr(scroll, "contentView"):
            clip = scroll.contentView()
            if clip is not None:
                orig = clip.bounds().origin
                saved_origin = (float(orig.x), float(orig.y))
        if hasattr(self._ui, "details_ctrl"):
            self._ui.details_ctrl.render_details_document(focus=focus)
        if saved_origin is not None and scroll is not None and hasattr(scroll, "contentView"):
            clip = scroll.contentView()
            doc = scroll.documentView()
            if clip is not None and doc is not None:
                max_y = max(0.0, float(doc.frame().size.height) - float(clip.bounds().size.height))
                clip.scrollToPoint_(F.NSMakePoint(saved_origin[0], min(saved_origin[1], max_y)))
                scroll.reflectScrolledClipView_(clip)

    def toggle_all_agent_groups(self) -> None:
        current = bool(getattr(self._ui, "_agent_groups_expanded_all", False))
        self._ui._agent_groups_expanded_all = not current
        self._rerender_preserving_scroll("toggle-agent-groups")

    def toggle_subagent_group_expand(self, group_key: str) -> None:
        exp = getattr(self._ui, "_expanded_subagent_groups", None)
        if not isinstance(exp, set):
            exp = set()
            self._ui._expanded_subagent_groups = exp
        if group_key in exp:
            exp.remove(group_key)
        else:
            exp.add(group_key)
        self._rerender_preserving_scroll(f"toggle-subagents:{group_key}")

    def stop_details_agent_animations(self):
        for ind in getattr(self._ui, "_details_agent_indicators", ()):
            ind.set_phase("none", visible=False)
        if hasattr(self._ui, "_details_agent_indicators"):
            self._ui._details_agent_indicators.clear()
        if hasattr(self._ui, "_details_agent_meta_bindings"):
            self._ui._details_agent_meta_bindings.clear()
        if hasattr(self._ui, "_details_agent_waiting_labels"):
            self._ui._details_agent_waiting_labels.clear()
        self._ui._details_doc_sig = None

    def refresh_agent_details_clock(self, now=None) -> None:
        details = getattr(self._ui, "details", None)
        if details is None or not details.isVisible():
            return
        bindings = getattr(self._ui, "_details_agent_meta_bindings", None)
        if not bindings:
            return
        waiting_ids = getattr(self._ui, "_details_agent_waiting_labels", ())
        snap = getattr(self._ui, "agent_snapshot", None)
        by_key = {s.session_key: s for s in (getattr(snap, "sessions", ()) or ())}
        for idx, (meta_lbl, session) in enumerate(bindings):
            latest = by_key.get(session.session_key, session)
            if latest is not session:
                bindings[idx] = (meta_lbl, latest)
            elif latest.phase not in ("running", "waiting_approval"):
                continue
            text = format_session_meta(
                latest,
                include_source=True,
                waiting_for_subagents=(id(meta_lbl) in waiting_ids),
                now=now,
            )
            if str(meta_lbl.stringValue()) != text:
                meta_lbl.setStringValue_(text)

    def _render_details_agents_section(self, content, y, content_width, width, *, visible=None):
        is_visible = self._ui.details.isVisible() if visible is None else bool(visible)
        snapshot = getattr(self._ui, "agent_snapshot", None)
        if not hasattr(self._ui, "_details_agent_indicators"):
            self._ui._details_agent_indicators = []
        self._ui._details_agent_meta_bindings = []
        self._ui._details_agent_waiting_labels = set()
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
        pill.set_pulsing(pill_role in ("info", "subagent", "warning") and is_visible)
        if not hasattr(self._ui, "_details_document_pills"):
            self._ui._details_document_pills = []
        self._ui._details_document_pills.append(pill)

        config_btn = button(
            content, "配置…", x + width - 64, y - 2, 64,
            self._ui.actions, "open-agents-settings", bezel="recessed", height=24,
        )
        config_btn.setFont_(T.sized_font(11.5, "medium"))
        config_btn.setAccessibilityLabel_("配置 Agent 运行提示")
        y += max(24, header_lbl.frame().size.height) + 6

        groups = group_agent_sessions(snapshot, include_idle=True)
        collapsed_groups = getattr(self._ui, "collapsed_agent_groups", set())
        just_toggled = getattr(self._ui, "_just_toggled_agent_group", None)
        if hasattr(self._ui, "_just_toggled_agent_group"):
            self._ui._just_toggled_agent_group = None
        is_live_details = bool(is_visible and getattr(self._ui, "_live_ui", False))

        if not groups:
            y += label(
                content,
                "未检测到活跃 Agent · 可在设置中配置 Claude Code Hook 获取精确进度与审批提醒",
                x, y, width, role="detail", color=SECONDARY,
            ) + T.GUTTER
        else:
            expanded_all = bool(getattr(self._ui, "_agent_groups_expanded_all", False))
            expanded_subs = getattr(self._ui, "_expanded_subagent_groups", set())
            visible_groups = groups if expanded_all else groups[:DETAILS_MAX_DEFAULT_GROUPS]
            for index, group in enumerate(visible_groups):
                if index:
                    T.surface(content, x, y, width, T.SEAM_HEIGHT, fill="seam")
                    y += T.SEAM_HEIGHT + 6

                if group.parent is None:
                    subs_exp = group.group_key in expanded_subs
                    shown_orphans = group.subagents if subs_exp else group.subagents[:DETAILS_MAX_DEFAULT_SUBAGENTS]
                    for sub in shown_orphans:
                        y = self._render_agent_orphan_row(
                            content, x, y, width, group, sub, visible=is_visible,
                        )
                    if len(group.subagents) > DETAILS_MAX_DEFAULT_SUBAGENTS:
                        y = self._add_subagent_expand_button(
                            content, x + 20.0, y, group.group_key,
                            len(group.subagents) - DETAILS_MAX_DEFAULT_SUBAGENTS, subs_exp,
                        )
                    continue

                y = self._render_agent_parent_row(
                    content, x, y, width, group,
                    collapsed_groups, is_live_details, just_toggled, visible=is_visible,
                )
                if group.subagents and group.group_key not in collapsed_groups:
                    y = self._render_agent_sub_rows(
                        content, x, y, width, group, is_live_details, just_toggled, visible=is_visible,
                    )
                else:
                    y += 2

            if len(groups) > DETAILS_MAX_DEFAULT_GROUPS:
                toggle_target = self._ensure_toggle_target()
                toggle_title = "收起" if expanded_all else f"展开全部 (+{len(groups) - DETAILS_MAX_DEFAULT_GROUPS})"
                toggle_w = 72.0 if expanded_all else 128.0
                toggle_btn = FocusButton.alloc().initWithFrame_(rect(x, y + 2, toggle_w, 24))
                toggle_btn.setTitle_(toggle_title)
                toggle_btn.setFont_(T.sized_font(11.5, "medium"))
                toggle_btn.setBezelStyle_(A.NSBezelStyleRecessed)
                toggle_btn.setTarget_(toggle_target)
                toggle_btn.setAction_("toggleAllGroups:")
                toggle_btn.setIdentifier_("toggle-agent-groups")
                toggle_btn.setAccessibilityLabel_(toggle_title)
                content.addSubview_(toggle_btn)
                y += 30
            y += 4

        card = card_surface(content, start_y, max(1, content_width - T.PAGE_INSET), y - start_y, x=T.PAGE_INSET)
        card.setAccessibilityLabel_(agent_accessibility_summary(snapshot))
        return y + T.GROUP_GAP

    def _render_agent_orphan_row(
        self, content, x: float, y: float, width: float, group, sub, *, visible: bool = True,
    ) -> float:
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(x, y + 3, 14, 14))
        ind.set_phase(sub.phase, visible=visible, animate=False, is_subagent=True)
        content.addSubview_(ind)
        self._ui._details_agent_indicators.append(ind)

        b_icon = add_brand_icon(content, agent_brand_icon(sub.agent_id), x + 19, y + 3, 14)
        name_x = x + 37 if b_icon is not None else x + 20
        name_lbl = text_label(content, group.parent_title(), name_x, y + 1, 96, role="body", bold=True)
        name_lbl.setMaximumNumberOfLines_(1)
        name_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        role_badge = SubagentBadgeView.alloc().initWithFrame_(rect(x + 118, y + 2, 72, 17))
        rw = role_badge.set_role(
            subagent_display_role(sub),
            max_width=108.0,
            warning=(sub.phase == "waiting_approval"),
        )
        name_w = min(112.0, max(44.0, measure_label_size(name_lbl, pad_x=4.0)[0]))
        name_lbl.setFrameSize_(F.NSMakeSize(name_w, name_lbl.frame().size.height))
        badge_x = name_x + name_w + 6.0
        role_badge.setFrame_(rect(badge_x, y + 2, rw, 17.0))
        content.addSubview_(role_badge)

        meta_x = badge_x + rw + 8.0
        if (getattr(group, "host_app", "") == "orca" or getattr(sub, "host_app", "") == "orca") and (
            x + width - (badge_x + rw + 6.0)
        ) >= 100.0:
            ox_pill = badge_x + rw + 6.0
            orca_w = 48.0
            orca_pill = T.surface(
                content, ox_pill, y + 1.5, orca_w, 17.0,
                fill="well-inset", corner="pill", border="hairline", border_width=0.5, behind=False,
            )
            add_brand_icon(orca_pill, "orca", 4.5, 3.5, 10.0)
            olbl = text_label(orca_pill, "Orca", 16.5, 1.0, 28.0, size=9.5, color=SECONDARY)
            olbl.setMaximumNumberOfLines_(1)
            olbl.setLineBreakMode_(A.NSLineBreakByClipping)
            meta_x = ox_pill + orca_w + 8.0
        meta_lbl = _add_meta_label(
            content, format_session_meta(sub, include_source=True),
            meta_x, y + 2, x + width - meta_x, _phase_color(sub.phase),
        )
        self._ui._details_agent_meta_bindings.append((meta_lbl, sub))
        return y + max(22, meta_lbl.frame().size.height) + 6

    def _render_agent_parent_row(
        self, content, x: float, y: float, width: float, group,
        collapsed_groups, is_live_details: bool, just_toggled, *, visible: bool = True,
    ) -> float:
        session = group.parent
        is_expanded = group.group_key not in collapsed_groups
        promoted_collapsed = bool(
            group.subagents
            and not is_expanded
            and PHASE_PRIORITY.get(group.effective_phase, 99) < PHASE_PRIORITY.get(session.phase, 99)
        )
        display_phase = group.effective_phase if promoted_collapsed else session.phase
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(x, y + 3, 14, 14))
        ind.set_phase(
            display_phase,
            visible=visible,
            animate=False,
            is_subagent=promoted_collapsed,
        )
        content.addSubview_(ind)
        self._ui._details_agent_indicators.append(ind)

        b_icon = add_brand_icon(content, agent_brand_icon(session.agent_id), x + 19, y + 3, 14)
        name_x = x + 37 if b_icon is not None else x + 20
        name_lbl = text_label(content, group.parent_title(), name_x, y + 1, 128, role="body", bold=True)
        name_lbl.setMaximumNumberOfLines_(1)
        name_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        meta_start_x = name_x + 130
        if group.subagents:
            name_w = min(132.0, max(44.0, measure_label_size(name_lbl, pad_x=4.0)[0]))
            name_lbl.setFrameSize_(F.NSMakeSize(name_w, name_lbl.frame().size.height))
            main_x = name_x + name_w + 6.0
            main_w = 22.0
            main_pill = T.surface(content, main_x, y + 1.5, main_w, 17.0, fill="info-tint", corner="pill", behind=False)
            main_lbl = text_label(main_pill, "主", 0.0, 1.5, main_w, size=10.0, bold=True, color=T.tone("info"))
            main_lbl.setAlignment_(A.NSTextAlignmentCenter)
            main_lbl.setMaximumNumberOfLines_(1)
            toggle_x = main_x + main_w + 5.0
            sub_badge = SubagentBadgeView.alloc().initWithFrame_(rect(toggle_x, y + 1.5, 58, 18))
            bw = sub_badge.set_count(
                len(group.subagents),
                animate=False,
                on_click=lambda gk=group.group_key: self._ui.toggle_agent_group_collapse(gk),
                collapsible=True,
                expanded=is_expanded,
                warning=any(s.phase == "waiting_approval" for s in group.subagents),
            )
            sub_badge.setFrame_(rect(toggle_x, y + 1.5, bw, 18.0))
            sub_badge.setAccessibilityLabel_(
                f"{'收起' if is_expanded else '展开'} {group.parent_title()} 的 {len(group.subagents)} 个子代理"
            )
            content.addSubview_(sub_badge)
            if is_live_details and just_toggled == (group.group_key, is_expanded):
                M.animate_chevron_rotate(sub_badge._chevron.layer(), expanded=is_expanded)
            meta_start_x = toggle_x + bw + 8.0
        if getattr(group, "host_app", "") == "orca":
            if not group.subagents:
                measured_w = min(128.0, max(44.0, measure_label_size(name_lbl, pad_x=4.0)[0]))
                ox_pill = name_x + measured_w + 6.0
            else:
                measured_w = None
                ox_pill = meta_start_x - 2.0
            if (x + width - ox_pill) >= 100.0:
                if measured_w is not None:
                    name_lbl.setFrameSize_(F.NSMakeSize(measured_w, name_lbl.frame().size.height))
                orca_w = 48.0
                orca_pill = T.surface(
                    content, ox_pill, y + 1.5, orca_w, 17.0,
                    fill="well-inset", corner="pill", border="hairline", border_width=0.5, behind=False,
                )
                add_brand_icon(orca_pill, "orca", 4.5, 3.5, 10.0)
                olbl = text_label(orca_pill, "Orca", 16.5, 1.0, 28.0, size=9.5, color=SECONDARY)
                olbl.setMaximumNumberOfLines_(1)
                olbl.setLineBreakMode_(A.NSLineBreakByClipping)
                meta_start_x = ox_pill + orca_w + 8.0

        meta_lbl = _add_meta_label(
            content, format_session_meta(session, include_source=True, waiting_for_subagents=group.parent_waiting_subagents),
            meta_start_x, y + 2, x + width - meta_start_x, _phase_color(session.phase),
        )
        self._ui._details_agent_meta_bindings.append((meta_lbl, session))
        if group.parent_waiting_subagents:
            self._ui._details_agent_waiting_labels.add(id(meta_lbl))
        return y + max(22, meta_lbl.frame().size.height) + 4

    def _ensure_toggle_target(self):
        toggle_target = getattr(self._ui, "_agent_groups_toggle_target", None)
        if toggle_target is None:
            toggle_target = _AgentGroupsToggleTarget.alloc().initWithController_(self)
            self._ui._agent_groups_toggle_target = toggle_target
        return toggle_target

    def _add_subagent_expand_button(
        self, parent, x: float, y: float, group_key: str, remaining: int, expanded: bool,
    ) -> float:
        title = "收起子代理 ▴" if expanded else f"展开其余 {remaining} 个子代理 ▾"
        btn_w = 104.0 if expanded else 172.0
        btn = FocusButton.alloc().initWithFrame_(rect(x, y + 2.0, btn_w, 22.0))
        btn.setTitle_(title)
        btn.setFont_(T.sized_font(11.0, "medium"))
        btn.setBezelStyle_(A.NSBezelStyleRecessed)
        btn.setTarget_(self._ensure_toggle_target())
        btn.setAction_("toggleSubagentGroup:")
        btn.setIdentifier_(f"toggle-subagents:{group_key}")
        btn.setAccessibilityLabel_(title)
        parent.addSubview_(btn)
        return y + 26.0

    def _render_agent_sub_rows(
        self, content, x: float, y: float, width: float, group,
        is_live_details: bool, just_toggled, *, visible: bool = True,
    ) -> float:
        expanded_subs = getattr(self._ui, "_expanded_subagent_groups", set())
        subs_exp = group.group_key in expanded_subs
        shown_subs = group.subagents if subs_exp else group.subagents[:DETAILS_MAX_DEFAULT_SUBAGENTS]
        sub_wrap = FlippedView.alloc().initWithFrame_(rect(x, y, width, 24.0))
        sub_wrap.setWantsLayer_(True)
        content.addSubview_(sub_wrap)

        sub_y = 0.0
        bg_w = max(1.0, width - 22.0)
        for sub_idx, sub in enumerate(shown_subs):
            fill_role = (
                "warning-tint" if sub.phase == "waiting_approval"
                else ("waiting-tint" if sub.phase == "waiting" else "subagent-tint")
            )
            row_bg = T.surface(sub_wrap, 22.0, sub_y + 1.0, bg_w, 22.0, fill=fill_role, corner=6, behind=False)
            sub_ind = PhaseIndicatorView.alloc().initWithFrame_(rect(6.0, 5.0, 12.0, 12.0))
            sub_ind.set_phase(sub.phase, visible=visible, animate=False, is_subagent=True)
            row_bg.addSubview_(sub_ind)
            self._ui._details_agent_indicators.append(sub_ind)

            b_icon = add_brand_icon(row_bg, agent_brand_icon(sub.agent_id), 21.0, 4.5, 12.0)
            role_x = 36.0 if b_icon is not None else 22.0
            role_badge = SubagentBadgeView.alloc().initWithFrame_(rect(role_x, 2.5, 84.0, 17.0))
            rw = role_badge.set_role(
                subagent_display_role(sub),
                max_width=108.0,
                warning=(sub.phase == "waiting_approval"),
            )
            role_badge.setFrame_(rect(role_x, 2.5, rw, 17.0))
            row_bg.addSubview_(role_badge)

            sub_mx = role_x + rw + 8.0
            meta_lbl = _add_meta_label(
                row_bg, format_session_meta(sub, include_source=True),
                sub_mx, 3.0, max(44.0, bg_w - sub_mx - 8.0), _phase_color(sub.phase),
            )
            # Dynamic row height from wrapped meta text height (fixes 24.0pt vertical clipping).
            row_h = max(24.0, float(meta_lbl.frame().size.height) + 8.0)
            row_bg.setFrame_(rect(22.0, sub_y + 1.0, bg_w, row_h - 2.0))
            rail = SubagentBranchRailView.alloc().initWithFrame_(rect(6.0, sub_y, 16.0, row_h))
            rail.configure(has_more_siblings=(sub_idx < len(shown_subs) - 1), elbow_y=min(12.0, row_h * 0.5))
            sub_wrap.addSubview_(rail)
            self._ui._details_agent_meta_bindings.append((meta_lbl, sub))
            sub_y += row_h

        if len(group.subagents) > DETAILS_MAX_DEFAULT_SUBAGENTS:
            sub_y = self._add_subagent_expand_button(
                sub_wrap, 24.0, sub_y, group.group_key,
                len(group.subagents) - DETAILS_MAX_DEFAULT_SUBAGENTS, subs_exp,
            )
        sub_wrap.setFrame_(rect(x, y, width, max(24.0, sub_y)))
        if is_live_details and just_toggled == (group.group_key, True):
            M.animate_disclosure_reveal(sub_wrap.layer(), opening=True)
        return y + max(24.0, sub_y) + 4
