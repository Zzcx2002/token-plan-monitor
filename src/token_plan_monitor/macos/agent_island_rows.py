"""Expanded row renderers for macOS floating Agent Island."""
from __future__ import annotations

import AppKit as A

from ..agent.presentation import (
    PHASE_TONE_ROLES,
    SOURCE_LABELS,
    format_elapsed,
    session_status_text,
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
from .widgets import SECONDARY, FlippedView, rect, text_label


class AgentIslandRowsMixin:
    """Mixin providing expanded parent, subagent, and orphan row rendering for AgentIsland."""

    @staticmethod
    def _island_row_meta(session, *, waiting_for_subagents: bool = False) -> tuple[str, str, object]:
        phase_text = session_status_text(session, waiting_for_subagents=waiting_for_subagents)
        tone_role = PHASE_TONE_ROLES.get(session.phase, "muted")
        fg = SECONDARY if tone_role == "muted" else T.tone(tone_role)
        right_lbl_text = format_elapsed(session.started_at) if session.phase in ("running", "waiting_approval") else ""
        if not right_lbl_text:
            right_lbl_text = SOURCE_LABELS.get(session.source, "")
        return phase_text, right_lbl_text, fg

    def _track_row_elapsed(self, lbl, prefix: str, session, *, started_at=None) -> None:
        ts = started_at if started_at is not None else session.started_at
        if session.phase in ("running", "waiting_approval") and ts is not None:
            if not hasattr(self._ui, "_island_row_elapsed_labels"):
                self._ui._island_row_elapsed_labels = []
            self._ui._island_row_elapsed_labels.append((lbl, prefix, ts))

    def _render_island_parent_row(self, ry: float, row_w: float, grp, session, *, visible: bool) -> float:
        phase_text, right_lbl_text, fg = self._island_row_meta(
            session, waiting_for_subagents=grp.parent_waiting_subagents,
        )
        row_card = T.surface(
            self._ui.island_rows_container, 0, ry, row_w, 28.0,
            fill="slot", corner=8, border="hairline", border_width=0.5, behind=False,
        )
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(8, 7, 14, 14))
        ind.set_phase(session.phase, visible=visible, animate=False)
        row_card.addSubview_(ind)
        self._ui._island_row_indicators.append(ind)

        b_icon = add_brand_icon(row_card, agent_brand_icon(session.agent_id), 26, 7.5, 13, force_dark=True)
        title_x = 43.0 if b_icon is not None else 27.0
        avail_total = max(40.0, row_w - title_x - 8.0)

        meta_text = f"{phase_text}" + (f" · {right_lbl_text}" if right_lbl_text else "")
        meta_lbl = text_label(
            row_card, meta_text, 0.0, 6.0, 200.0, size=10.5, color=fg, numeric=True,
        )
        meta_lbl.setAlignment_(A.NSTextAlignmentRight)
        meta_lbl.setMaximumNumberOfLines_(1)
        meta_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        meta_nat_w, _ = measure_label_size(meta_lbl, pad_x=4.0)
        min_meta_w = min(meta_nat_w, max(56.0, avail_total * 0.36))

        sub_badge = None
        sub_bw = 0.0
        sub_extra = 0.0
        if grp.subagents:
            sub_badge = SubagentBadgeView.alloc().initWithFrame_(rect(0, 5, 32, 18))
            sub_bw = sub_badge.set_count(len(grp.subagents), animate=False)
            sub_extra = sub_bw + 4.0

        title_lbl = text_label(row_card, grp.parent_title(), title_x, 5.0, avail_total, size=11.5, bold=True)
        title_lbl.setMaximumNumberOfLines_(1)
        title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        title_nat_w, _ = measure_label_size(title_lbl, pad_x=4.0)
        max_title_w = max(40.0, avail_total - sub_extra - min_meta_w - 6.0)
        title_w = min(max_title_w, max(40.0, title_nat_w))
        title_lbl.setFrame_(rect(title_x, 5.0, title_w, 18.0))

        right_x = title_x + title_w + 4.0
        if sub_badge is not None:
            sub_badge.setFrame_(rect(right_x, 5.0, sub_bw, 18.0))
            row_card.addSubview_(sub_badge)
            right_x += sub_bw + 6.0
        if getattr(grp, "host_app", "") == "orca":
            orca_w = 46.0
            if (row_w - 8.0) - (right_x + orca_w + 6.0) >= min_meta_w:
                orca_pill = T.surface(
                    row_card, right_x, 6.0, orca_w, 16.0,
                    fill="slot-active", corner="pill", border="hairline", border_width=0.5, behind=False,
                )
                add_brand_icon(orca_pill, "orca", 4.0, 3.0, 10.0, force_dark=True)
                olbl = text_label(orca_pill, "Orca", 16.0, 1.0, 27.0, size=9.0, color=SECONDARY)
                olbl.setMaximumNumberOfLines_(1)
                olbl.setLineBreakMode_(A.NSLineBreakByClipping)
                right_x += orca_w + 6.0

        meta_lbl.setFrame_(rect(right_x, 6.0, max(40.0, row_w - right_x - 8.0), 16.0))
        self._track_row_elapsed(meta_lbl, phase_text, session)
        self._ui._island_rows_views.append(row_card)
        return ry + 32.0

    def _render_island_idle_row(self, ry: float, row_w: float) -> float:
        row_card = T.surface(
            self._ui.island_rows_container, 0, ry, row_w, 28.0,
            fill="slot", corner=8, border="hairline", border_width=0.5, behind=False,
        )
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(8, 7, 14, 14))
        ind.set_phase("idle", visible=True, animate=False)
        row_card.addSubview_(ind)
        self._ui._island_row_indicators.append(ind)

        title_lbl = text_label(
            row_card, "当前无活跃 Agent", 27, 5, max(120.0, row_w - 130.0), size=11.5, bold=True,
        )
        title_lbl.setMaximumNumberOfLines_(1)
        title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        hint_lbl = text_label(
            row_card, "悬停刘海唤醒", max(120.0, row_w - 102.0), 6.5, 94.0,
            size=10.0, color=SECONDARY,
        )
        hint_lbl.setAlignment_(A.NSTextAlignmentRight)
        hint_lbl.setMaximumNumberOfLines_(1)
        self._ui._island_rows_views.append(row_card)
        return ry + 32.0

    def _render_island_subagent_row(
        self, ry: float, row_w: float, session, *,
        has_more_siblings: bool, visible: bool, animate_delay: float | None,
    ) -> float:
        phase_text, right_lbl_text, _ = self._island_row_meta(session)
        row_wrap = FlippedView.alloc().initWithFrame_(rect(0, ry - 2.0, row_w, 26.0))
        row_wrap.setWantsLayer_(True)
        self._ui.island_rows_container.addSubview_(row_wrap)

        rail = SubagentBranchRailView.alloc().initWithFrame_(rect(6.0, 0.0, 16.0, 26.0))
        rail.configure(has_more_siblings=has_more_siblings, elbow_y=13.0)
        row_wrap.addSubview_(rail)

        sub_fill = (
            "warning-tint" if session.phase == "waiting_approval"
            else ("waiting-tint" if session.phase == "waiting" else "subagent-tint")
        )
        sub_card = T.surface(
            row_wrap, 22.0, 2.0, row_w - 22.0, 22.0,
            fill=sub_fill, corner=6, behind=False,
        )
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(6, 5, 12, 12))
        ind.set_phase(session.phase, visible=visible, animate=False, is_subagent=True)
        sub_card.addSubview_(ind)
        self._ui._island_row_indicators.append(ind)

        b_icon = add_brand_icon(sub_card, agent_brand_icon(session.agent_id), 21.0, 5.0, 12.0, force_dark=True)
        role_x = 36.0 if b_icon is not None else 21.0
        role_badge = SubagentBadgeView.alloc().initWithFrame_(rect(role_x, 2.5, 80, 17))
        rw = role_badge.set_role(
            subagent_display_role(session), max_width=104.0, warning=(session.phase == "waiting_approval"),
        )
        role_badge.setFrame_(rect(role_x, 2.5, rw, 17.0))
        sub_card.addSubview_(role_badge)

        detail_part = phase_text
        right_txt = f"{detail_part} · {right_lbl_text}" if right_lbl_text else detail_part
        mx = role_x + rw + 6.0
        meta_fg = (
            T.tone("warning") if session.phase == "waiting_approval"
            else (T.tone("waiting") if session.phase == "waiting" else SECONDARY)
        )
        meta_lbl = text_label(
            sub_card, right_txt, mx, 3.5, max(36.0, sub_card.frame().size.width - mx - 6.0),
            size=10.0, color=meta_fg, numeric=True,
        )
        meta_lbl.setAlignment_(A.NSTextAlignmentRight)
        meta_lbl.setMaximumNumberOfLines_(1)
        meta_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self._track_row_elapsed(meta_lbl, detail_part, session)

        if animate_delay is not None:
            M.animate_branch_row_enter(row_wrap.layer(), rail._rail_layer, delay=animate_delay)

        self._ui._island_rows_views.append(row_wrap)
        return ry + 26.0

    def _render_island_orphan_row(self, ry: float, row_w: float, grp, session, *, visible: bool) -> float:
        phase_text, right_lbl_text, fg = self._island_row_meta(session)
        row_fill = (
            "warning-tint" if session.phase == "waiting_approval"
            else ("waiting-tint" if session.phase == "waiting" else "subagent-tint")
        )
        row_card = T.surface(
            self._ui.island_rows_container, 0, ry, row_w, 28.0,
            fill=row_fill,
            corner=8, behind=False,
        )
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(8, 7, 14, 14))
        ind.set_phase(session.phase, visible=visible, animate=False, is_subagent=True)
        row_card.addSubview_(ind)
        self._ui._island_row_indicators.append(ind)

        b_icon = add_brand_icon(row_card, agent_brand_icon(session.agent_id), 26, 7.5, 13, force_dark=True)
        title_x = 43.0 if b_icon is not None else 27.0
        avail_total = max(40.0, row_w - title_x - 8.0)

        meta_text = f"{phase_text}" + (f" · {right_lbl_text}" if right_lbl_text else "")
        meta_lbl = text_label(
            row_card, meta_text, 0.0, 6.0, 200.0, size=10.5, color=fg, numeric=True,
        )
        meta_lbl.setAlignment_(A.NSTextAlignmentRight)
        meta_lbl.setMaximumNumberOfLines_(1)
        meta_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        meta_nat_w, _ = measure_label_size(meta_lbl, pad_x=4.0)
        min_meta_w = min(meta_nat_w, max(56.0, avail_total * 0.34))

        role_badge = SubagentBadgeView.alloc().initWithFrame_(rect(0.0, 5.5, 80.0, 17.0))
        rw = role_badge.set_role(
            subagent_display_role(session),
            max_width=min(104.0, max(44.0, avail_total * 0.34)),
            warning=(session.phase == "waiting_approval"),
        )

        title_lbl = text_label(
            row_card, grp.parent_title(), title_x, 5.0, avail_total, size=11.0, bold=True,
            color=T.tone("warning") if session.phase == "waiting_approval" else T.tone("subagent"),
        )
        title_lbl.setMaximumNumberOfLines_(1)
        title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        title_nat_w, _ = measure_label_size(title_lbl, pad_x=4.0)
        max_title_w = max(36.0, avail_total - (rw + 4.0) - min_meta_w - 6.0)
        title_w = min(max_title_w, max(36.0, title_nat_w))
        title_lbl.setFrame_(rect(title_x, 5.0, title_w, 18.0))

        badge_x = title_x + title_w + 4.0
        role_badge.setFrame_(rect(badge_x, 5.5, rw, 17.0))
        row_card.addSubview_(role_badge)
        meta_x = badge_x + rw + 6.0

        if getattr(grp, "host_app", "") == "orca" or getattr(session, "host_app", "") == "orca":
            orca_w = 46.0
            if (row_w - 8.0) - (meta_x + orca_w + 6.0) >= min_meta_w:
                orca_pill = T.surface(
                    row_card, meta_x, 6.0, orca_w, 16.0,
                    fill="slot-active", corner="pill", border="hairline", border_width=0.5, behind=False,
                )
                add_brand_icon(orca_pill, "orca", 4.0, 3.0, 10.0, force_dark=True)
                olbl = text_label(orca_pill, "Orca", 16.0, 1.0, 27.0, size=9.0, color=SECONDARY)
                olbl.setMaximumNumberOfLines_(1)
                olbl.setLineBreakMode_(A.NSLineBreakByClipping)
                meta_x += orca_w + 6.0

        meta_lbl.setFrame_(rect(meta_x, 6.0, max(40.0, row_w - meta_x - 8.0), 16.0))
        self._track_row_elapsed(meta_lbl, phase_text, session)
        self._ui._island_rows_views.append(row_card)
        return ry + 32.0
