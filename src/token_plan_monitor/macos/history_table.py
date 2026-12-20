"""Copyable sortable history NSTableView, chart panel, and table mounting for macOS."""
from __future__ import annotations

import AppKit as A
import Foundation as F
from objc import super

from ..core.history_chart import PLOT_HEIGHT, X_AXIS_HEIGHT, Y_AXIS_WIDTH, build_chart
from ..core.presentation import (
    HISTORY_TABLE_HEADERS,
    WINDOW_LABELS,
    history_absolute_header,
    window_labels_for_state,
)
from ..metered.chart import build_metered_chart
from ..providers import get_provider
from . import motion as M
from . import theme as T
from .chart import HistoryTableDataSource
from .widgets import (
    HISTORY_FOOTER_HEIGHT,
    HISTORY_HEADER_HEIGHT,
    HISTORY_TABLE_MAX_HEIGHT,
    HISTORY_TABLE_ROW_HEIGHT,
    rect,
)

_NUMERIC_COLUMNS = frozenset({"remaining", "percent", "absolute", "cost", "tokens", "cache"})


class CopyableTableView(A.NSTableView):
    """NSTableView supporting Cmd+C copy of selected rows as tab-separated values."""

    def selected_tsv(self) -> str:
        indexes = self.selectedRowIndexes()
        if indexes is None or indexes.count() == 0:
            return ""
        ds = self.dataSource()
        cols = list(self.tableColumns() or ())
        if ds is None or not cols:
            return ""
        ns_not_found = getattr(F, "NSNotFound", 2**63 - 1)
        lines: list[str] = []
        idx = indexes.firstIndex()
        while idx != ns_not_found and idx < 10_000_000:
            row_idx = int(idx)
            vals = [str(ds.tableView_objectValueForTableColumn_row_(self, col, row_idx) or "") for col in cols]
            lines.append("\t".join(vals))
            idx = indexes.indexGreaterThanIndex_(idx)
        return "\n".join(lines)

    def copy_(self, sender):
        text = self.selected_tsv()
        if not text:
            return
        pb = A.NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(text, A.NSPasteboardTypeString)

    def validateUserInterfaceItem_(self, item):
        action = str(item.action()) if hasattr(item, "action") else ""
        if action == "copy:":
            indexes = self.selectedRowIndexes()
            return bool(indexes is not None and indexes.count() > 0)
        parent_fn = getattr(super(), "validateUserInterfaceItem_", None)
        return parent_fn(item) if callable(parent_fn) else True


class HistoryTableMixin:
    """Mixin providing plan history chart panel and sortable/copyable table mounting."""

    def layout_history(self):
        if not hasattr(self._ui, "history_root"):
            return
        size = self._ui.history_root.bounds().size
        header_height = HISTORY_HEADER_HEIGHT
        self._ui.history_header.setFrame_(rect(0, 0, size.width, header_height))
        if hasattr(self._ui, "history_header_seam"):
            self._ui.history_header_seam.setFrame_(rect(
                0, header_height - T.SEAM_HEIGHT, size.width, T.SEAM_HEIGHT))
        self._ui.history_scroll.setFrame_(rect(
            0, header_height, size.width,
            max(0, size.height - header_height - HISTORY_FOOTER_HEIGHT)))
        self._ui.history_footer.setFrame_(
            rect(0, size.height - HISTORY_FOOTER_HEIGHT, size.width, HISTORY_FOOTER_HEIGHT))
        close_x = size.width - T.PAGE_INSET - 72
        self._ui.history_close_button.setFrameOrigin_(F.NSMakePoint(close_x, 12))
        if hasattr(self._ui, "history_export_json_button"):
            self._ui.history_export_json_button.setFrameOrigin_(F.NSMakePoint(close_x - 92, 12))
        csv_x = close_x - 180
        if hasattr(self._ui, "history_export_csv_button"):
            self._ui.history_export_csv_button.setFrameOrigin_(F.NSMakePoint(csv_x, 12))
        if hasattr(self._ui, "history_assign_button"):
            assign_x = self._ui.history_assign_button.frame().origin.x
            assign_h = self._ui.history_assign_button.frame().size.height
            self._ui.history_assign_button.setFrameSize_(F.NSMakeSize(max(0, csv_x - assign_x - 8), assign_h))
        right_edge = size.width - T.PAGE_INSET
        if hasattr(self._ui, "history_mode_pill") and not self._ui.history_mode_pill.isHidden():
            pill_w = self._ui.history_mode_pill.frame().size.width
            pill_x = right_edge - pill_w
            self._ui.history_mode_pill.setFrameOrigin_(F.NSMakePoint(pill_x, 11))
            right_edge = pill_x - 8
        plan_ctrl = None if self._ui.history_plan_control.isHidden() else self._ui.history_plan_control
        acct_ctrl = next(
            (c for n in ("history_plan_account_control", "history_metered_account_control")
             if (c := getattr(self._ui, n, None)) is not None and not c.isHidden()),
            None,
        )
        curr_ctrl = getattr(self._ui, "history_metered_currency_control", None)
        if curr_ctrl is not None and curr_ctrl.isHidden():
            curr_ctrl = None
        title_icon = getattr(self._ui, "history_title_icon", None)
        has_title_icon = title_icon is not None and not title_icon.isHidden()
        title_x = T.PAGE_INSET + (24.0 if has_title_icon else 0.0)
        budget = max(80.0, right_edge - (title_x + 118.0 + 8.0))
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
        title_w = max(1, right_edge - title_x)
        title_frame = self._ui.history_title.frame()
        self._ui.history_title.setFrame_(rect(title_x, title_frame.origin.y, title_w, title_frame.size.height))
        self._ui.history_context.setFrameSize_(F.NSMakeSize(
            size.width - 2 * T.PAGE_INSET, self._ui.history_context.frame().size.height))

    def resize_history_charts_in_place(self) -> bool:
        """Resize mounted history charts, card frames, and table width in place.

        Preserves ``CopyableTableView``, active ``sortDescriptors``, and selection.
        Returns ``False`` when no chart is mounted so callers can rebuild instead.
        """
        scroll = getattr(self._ui, "history_scroll", None)
        charts = getattr(self._ui, "_history_charts", None) or {}
        if scroll is None or not charts:
            return False
        doc = scroll.documentView()
        if doc is None:
            return False
        clip_w = float(scroll.contentView().bounds().size.width)
        content_width = max(1.0, clip_w - T.PAGE_INSET)
        width = max(1.0, content_width - 2 * T.PAGE_INSET)
        is_metered = getattr(self._ui, "view_mode", "plan") == "metered"
        plot_w = max(1.0, width - Y_AXIS_WIDTH)

        for chart_key, chart in charts.items():
            old_frame = chart.frame()
            chart.setFrame_(rect(old_frame.origin.x, old_frame.origin.y, width, PLOT_HEIGHT + X_AXIS_HEIGHT))
            if is_metered:
                metric = getattr(self._ui, "metered_history_metric", "cost")
                sel_acct = getattr(self._ui, "metered_history_account", None)
                m_state = getattr(self._ui, "metered_state", None)
                accounts = getattr(m_state, "accounts", ()) or ()
                acct_obj = next((a for a in accounts if a.config.account_id == sel_acct), None)
                enabled_accts = [a for a in accounts if a.config.enabled]
                currencies = tuple(dict.fromkeys(
                    c for a in enabled_accts if (c := getattr(a.config, "currency", ""))
                ))
                if acct_obj is not None:
                    currency = acct_obj.config.currency
                elif len(currencies) > 1:
                    curr = getattr(self._ui, "metered_history_currency", None)
                    currency = curr if curr in currencies else currencies[0]
                elif currencies:
                    currency = currencies[0]
                else:
                    currency = "CNY"
                daily_budget = acct_obj.config.daily_budget if acct_obj is not None else None
                geom = build_metered_chart(
                    getattr(m_state, "daily_buckets", ()),
                    getattr(m_state, "events", ()),
                    self._ui.history_range,
                    metric,
                    plot_w,
                    account_id=sel_acct,
                    daily_budget=daily_budget,
                    currency=currency,
                    now=self._ui.history_end,
                )
                self._ui._history_geometries[f"metered:{metric}"] = geom
                chart.set_chart(geom, animate=False)
            else:
                target = self._history_target_state()
                plan = (
                    self._ui.history_plan_choices[0]
                    if self._ui.history_plan not in self._ui.history_plan_choices and self._ui.history_plan_choices
                    else self._ui.history_plan
                )
                geom = build_chart(
                    target.history, chart_key, now=self._ui.history_end, range_key=self._ui.history_range,
                    plot_width=plot_w, alert_threshold_percent=target.alert_threshold_percent, plan_type=plan,
                )
                self._ui._history_geometries[chart_key] = geom
                chart.set_chart(geom, get_provider(target.provider).unit_label, animate=False)

        card_w = max(1.0, content_width - T.PAGE_INSET)
        disclosure = getattr(self._ui, "history_disclosure", None)
        if disclosure is not None:
            df = disclosure.frame()
            disclosure.setFrameOrigin_(F.NSMakePoint(T.PAGE_INSET + T.GUTTER + width - df.size.width, df.origin.y))

        for sub in list(doc.subviews() or ()):
            if isinstance(sub, T.SurfaceView) and abs(sub.frame().origin.x - T.PAGE_INSET) < 2.0:
                sf = sub.frame()
                if sf.size.height > 70.0:
                    sub.setFrame_(rect(sf.origin.x, sf.origin.y, card_w, sf.size.height))

        table = getattr(self._ui, "history_data_table", None)
        if table is not None:
            t_scroll = table.enclosingScrollView()
            if t_scroll is not None:
                tsf = t_scroll.frame()
                t_scroll.setFrame_(rect(tsf.origin.x, tsf.origin.y, width, tsf.size.height))
            cols = list(table.tableColumns() or ())
            if cols:
                fixed_w = sum(float(c.width()) for c in cols[:-1])
                cols[-1].setWidth_(max(60.0, width - fixed_w))
            tf = table.frame()
            table.setFrameSize_(F.NSMakeSize(width, tf.size.height))
            table.tile()

        doc_size = doc.frame().size
        doc.setFrameSize_(F.NSMakeSize(content_width, doc_size.height))
        return True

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
        table = CopyableTableView.alloc().initWithFrame_(rect(0, 0, width, table_height))
        table.setIdentifier_(identifier)
        if accessibility:
            table.setAccessibilityLabel_(accessibility)
        table.setRowHeight_(HISTORY_TABLE_ROW_HEIGHT)
        table.setUsesAlternatingRowBackgroundColors_(True)
        if hasattr(table, "setAllowsMultipleSelection_"):
            table.setAllowsMultipleSelection_(True)
        table.setHeaderView_(A.NSTableHeaderView.alloc().initWithFrame_(rect(0, 0, width, 24)))
        numeric_font = T.label_font(role="caption", numeric=True)
        for key, title, col_w in columns:
            col = A.NSTableColumn.alloc().initWithIdentifier_(key)
            col.setTitle_(title)
            col.setWidth_(col_w)
            col.setMinWidth_(40)
            cell = A.NSTextFieldCell.alloc().init()
            cell.setFont_(numeric_font)
            if key in _NUMERIC_COLUMNS:
                cell.setAlignment_(A.NSTextAlignmentRight)
                if hasattr(col, "headerCell") and col.headerCell() is not None:
                    col.headerCell().setAlignment_(A.NSTextAlignmentRight)
            col.setDataCell_(cell)
            if hasattr(F, "NSSortDescriptor") and hasattr(col, "setSortDescriptorPrototype_"):
                col.setSortDescriptorPrototype_(
                    F.NSSortDescriptor.sortDescriptorWithKey_ascending_(key, True)
                )
            table.addTableColumn_(col)
        self._ui._history_table_sources.append(source)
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
        self._ui.history_data_table = table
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
