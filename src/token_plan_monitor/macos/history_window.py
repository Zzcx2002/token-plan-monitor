"""History window construction, filters, chart panels, and data table for macOS."""
from __future__ import annotations

from datetime import UTC, datetime

import AppKit as A
import Foundation as F

from ..core.export import (
    export_metered_csv,
    export_metered_json,
    export_plan_history_csv,
    export_plan_history_json,
)
from ..core.history_chart import PLOT_HEIGHT, RANGE_KEYS, X_AXIS_HEIGHT, Y_AXIS_WIDTH, build_chart, history_kpi_summary
from ..core.models import PROVIDER_REGIONS, QueryError
from ..core.plan_presentation import plan_display_title
from ..core.presentation import (
    HISTORY_RANGE_LABELS,
    HISTORY_TABLE_COLLAPSE,
    HISTORY_TABLE_HEADERS,
    HISTORY_TABLE_TITLE,
    HISTORY_WINDOW_TITLE,
    PLAN_LABELS,
    WINDOW_LABELS,
    history_absolute_header,
    history_chart_title,
    history_context_line,
    history_coverage,
    history_empty_text,
    history_plans,
    history_windows,
    quota_display,
    window_labels_for_state,
)
from ..providers import get_provider
from . import motion as M
from . import theme as T
from .chart import ChartView, HistoryTableDataSource
from .controller_base import UiController
from .history_metered import HistoryMeteredMixin
from .metered_views import SegmentedPillView
from .widgets import (
    HISTORY_FOOTER_HEIGHT,
    HISTORY_HEADER_HEIGHT,
    HISTORY_HEIGHT,
    HISTORY_MIN_HEIGHT,
    HISTORY_TABLE_MAX_HEIGHT,
    HISTORY_TABLE_ROW_HEIGHT,
    HISTORY_WIDTH,
    SECONDARY,
    FocusButton,
    KeyboardSegments,
    _stretch,
    alert,
    button,
    card_surface,
    disambiguate_titles,
    disclosure_image,
    document_begin,
    document_end,
    label,
    rect,
    set_popup_titles,
    text_label,
    window_scaffold,
)
from .window_views import DetailsWindow


class HistoryWindowController(UiController, HistoryMeteredMixin):
    def _history_target_state(self):
        multi = getattr(self, "multi_state", None)
        if multi is None or len(multi.items) <= 1:
            return self.state
        target_id = getattr(self, "history_target_id", None)
        if target_id:
            found = multi.find_item(target_id)
            if found is not None:
                return found
        self.history_target_id = self.state.target_id
        return self.state

    def show_history(self):
        was_visible = self.history is not None and self.history.isVisible()
        if self.history is None:
            target = self._history_target_state()
            self.history = self.window(
                f"{target.provider_label} · {HISTORY_WINDOW_TITLE}",
                HISTORY_WIDTH, HISTORY_HEIGHT, window_type=DetailsWindow, persist_key="history")
            self.history.owner = self
            self.history.setContentMinSize_(F.NSMakeSize(HISTORY_WIDTH, HISTORY_MIN_HEIGHT))
        self.render_history(animate_chart=not was_visible)
        self.activate(self.history)

    def create_history_shell(self):
        root, header, scroll, footer = window_scaffold(
            self.history, HISTORY_WIDTH, HISTORY_HEADER_HEIGHT, HISTORY_FOOTER_HEIGHT)
        self.history_root = root
        self.history_header = header
        self.history_scroll = scroll
        self.history_footer = footer
        self.history_header_seam = _stretch(T.surface(
            header, 0, HISTORY_HEADER_HEIGHT - T.SEAM_HEIGHT, HISTORY_WIDTH, T.SEAM_HEIGHT, fill="seam"))
        self.history_title = text_label(
            self.history_header, HISTORY_WINDOW_TITLE, T.PAGE_INSET, 10,
            HISTORY_WIDTH - 2 * T.PAGE_INSET, role="title", bold=True)
        self.history_context = text_label(
            self.history_header, "", T.PAGE_INSET, 38,
            HISTORY_WIDTH - 2 * T.PAGE_INSET, role="caption", color=SECONDARY,
            numeric=True)
        # Range and period selectors sit side-by-side in a compact toolbar row.
        self.history_range_control = KeyboardSegments.alloc().initWithFrame_(
            rect(T.PAGE_INSET, 62, 276, 30))
        self.history_range_control.setSegmentCount_(len(RANGE_KEYS))
        for index, key in enumerate(RANGE_KEYS):
            self.history_range_control.setLabel_forSegment_(HISTORY_RANGE_LABELS[key], index)
            self.history_range_control.setWidth_forSegment_(66, index)
        self.history_range_control.setSelectedSegment_(RANGE_KEYS.index(self.history_range))
        self.history_range_control.setTarget_(self.actions)
        self.history_range_control.setAction_("menuAction:")
        self.history_range_control.setIdentifier_("history-range")
        self.history_range_control.setAccessibilityLabel_("历史时间范围")
        self.history_header.addSubview_(self.history_range_control)
        self.history_kind_control = KeyboardSegments.alloc().initWithFrame_(
            rect(HISTORY_WIDTH - T.PAGE_INSET - 216, 62, 216, 30))
        self.history_kind_control.setAutoresizingMask_(A.NSViewMinXMargin)
        self.history_kind_control.setTarget_(self.actions)
        self.history_kind_control.setAction_("menuAction:")
        self.history_kind_control.setIdentifier_("history-kind")
        self.history_kind_control.setAccessibilityLabel_("额度周期")
        self.history_header.addSubview_(self.history_kind_control)
        def _popup(x, w, ident, a11y=None, hidden=False):
            ctrl = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(rect(x, 10, w, 28), False)
            ctrl.setAutoresizingMask_(A.NSViewMinXMargin)
            ctrl.setTarget_(self.actions)
            ctrl.setAction_("menuAction:")
            ctrl.setIdentifier_(ident)
            if a11y:
                ctrl.setAccessibilityLabel_(a11y)
            if hidden:
                ctrl.setHidden_(True)
            self.history_header.addSubview_(ctrl)
            return ctrl

        self.history_plan_control = _popup(HISTORY_WIDTH - T.PAGE_INSET - 180, 180, "history-plan", "历史套餐")
        self.history_plan_account_control = _popup(
            HISTORY_WIDTH - T.PAGE_INSET - 304, 184, "history-plan-account", "历史套餐账号", hidden=True)

        self.history_mode_pill = SegmentedPillView.alloc().initWithFrame_(
            rect(HISTORY_WIDTH - T.PAGE_INSET - 112, 11, 112, 22))
        self.history_mode_pill.setAutoresizingMask_(A.NSViewMinXMargin)
        self.history_mode_pill.configure(
            ("套餐", "按量"), 0,
            lambda idx: self.set_view_mode("metered" if idx == 1 else "plan"),
        )
        self.history_mode_pill.setHidden_(True)
        self.history_header.addSubview_(self.history_mode_pill)

        self._create_metered_history_controls(self.history_header)
        self.history_refresh_button = button(
            self.history_footer, "立即刷新", T.PAGE_INSET, 12, 124, self.actions, "refresh",
            key="\r", accent=True)
        self.history_assign_button = button(
            self.history_footer, "", T.PAGE_INSET + 132, 12, 220, self.actions, "assign-history")
        self.history_export_csv_button = button(
            self.history_footer, "导出 CSV", HISTORY_WIDTH - T.PAGE_INSET - 286, 12, 84,
            self.actions, "export-history-csv")
        self.history_export_json_button = button(
            self.history_footer, "导出 JSON", HISTORY_WIDTH - T.PAGE_INSET - 196, 12, 88,
            self.actions, "export-history-json")
        self.history_close_button = button(
            self.history_footer, "关闭", HISTORY_WIDTH - T.PAGE_INSET - 100, 12, 100,
            self.actions, "close-history", key="\x1b")
        self.layout_history()

    def layout_history(self):
        if not hasattr(self, "history_root"):
            return
        size = self.history_root.bounds().size
        header_height = HISTORY_HEADER_HEIGHT
        self.history_header.setFrame_(rect(0, 0, size.width, header_height))
        if hasattr(self, "history_header_seam"):
            self.history_header_seam.setFrame_(rect(
                0, header_height - T.SEAM_HEIGHT, size.width, T.SEAM_HEIGHT))
        self.history_scroll.setFrame_(rect(
            0, header_height, size.width,
            max(0, size.height - header_height - HISTORY_FOOTER_HEIGHT)))
        self.history_footer.setFrame_(
            rect(0, size.height - HISTORY_FOOTER_HEIGHT, size.width, HISTORY_FOOTER_HEIGHT))
        close_x = size.width - T.PAGE_INSET - 100
        self.history_close_button.setFrameOrigin_(F.NSMakePoint(close_x, 12))
        if hasattr(self, "history_export_json_button"):
            self.history_export_json_button.setFrameOrigin_(F.NSMakePoint(close_x - 96, 12))
        csv_x = close_x - 186
        if hasattr(self, "history_export_csv_button"):
            self.history_export_csv_button.setFrameOrigin_(F.NSMakePoint(csv_x, 12))
        if hasattr(self, "history_assign_button"):
            assign_x = self.history_assign_button.frame().origin.x
            assign_h = self.history_assign_button.frame().size.height
            self.history_assign_button.setFrameSize_(F.NSMakeSize(max(0, csv_x - assign_x - 8), assign_h))
        right_edge = size.width - T.PAGE_INSET
        if hasattr(self, "history_mode_pill") and not self.history_mode_pill.isHidden():
            pill_w = self.history_mode_pill.frame().size.width
            pill_x = right_edge - pill_w
            self.history_mode_pill.setFrameOrigin_(F.NSMakePoint(pill_x, 11))
            right_edge = pill_x - 8
        plan_ctrl = None if self.history_plan_control.isHidden() else self.history_plan_control
        acct_ctrl = next(
            (c for n in ("history_plan_account_control", "history_metered_account_control")
             if (c := getattr(self, n, None)) is not None and not c.isHidden()),
            None,
        )
        curr_ctrl = getattr(self, "history_metered_currency_control", None)
        if curr_ctrl is not None and curr_ctrl.isHidden():
            curr_ctrl = None
        budget = max(80.0, right_edge - (T.PAGE_INSET + 96.0 + 8.0))
        curr_w = 78.0 if curr_ctrl is not None else 0.0
        acct_budget = max(80.0, budget - (curr_w + 8.0 if curr_ctrl is not None else 0.0))
        if plan_ctrl is not None and acct_ctrl is not None:
            avail = max(80.0, acct_budget - 8.0)
            plan_w = min(148.0, max(64.0, round(avail * 0.43)))
            acct_w = min(184.0, max(64.0, avail - plan_w))
            plan_w = min(plan_w, max(40.0, avail - acct_w))
        else:
            plan_w, acct_w = min(180.0, acct_budget), min(184.0, acct_budget)
        for ctrl, ctrl_w in ((plan_ctrl, plan_w), (acct_ctrl, acct_w), (curr_ctrl, curr_w)):
            if ctrl is not None:
                ctrl_x = right_edge - ctrl_w
                ctrl.setFrame_(rect(ctrl_x, 10, ctrl_w, 28))
                right_edge = ctrl_x - 8
        title_w = max(1, right_edge - T.PAGE_INSET)
        self.history_title.setFrameSize_(F.NSMakeSize(title_w, self.history_title.frame().size.height))
        self.history_context.setFrameSize_(F.NSMakeSize(
            size.width - 2 * T.PAGE_INSET, self.history_context.frame().size.height))

    def export_history(self, fmt: str):
        is_metered = getattr(self, "view_mode", "plan") == "metered"
        default_name = f"{'metered' if is_metered else 'plan'}-history.{fmt}"
        panel = A.NSSavePanel.savePanel()
        panel.setNameFieldStringValue_(default_name)
        if hasattr(panel, "setAllowedFileTypes_"):
            panel.setAllowedFileTypes_([fmt])
        if panel.runModal() != getattr(A, "NSModalResponseOK", 1):
            return
        url = panel.URL()
        if url is None:
            return
        path = str(url.path()) if hasattr(url, "path") else str(url)
        if not path:
            return
        try:
            if is_metered:
                events = list(getattr(self.metered_state, "events", ()) or ())
                acct = getattr(self, "history_metered_account", None)
                if acct:
                    events = [ev for ev in events if ev.account_id == acct]
                if fmt == "csv":
                    export_metered_csv(events, path)
                else:
                    export_metered_json(events, path)
            else:
                target = self._history_target_state()
                entries = list(getattr(target, "history", ()) or ())
                plan = getattr(self, "history_plan", None)
                if plan:
                    entries = [e for e in entries if e.plan_type == plan]
                if fmt == "csv":
                    export_plan_history_csv(entries, path)
                else:
                    export_plan_history_json(entries, path)
        except OSError as exc:
            alert("导出失败", str(exc))

    def render_history(self, *, animate_chart=False):
        if not hasattr(self, "history_root"):
            self.create_history_shell()
        self.history_end = datetime.now(UTC)
        has_metered = bool(getattr(self, "metered_state", None) and self.metered_state.accounts)
        is_metered = getattr(self, "view_mode", "plan") == "metered"
        if hasattr(self, "history_mode_pill"):
            self.history_mode_pill.setHidden_(not (has_metered or is_metered))
            if has_metered or is_metered:
                self.history_mode_pill.set_selected(1 if is_metered else 0, animate=False)

        if is_metered:
            self._render_metered_history_header()
            self.layout_history()
            self.render_history_document(animate_chart=animate_chart)
            return

        if hasattr(self, "history_metered_account_control"):
            self.history_metered_account_control.setHidden_(True)
            self.history_metered_metric_control.setHidden_(True)
        if hasattr(self, "history_metered_currency_control"):
            self.history_metered_currency_control.setHidden_(True)
        multi = getattr(self, "multi_state", None)
        items = multi.items if multi is not None else ()
        if hasattr(self, "history_plan_account_control"):
            show_accts = len(items) > 1
            self.history_plan_account_control.setHidden_(not show_accts)
            if show_accts:
                t_ids = [item.target_id for item in items]
                t_titles = disambiguate_titles(
                    [plan_display_title(item) for item in items],
                    [item.account_id or item.target_id for item in items],
                )
                if t_ids != getattr(self, "_history_plan_account_choices", None) or t_titles != getattr(
                    self, "_history_plan_account_titles", None
                ):
                    set_popup_titles(self.history_plan_account_control, t_titles)
                self._history_plan_account_choices = t_ids
                self._history_plan_account_titles = t_titles
                sel_tid = getattr(self, "history_target_id", None)
                if sel_tid not in t_ids:
                    sel_tid = self.state.target_id if self.state.target_id in t_ids else t_ids[0]
                    self.history_target_id = sel_tid
                self.history_plan_account_control.selectItemAtIndex_(t_ids.index(sel_tid))
        target = self._history_target_state()
        rendered_key = (target.target_id, target.provider, target.region, target.revision)
        prev_key = getattr(self, "_history_rendered_key", None)
        if prev_key is not None and rendered_key != prev_key:
            self.history_plan = self.history_kind = None
            self.history_table_expanded.clear()
        self._history_rendered_key = rendered_key
        target_display = self.display if target is self.state else quota_display(target, self.history_end)
        self.history_title.setStringValue_(HISTORY_WINDOW_TITLE)
        self.history.setTitle_(f"{target.provider_label} · {HISTORY_WINDOW_TITLE}")
        plans = history_plans(target)
        if plans != getattr(self, "history_plan_choices", None):
            set_popup_titles(self.history_plan_control, [PLAN_LABELS.get(plan, plan) for plan in plans])
        self.history_plan_choices = plans
        plan = self.history_plan if self.history_plan in plans else plans[0] if plans else None
        if plan:
            self.history_plan_control.selectItemAtIndex_(plans.index(plan))
        self.history_plan_control.setHidden_(len(plans) < 2)
        kinds = history_windows(target, plan)
        self.history_kind_choices = kinds
        if self.history_kind not in kinds:
            self.history_kind = kinds[0] if kinds else None
        self.history_kind_control.setSegmentCount_(len(kinds))
        kind_labels = window_labels_for_state(target)
        for index, kind in enumerate(kinds):
            self.history_kind_control.setLabel_forSegment_(kind_labels.get(kind, WINDOW_LABELS[kind]), index)
            self.history_kind_control.setWidth_forSegment_(70, index)
        if self.history_kind:
            self.history_kind_control.setSelectedSegment_(kinds.index(self.history_kind))
        self.history_kind_control.setHidden_(len(kinds) < 2)
        self.history_context.setStringValue_(history_context_line(target, plan))
        count = target.unassigned_history
        self.history_assign_button.setTitle_(f"为 {count} 条旧记录指定地域…")
        self.history_assign_button.setHidden_(not count)
        self.history_refresh_button.setTitle_(target_display.action)
        self.history_refresh_button.setIdentifier_(target_display.command)
        self.history_refresh_button.setEnabled_(target_display.action_enabled)
        self.layout_history()
        self.render_history_document(animate_chart=animate_chart)

    def select_history_plan_account(self):
        choices = getattr(self, "_history_plan_account_choices", ())
        idx = self.history_plan_account_control.indexOfSelectedItem()
        if 0 <= idx < len(choices):
            self.history_target_id = choices[idx]
            self.history_plan = self.history_kind = None
            self.history_table_expanded.clear()
            self.render_history(animate_chart=True)

    def select_history_plan(self):
        index = self.history_plan_control.indexOfSelectedItem()
        if 0 <= index < len(self.history_plan_choices):
            self.history_plan = self.history_plan_choices[index]
            self.history_kind = None
            self.render_history(animate_chart=True)

    def select_history_kind(self):
        index = self.history_kind_control.selectedSegment()
        if 0 <= index < len(self.history_kind_choices):
            self.history_kind = self.history_kind_choices[index]
            self.render_history_document(animate_chart=True)

    def assign_history_region(self):
        state = self._history_target_state()
        box = A.NSAlert.alloc().init()
        box.setMessageText_("旧历史属于哪个地域？")
        box.setInformativeText_(f"{state.provider_label}当前账号的 {state.unassigned_history} 条旧记录将一起归入所选地域。")
        choices = PROVIDER_REGIONS[state.provider]
        if choices:
            field = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(rect(0, 0, 240, 28), False)
            set_popup_titles(field, choices)
            field.selectItemWithTitle_(state.region)
        else:
            field = A.NSTextField.alloc().initWithFrame_(rect(0, 0, 240, 24))
            field.setStringValue_(state.region)
        field.setAccessibilityLabel_("旧记录所属地域")
        box.setAccessoryView_(field)
        box.addButtonWithTitle_("取消")
        box.addButtonWithTitle_("确认归入")
        if box.runModal() == A.NSAlertSecondButtonReturn:
            region = field.titleOfSelectedItem() if choices else field.stringValue()
            try:
                if state.target_id:
                    try:
                        self.monitor.assign_legacy_history(str(region), state.revision, target_id=state.target_id)
                    except TypeError:
                        self.monitor.assign_legacy_history(str(region), state.revision)
                else:
                    self.monitor.assign_legacy_history(str(region), state.revision)
            except QueryError as exc:
                alert(exc.message)

    def set_history_range(self, range_key):
        if range_key not in RANGE_KEYS:
            return
        self.history_range = range_key
        self.history_end = datetime.now(UTC)
        self.history_range_control.setSelectedSegment_(RANGE_KEYS.index(range_key))
        self.render_history_document(animate_chart=True)

    def toggle_history_table(self, kind):
        if kind in self.history_table_expanded:
            self.history_table_expanded.discard(kind)
        else:
            self.history_table_expanded.add(kind)
        self.render_history_document(
            focus=f"history-table:{kind}",
            animate_table=(kind in self.history_table_expanded),
        )

    def render_history_document(self, focus=None, *, animate_chart=False, animate_table=False):
        if not hasattr(self, "history_scroll"):
            return
        content, origin, content_width, width = document_begin(self.history_scroll)
        old_table = getattr(self, "history_data_table", None)
        responder = self.history.firstResponder()
        selected_at = None
        table_scroll = None
        if old_table is not None:
            table_scroll = old_table.enclosingScrollView().contentView().bounds().origin
            index = old_table.selectedRow()
            sources = getattr(self, "_history_table_sources", ())
            if index >= 0 and sources and hasattr(sources[0], "_rows"):
                rows = sources[0]._rows
                if index < len(rows):
                    selected_at = rows[index].queried_at
        if focus is None and isinstance(responder, A.NSView):
            focus = responder.identifier()
        y = 12
        self._history_charts = {}
        self._history_geometries = {}
        self._history_table_sources = []
        self.history_data_table = None
        self.history_disclosure = None
        is_metered = getattr(self, "view_mode", "plan") == "metered"
        if is_metered:
            y = self._render_metered_history_document(
                content, y, content_width, width,
                animate_chart=animate_chart, animate_table=animate_table,
            )
        else:
            target = self._history_target_state()
            kind = self.history_kind
            plan = self.history_plan_choices[0] if self.history_plan not in self.history_plan_choices and self.history_plan_choices else self.history_plan
            if target.error and target.status in ("stale", "error"):
                y += label(content, f"最近查询失败：{target.error}", T.PAGE_INSET + T.GUTTER, y,
                           width, role="body", color=T.tone("warning")) + T.ROW_GAP
            if not kind:
                start_y = y
                y += T.GUTTER
                y += label(content, history_empty_text(target, "no_history"),
                           T.PAGE_INSET + T.GUTTER, y, width, role="body") + T.GUTTER
                card_surface(content, start_y, max(1, content_width - 24),
                             y - T.GUTTER - start_y, x=T.PAGE_INSET)
                y += T.GROUP_GAP
            else:
                geometry = build_chart(
                    target.history, kind, now=self.history_end, range_key=self.history_range,
                    plot_width=max(1.0, width - Y_AXIS_WIDTH),
                    alert_threshold_percent=target.alert_threshold_percent, plan_type=plan)
                self._history_geometries[kind] = geometry
                y = self.history_panel(content, y, content_width, width, geometry,
                                       animate_chart=animate_chart, animate_table=animate_table)
        document_end(self.history_scroll, content, content_width, y, origin)
        table = self.history_data_table
        if is_metered:
            order = [
                self.history_range_control,
                getattr(self, "history_metered_currency_control", None),
                getattr(self, "history_metered_account_control", None),
                getattr(self, "history_metered_metric_control", None),
                self.history_disclosure, table, self.history_refresh_button,
                self.history_close_button,
            ]
        else:
            order = [
                self.history_range_control, getattr(self, "history_plan_account_control", None),
                self.history_plan_control, self.history_kind_control,
                self.history_disclosure, table, self.history_refresh_button,
                self.history_assign_button, self.history_close_button,
            ]
        order = [view for view in order if view is not None and not view.isHidden()]
        for current, following in zip(order, order[1:] + order[:1]):
            current.setNextKeyView_(following)
        if table is not None and old_table is not None and table.identifier() == old_table.identifier():
            if selected_at is not None and not is_metered:
                rows = self._history_table_sources[0]._rows
                match = next((i for i, row in enumerate(rows) if row.queried_at == selected_at), None)
                if match is not None:
                    table.selectRowIndexes_byExtendingSelection_(F.NSIndexSet.indexSetWithIndex_(match), False)
            scroll = table.enclosingScrollView()
            scroll.contentView().scrollToPoint_(table_scroll)
            scroll.reflectScrolledClipView_(scroll.contentView())
        if focus:
            target = next((view for view in (self.history_disclosure, table)
                           if view is not None and view.identifier() == focus), None)
            if target is not None:
                self.history.makeFirstResponder_(target)

    def history_panel(self, content, y, content_width, width, geometry, *,
                      animate_chart=False, animate_table=False):
        x = T.PAGE_INSET + T.GUTTER
        kind = geometry.kind
        card_w = max(1, content_width - T.PAGE_INSET)
        kpi = history_kpi_summary(geometry)
        if kpi is not None:
            kpi_gap = T.BENTO_GAP
            kpi_w = max(1, (card_w - 2 * kpi_gap) / 3)
            kpi_h = 54
            metrics = (
                ("当前剩余", f"{kpi.remaining_percent:.1f}%", T.tone("info")),
                ("峰值已用", f"{kpi.peak_used_percent:.1f}%",
                 T.tone("warning") if kpi.peak_is_warning else T.TEXT),
                ("周期重置", f"{kpi.reset_count} 次", T.TEXT),
            )
            for idx, (title_text, val_text, val_color) in enumerate(metrics):
                kx = T.PAGE_INSET + idx * (kpi_w + kpi_gap)
                T.surface(content, kx, y, kpi_w, kpi_h, fill="card",
                          corner=10, behind=True)
                label(content, title_text, kx + 12, y + 8, max(1, kpi_w - 24),
                      role="caption", color=SECONDARY)
                label(content, val_text, kx + 12, y + 25, max(1, kpi_w - 24),
                      role="metric", bold=True, color=val_color, numeric=True)
            y += kpi_h + T.BENTO_GAP

        start = y
        y += 12
        expanded = kind in self.history_table_expanded
        btn_w = 132
        if geometry.samples:
            self.history_disclosure = button(
                content, HISTORY_TABLE_COLLAPSE if expanded else HISTORY_TABLE_TITLE,
                x + width - btn_w, y - 2, btn_w, self.actions, f"history-table:{kind}",
                view_type=FocusButton, bezel="recessed", height=28)
            self.history_disclosure.setImage_(disclosure_image(expanded, 10))
            self.history_disclosure.setImagePosition_(A.NSImageRight)
        target = self._history_target_state()
        kind_labels = window_labels_for_state(target)
        title_w = max(1, width - (btn_w + 10 if geometry.samples else 0))
        y += label(content, history_chart_title(kind, kind_labels.get(kind)), x, y, title_w, role="kind", bold=True)
        note = history_coverage(geometry) if target.history else history_empty_text(target, "no_history")
        y += label(content, note, x, y + 2, title_w, role="caption", color=SECONDARY) + 12
        if geometry.samples:
            chart = ChartView.alloc().initWithFrame_(rect(x, y, width, PLOT_HEIGHT + X_AXIS_HEIGHT))
            chart.set_chart(geometry, get_provider(target.provider).unit_label, animate=animate_chart)
            chart.setIdentifier_(f"history-chart-{kind}")
            content.addSubview_(chart)
            self._history_charts[kind] = chart
            y += PLOT_HEIGHT + X_AXIS_HEIGHT + 6
            if geometry.empty_reason == "thin":
                y += label(content, history_empty_text(target, "thin"), x, y, width,
                           role="caption", color=SECONDARY) + 4
            if expanded:
                y += 4
                y += self._history_table(content, geometry, kind, y, width,
                                         animate=animate_table) + 8
        card_surface(content, start, card_w, y - start, x=T.PAGE_INSET)
        return y + 8

    def _mount_history_table(
        self, content, y, width, identifier, columns, source, row_count, *, animate=False, accessibility=None,
    ):
        table_height = max(1, row_count) * HISTORY_TABLE_ROW_HEIGHT
        scroll_height = min(HISTORY_TABLE_MAX_HEIGHT, table_height + 24)
        scroll = A.NSScrollView.alloc().initWithFrame_(
            rect(T.PAGE_INSET + T.GUTTER, y, width, scroll_height))
        scroll.setHasVerticalScroller_(True)
        scroll.setBorderType_(A.NSNoBorder)
        scroll.setDrawsBackground_(False)
        table = A.NSTableView.alloc().initWithFrame_(rect(0, 0, width, table_height))
        table.setIdentifier_(identifier)
        if accessibility:
            table.setAccessibilityLabel_(accessibility)
        table.setRowHeight_(HISTORY_TABLE_ROW_HEIGHT)
        table.setUsesAlternatingRowBackgroundColors_(True)
        table.setHeaderView_(A.NSTableHeaderView.alloc().initWithFrame_(rect(0, 0, width, 24)))
        for key, title, col_w in columns:
            col = A.NSTableColumn.alloc().initWithIdentifier_(key)
            col.setTitle_(title)
            col.setWidth_(col_w)
            col.setMinWidth_(40)
            col.setDataCell_(A.NSTextFieldCell.alloc().init())
            table.addTableColumn_(col)
        self._history_table_sources.append(source)
        table.setDataSource_(source)
        scroll.setDocumentView_(table)
        table.tile()
        header_h = table.headerView().frame().size.height if table.headerView() is not None else 24.0
        scroll.contentView().scrollToPoint_(F.NSMakePoint(0, -header_h))
        scroll.reflectScrolledClipView_(scroll.contentView())
        content.addSubview_(scroll)
        if animate:
            M.animate_entrance(M.ensure_layer(scroll), dy=-6.0, fade=True,
                               duration=M.DUR_STANDARD, key="motion.history-table")
        self.history_data_table = table
        return scroll_height

    def _history_table(self, content, geometry, kind, y, width, *, animate=False):
        """Every recorded sample is reachable without hovering the plot."""
        target = self._history_target_state()
        unit = get_provider(target.provider).unit_label
        columns = [("time", HISTORY_TABLE_HEADERS["time"], 110.0),
                   ("remaining", HISTORY_TABLE_HEADERS["remaining"], 75.0),
                   ("percent", HISTORY_TABLE_HEADERS["percent"], 75.0)]
        if geometry.has_absolute:
            columns.append(("absolute", history_absolute_header(unit), max(80.0, width - 260.0)))
        rows = tuple(reversed(geometry.samples))
        kind_label = window_labels_for_state(target).get(kind, WINDOW_LABELS[kind])
        source = HistoryTableDataSource.alloc().initWithRows_columns_(
            rows, tuple(key for key, _, _ in columns))
        return self._mount_history_table(
            content, y, width, f"history-table-{kind}", columns, source, len(rows),
            animate=animate, accessibility=f"{kind_label}用量数据列表",
        )
