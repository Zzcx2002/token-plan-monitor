"""Metered-mode history header controls, chart panel, and table for macOS."""
from __future__ import annotations

import AppKit as A

from ..core.history_chart import PLOT_HEIGHT, X_AXIS_HEIGHT, Y_AXIS_WIDTH
from ..core.presentation import HISTORY_TABLE_COLLAPSE, HISTORY_TABLE_TITLE
from ..metered.chart import METERED_METRIC_KEYS, METERED_METRIC_LABELS, build_metered_chart
from ..metered.presentation import format_currency_pairs, format_tokens
from . import theme as T
from .metered_views import MeteredChartView, MeteredTableDataSource
from .widgets import (
    HISTORY_WIDTH,
    SECONDARY,
    FocusButton,
    KeyboardSegments,
    button,
    card_surface,
    disambiguate_titles,
    disclosure_image,
    label,
    rect,
    set_popup_titles,
)


def metered_history_currencies(accounts) -> tuple[str, ...]:
    """Return ordered unique currencies across configured metered accounts."""
    return tuple(dict.fromkeys(
        c for a in accounts if (c := getattr(getattr(a, "config", a), "currency", ""))
    ))


class HistoryMeteredMixin:
    """Mixin providing metered-mode history rendering and controls."""

    def _create_metered_history_controls(self, header) -> None:
        self.history_metered_account_control = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
            rect(HISTORY_WIDTH - T.PAGE_INSET - 304, 10, 184, 28), False,
        )
        self.history_metered_account_control.setAutoresizingMask_(A.NSViewMinXMargin)
        self.history_metered_account_control.setTarget_(self.actions)
        self.history_metered_account_control.setAction_("menuAction:")
        self.history_metered_account_control.setIdentifier_("metered-history-account")
        self.history_metered_account_control.setHidden_(True)
        header.addSubview_(self.history_metered_account_control)

        self.history_metered_metric_control = KeyboardSegments.alloc().initWithFrame_(
            rect(HISTORY_WIDTH - T.PAGE_INSET - 246, 62, 246, 30),
        )
        self.history_metered_metric_control.setAutoresizingMask_(A.NSViewMinXMargin)
        self.history_metered_metric_control.setSegmentCount_(len(METERED_METRIC_KEYS))
        for idx, mkey in enumerate(METERED_METRIC_KEYS):
            self.history_metered_metric_control.setLabel_forSegment_(METERED_METRIC_LABELS[mkey], idx)
            self.history_metered_metric_control.setWidth_forSegment_(80, idx)
        self.history_metered_metric_control.setTarget_(self.actions)
        self.history_metered_metric_control.setAction_("menuAction:")
        self.history_metered_metric_control.setIdentifier_("metered-history-metric")
        self.history_metered_metric_control.setHidden_(True)
        header.addSubview_(self.history_metered_metric_control)

        self.history_metered_currency_control = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
            rect(HISTORY_WIDTH - T.PAGE_INSET - 390, 10, 78, 28), False,
        )
        self.history_metered_currency_control.setAutoresizingMask_(A.NSViewMinXMargin)
        self.history_metered_currency_control.setTarget_(self.actions)
        self.history_metered_currency_control.setAction_("menuAction:")
        self.history_metered_currency_control.setIdentifier_("metered-history-currency")
        self.history_metered_currency_control.setAccessibilityLabel_("按量历史币种")
        self.history_metered_currency_control.setHidden_(True)
        header.addSubview_(self.history_metered_currency_control)

    def _render_metered_history_header(self) -> None:
        self.history.setTitle_("API 按量监控 · 用量历史")
        self.history_title.setStringValue_("按量花费与 Token 历史")
        self.history_plan_control.setHidden_(True)
        if hasattr(self, "history_plan_account_control"):
            self.history_plan_account_control.setHidden_(True)
        self.history_kind_control.setHidden_(True)
        self.history_assign_button.setHidden_(True)
        self.history_metered_account_control.setHidden_(False)
        self.history_metered_metric_control.setHidden_(False)

        acct_choices = [None] + [a.config.account_id for a in self.metered_state.accounts]
        acct_titles = disambiguate_titles(
            ["全部按量账号"] + [a.config.label for a in self.metered_state.accounts], acct_choices,
        )
        if (acct_choices, acct_titles) != getattr(self, "_metered_history_account_state", None):
            set_popup_titles(self.history_metered_account_control, acct_titles)
        self._metered_history_account_state = (acct_choices, acct_titles)
        self._metered_history_account_choices = acct_choices
        sel_id = getattr(self, "metered_history_account", None)
        if sel_id not in acct_choices:
            sel_id = None
            self.metered_history_account = None
        self.history_metered_account_control.selectItemAtIndex_(acct_choices.index(sel_id))

        currencies = metered_history_currencies(self.metered_state.accounts)
        self._metered_history_currencies = currencies
        show_curr = sel_id is None and len(currencies) > 1
        curr_ctrl = getattr(self, "history_metered_currency_control", None)
        if curr_ctrl is not None:
            curr_ctrl.setHidden_(not show_curr)
            if show_curr:
                if getattr(self, "metered_history_currency", None) not in currencies:
                    self.metered_history_currency = currencies[0]
                if tuple(currencies) != getattr(self, "_metered_history_currency_titles", None):
                    set_popup_titles(curr_ctrl, list(currencies))
                    self._metered_history_currency_titles = tuple(currencies)
                curr_ctrl.selectItemAtIndex_(currencies.index(self.metered_history_currency))

        metric = getattr(self, "metered_history_metric", "cost")
        if metric not in METERED_METRIC_KEYS:
            metric = "cost"
        self.history_metered_metric_control.setSelectedSegment_(METERED_METRIC_KEYS.index(metric))

        month_val, _ = format_currency_pairs(self.metered_state.totals_month)
        self.history_context.setStringValue_(
            f"本月累计 {month_val} · {format_tokens(self.metered_state.total_tokens_month)} tokens"
        )
        refreshing = bool(getattr(self.metered_state, "is_refreshing", False))
        self.history_refresh_button.setTitle_("正在刷新…" if refreshing else "立即刷新")
        self.history_refresh_button.setIdentifier_("metered-refresh")
        self.history_refresh_button.setEnabled_(not refreshing)

    def select_metered_history_account(self):
        choices = getattr(self, "_metered_history_account_choices", [None])
        idx = self.history_metered_account_control.indexOfSelectedItem()
        if 0 <= idx < len(choices):
            self.metered_history_account = choices[idx]
            self.render_history(animate_chart=True)

    def select_metered_history_metric(self):
        idx = self.history_metered_metric_control.selectedSegment()
        if 0 <= idx < len(METERED_METRIC_KEYS):
            self.metered_history_metric = METERED_METRIC_KEYS[idx]
            self.render_history_document(animate_chart=True)

    def select_metered_history_currency(self):
        currencies = getattr(self, "_metered_history_currencies", ())
        ctrl = getattr(self, "history_metered_currency_control", None)
        if ctrl is None:
            return
        idx = ctrl.indexOfSelectedItem()
        if 0 <= idx < len(currencies):
            self.metered_history_currency = currencies[idx]
            self.render_history_document(animate_chart=True)

    def _render_metered_history_document(
        self, content, y, content_width, width, *, animate_chart=False, animate_table=False
    ):
        x = T.PAGE_INSET + T.GUTTER
        card_w = max(1, content_width - T.PAGE_INSET)
        sel_acct = getattr(self, "metered_history_account", None)
        metric = getattr(self, "metered_history_metric", "cost")

        acct_obj = next(
            (a for a in self.metered_state.accounts if a.config.account_id == sel_acct),
            None,
        )
        currencies = metered_history_currencies(self.metered_state.accounts)
        if acct_obj is not None:
            currency = acct_obj.config.currency
        elif len(currencies) > 1:
            curr = getattr(self, "metered_history_currency", None)
            currency = curr if curr in currencies else currencies[0]
        elif currencies:
            currency = currencies[0]
        else:
            currency = "CNY"
        daily_budget = acct_obj.config.daily_budget if acct_obj is not None else None
        raw_events = self.metered_state.events
        geom = build_metered_chart(
            self.metered_state.daily_buckets,
            raw_events,
            self.history_range,
            metric,
            max(1.0, width - Y_AXIS_WIDTH),
            account_id=sel_acct,
            daily_budget=daily_budget,
            currency=currency,
            now=self.history_end,
        )
        self._history_geometries[f"metered:{metric}"] = geom

        start = y
        y += 12
        table_key = f"metered-{metric}"
        expanded = table_key in self.history_table_expanded
        btn_w = 132
        if geom.rows:
            self.history_disclosure = button(
                content, HISTORY_TABLE_COLLAPSE if expanded else HISTORY_TABLE_TITLE,
                x + width - btn_w, y - 2, btn_w, self.actions, f"history-table:{table_key}",
                view_type=FocusButton, bezel="recessed", height=28,
            )
            self.history_disclosure.setImage_(disclosure_image(expanded, 10))
            self.history_disclosure.setImagePosition_(A.NSImageRight)
        title_w = max(1, width - (btn_w + 10 if geom.rows else 0))
        y += label(content, f"按量 · {METERED_METRIC_LABELS.get(metric, metric)}（{currency}）",
                   x, y, title_w, role="kind", bold=True)
        subtitle = "实心柱为官方账单，虚线框为实时估算" if metric == "cost" else (
            "蓝=输入 · 绿=缓存命中 · 琥珀=输出 · 紫=推理" if metric == "tokens" else "提示词缓存命中占比"
        )
        y += label(content, subtitle, x, y + 2, title_w, role="caption", color=SECONDARY) + 12

        if geom.empty_reason:
            y += label(content, geom.empty_reason, x, y, width, role="body", color=SECONDARY) + 12
        else:
            chart = MeteredChartView.alloc().initWithFrame_(rect(x, y, width, PLOT_HEIGHT + X_AXIS_HEIGHT))
            chart.set_chart(geom, animate=animate_chart)
            chart.setIdentifier_(f"metered-chart-{metric}")
            content.addSubview_(chart)
            self._history_charts[table_key] = chart
            y += PLOT_HEIGHT + X_AXIS_HEIGHT + 8
            if expanded and geom.rows:
                y += self._metered_history_table(content, geom, y, width, animate=animate_table) + 8

        card_surface(content, start, card_w, y - start, x=T.PAGE_INSET)
        return y + 8

    def _metered_history_table(self, content, geom, y, width, *, animate=False):
        columns = [
            ("bucket", "时间", 72.0),
            ("source", "口径", 76.0),
            ("cost", "花费", 88.0),
            ("tokens", "Tokens", 88.0),
            ("cache", "缓存命中", max(60.0, width - 324.0)),
        ]
        source = MeteredTableDataSource.alloc().initWithRows_(geom.rows)
        return self._mount_history_table(
            content, y, width, f"metered-table-{geom.metric_key}",
            columns, source, len(geom.rows), animate=animate,
        )
