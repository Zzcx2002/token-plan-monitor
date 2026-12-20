"""Dedicated Token Usage Statistics window controller for macOS AppKit."""
from __future__ import annotations

import time
from datetime import UTC, datetime

import AppKit as A
import Foundation as F

from ..metered.models import MeteredViewState
from ..metered.presentation import format_tokens
from ..metered.token_presentation import (
    DIMENSION_COLOR_ROLES,
    TokenDeltaTracker,
    TokenStatsViewModel,
    build_token_stats_view_model,
    format_token_stats_clipboard,
    format_token_stats_csv,
)
from ..metered.token_stats import (
    TOKEN_RANGE_KEYS,
    TOKEN_RANGE_LABELS,
    TOKEN_SORT_KEYS,
    TOKEN_SORT_LABELS,
    TokenStatsSnapshot,
    build_token_stats,
    canonical_model_key,
)
from . import motion as M
from . import theme as T
from .brand_icons import token_stats_model_brand_icons, token_stats_source_brand_icons
from .controller_base import UiController
from .controls import FocusButton, KeyboardSegments, StatusPill
from .metered_views import CopyPillButton, SegmentedPillView
from .token_stats_views import (
    CacheHitRingView,
    FourSegmentTokenBarView,
    ModelShareBarView,
    TokenModelCardView,
    TokenSparklineView,
    TokenStatsViewHelper,
)
from .widgets import (
    SECONDARY,
    FlippedView,
    alert,
    button,
    rect,
    set_popup_titles,
    text_label,
    window_scaffold,
)
from .window_views import DetailsWindow

TOKEN_STATS_WIDTH = 580.0
TOKEN_STATS_HEIGHT = 600.0
TOKEN_STATS_MIN_WIDTH = 520.0
TOKEN_STATS_MIN_HEIGHT = 420.0
_HEADER_HEIGHT = 88.0
_FOOTER_HEIGHT = 56.0
_COUNT_UP_STEPS = 8
_COUNT_UP_INTERVAL = 0.025
_DIM_LEGEND_ITEMS: tuple[tuple[str, str], ...] = (
    ("input", "输入"),
    ("cache_read", "缓存读"),
    ("cache_write", "缓存写"),
    ("pure_output", "输出"),
    ("reasoning", "思考"),
)


class _TokenStatsTarget(F.NSObject):
    def initWithController_(self, ctrl):
        self = self.init()
        if self is None:
            return None
        self._ctrl = ctrl
        return self

    def rangeChanged_(self, sender):
        idx = int(sender.selectedSegment())
        if 0 <= idx < len(TOKEN_RANGE_KEYS):
            self._ctrl.set_range(TOKEN_RANGE_KEYS[idx])

    def modelPopupChanged_(self, sender):
        self._ctrl.select_model_index(int(sender.indexOfSelectedItem()))

    def sourcePopupChanged_(self, sender):
        self._ctrl.select_source_index(int(sender.indexOfSelectedItem()))

    def sortPopupChanged_(self, sender):
        self._ctrl.select_sort_index(int(sender.indexOfSelectedItem()))

    def resetSession_(self, sender):
        self._ctrl.reset_token_stats_session()

    def clearModelFocus_(self, sender):
        self._ctrl.focus_token_model(None)

    def exportCsv_(self, sender):
        self._ctrl.export_token_stats_csv()

    def closeWindow_(self, sender):
        win = getattr(self._ctrl._ui, "token_stats_window", None)
        if win is not None:
            win.performClose_(None)

    def countUpTick_(self, timer):
        self._ctrl._advance_count_up()


class TokenStatsWindowController(UiController):
    """Manage the dedicated resizable Token Usage Statistics window."""

    def __init__(self, ui) -> None:
        super().__init__(ui)
        self._range_key = "today"
        self._source_filter = "all"
        self._model_filter: str | None = None
        self._sort_key = "total"
        self._sparkline_mode = "dimension"
        self._delta_tracker = TokenDeltaTracker()
        self._last_snapshot: TokenStatsSnapshot | None = None
        self._last_vm: TokenStatsViewModel | None = None
        self._model_options: tuple[tuple[str, str], ...] = ()
        self._source_options: tuple[tuple[str, str], ...] = ()
        self._last_model_titles: tuple[str, ...] = ()
        self._last_source_titles: tuple[str, ...] = ()
        self._model_cards: dict[str, TokenModelCardView] = {}
        self._kpi_cards: list[tuple[object, object, object, object, object]] = []
        self._prev_kpi_values: list[str] = ["", "", "", ""]
        self._prev_kpi_raw: list[int] = [0, 0, 0, 0]
        self._prev_model_totals: dict[str, int] = {}
        self._count_up_timer = None
        self._count_up_step = 0
        self._count_up_kpi0: tuple[int, int, str] | None = None
        self._count_up_models: dict[str, tuple[int, int, str]] = {}
        self._session_started_at = datetime.now(UTC)
        self._last_metered_revision = None
        self._last_local_date = None
        self._last_live_event_at = None
        self._dim_legend_items: list[tuple[object, object]] = []
        self._cache_ring: CacheHitRingView | None = None
        self._empty_views: list[object] = []
        self._target = None

    def show_token_stats(self, model_filter: str | None = None) -> None:
        rendered = False
        if model_filter is not None:
            prev = self._model_filter
            self.focus_token_model(model_filter, toggle=False)
            rendered = (self._model_filter != prev) and (getattr(self._ui, "token_stats_window", None) is not None)
        if getattr(self._ui, "token_stats_window", None) is None:
            self.create_token_stats_shell()
            rendered = False
        if not rendered:
            self.render_token_stats(animate=True)
        self._ui.activate(self._ui.token_stats_window)

    def create_token_stats_shell(self) -> None:
        win = self._ui.window(
            "Token 用量统计",
            TOKEN_STATS_WIDTH,
            TOKEN_STATS_HEIGHT,
            window_type=DetailsWindow,
            persist_key="token_stats",
            min_w=TOKEN_STATS_MIN_WIDTH,
        )
        win.setMinSize_(F.NSMakeSize(TOKEN_STATS_MIN_WIDTH, TOKEN_STATS_MIN_HEIGHT))
        self._ui.token_stats_window = win
        self._target = _TokenStatsTarget.alloc().initWithController_(self)

        root, header, scroll, footer = window_scaffold(
            win, TOKEN_STATS_WIDTH, _HEADER_HEIGHT, _FOOTER_HEIGHT,
        )
        self._ui.token_stats_root = root
        self._ui.token_stats_header = header
        self._ui.token_stats_scroll = scroll
        self._ui.token_stats_footer = footer

        self._header_seam = T.surface(header, 0, _HEADER_HEIGHT - T.SEAM_HEIGHT, TOKEN_STATS_WIDTH, T.SEAM_HEIGHT, fill="seam")
        self._header_seam.setAutoresizingMask_(A.NSViewWidthSizable)

        # Row 1: Range segments + LIVE pill + Reset Session
        self._range_seg = KeyboardSegments.alloc().initWithFrame_(rect(T.PAGE_INSET, 10.0, 246.0, 28.0))
        self._range_seg.setSegmentCount_(len(TOKEN_RANGE_KEYS))
        for idx, rk in enumerate(TOKEN_RANGE_KEYS):
            self._range_seg.setLabel_forSegment_(TOKEN_RANGE_LABELS[rk], idx)
            self._range_seg.setWidth_forSegment_(62.0 if idx == 0 else 44.0, idx)
        self._range_seg.setSelectedSegment_(TOKEN_RANGE_KEYS.index(self._range_key))
        self._range_seg.setTarget_(self._target)
        self._range_seg.setAction_("rangeChanged:")
        self._range_seg.setAccessibilityLabel_("统计时间范围")
        header.addSubview_(self._range_seg)

        self._live_pill = StatusPill.alloc().initWithFrame_(rect(290.0, 14.0, 96.0, 20.0))
        header.addSubview_(self._live_pill)

        btn_y = (_FOOTER_HEIGHT - T.BUTTON_HEIGHT) / 2.0
        self._reset_btn = FocusButton.alloc().initWithFrame_(rect(TOKEN_STATS_WIDTH - T.PAGE_INSET - 74.0, 11.0, 74.0, 26.0))
        self._reset_btn.setBezelStyle_(A.NSBezelStyleRounded)
        self._reset_btn.setTitle_("重置会话")
        self._reset_btn.setFont_(T.sized_font(11.5, "medium"))
        self._reset_btn.setTarget_(self._target)
        self._reset_btn.setAction_("resetSession:")
        self._reset_btn.setAccessibilityLabel_("重置当前会话统计")
        self._reset_btn.setHidden_(self._range_key != "session")
        header.addSubview_(self._reset_btn)

        # Row 2: Model popup + Source popup + Sort popup + Back to all chip
        self._model_popup = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(rect(T.PAGE_INSET, 48.0, 180.0, 26.0), False)
        self._model_popup.setTarget_(self._target)
        self._model_popup.setAction_("modelPopupChanged:")
        self._model_popup.setAccessibilityLabel_("筛选模型")
        header.addSubview_(self._model_popup)

        self._source_popup = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(rect(T.PAGE_INSET + 188.0, 48.0, 120.0, 26.0), False)
        self._source_popup.setTarget_(self._target)
        self._source_popup.setAction_("sourcePopupChanged:")
        self._source_popup.setAccessibilityLabel_("筛选来源")
        header.addSubview_(self._source_popup)

        self._sort_popup = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(rect(T.PAGE_INSET + 316.0, 48.0, 114.0, 26.0), False)
        self._sort_popup.setTarget_(self._target)
        self._sort_popup.setAction_("sortPopupChanged:")
        self._sort_popup.setAccessibilityLabel_("模型排序方式")
        set_popup_titles(self._sort_popup, [TOKEN_SORT_LABELS[k] for k in TOKEN_SORT_KEYS])
        self._sort_popup.selectItemAtIndex_(TOKEN_SORT_KEYS.index(self._sort_key))
        header.addSubview_(self._sort_popup)

        self._clear_focus_btn = FocusButton.alloc().initWithFrame_(rect(T.PAGE_INSET + 438.0, 49.0, 78.0, 24.0))
        self._clear_focus_btn.setBezelStyle_(A.NSBezelStyleRecessed)
        self._clear_focus_btn.setTitle_("返回全部")
        self._clear_focus_btn.setFont_(T.sized_font(11.0, "medium"))
        self._clear_focus_btn.setTarget_(self._target)
        self._clear_focus_btn.setAction_("clearModelFocus:")
        self._clear_focus_btn.setAccessibilityLabel_("清除模型聚焦")
        self._clear_focus_btn.setHidden_(True)
        header.addSubview_(self._clear_focus_btn)

        # Footer buttons (uniform T.BUTTON_HEIGHT = 32pt)
        self._copy_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET, btn_y, 96.0, T.BUTTON_HEIGHT))
        self._copy_btn.setBezelStyle_(A.NSBezelStyleRounded)
        self._copy_btn.setFont_(T.sized_font(12.0, "medium"))
        self._copy_btn.setAccessibilityLabel_("复制 Token 统计摘要")
        self._copy_btn.configure("复制摘要", "")
        footer.addSubview_(self._copy_btn)

        self._export_btn = FocusButton.alloc().initWithFrame_(rect(T.PAGE_INSET + 104.0, btn_y, 92.0, T.BUTTON_HEIGHT))
        self._export_btn.setBezelStyle_(A.NSBezelStyleRounded)
        self._export_btn.setTitle_("导出 CSV")
        self._export_btn.setFont_(T.sized_font(12.0, "medium"))
        self._export_btn.setTarget_(self._target)
        self._export_btn.setAction_("exportCsv:")
        self._export_btn.setAccessibilityLabel_("导出 Token 统计为 CSV")
        footer.addSubview_(self._export_btn)

        self._settings_btn = button(
            footer, "按量设置", T.PAGE_INSET + 204.0, btn_y, 88.0,
            self._ui.actions, "open-metered-settings", height=T.BUTTON_HEIGHT,
        )
        self._settings_btn.setAccessibilityLabel_("打开按量设置")
        self._close_btn = FocusButton.alloc().initWithFrame_(rect(TOKEN_STATS_WIDTH - T.PAGE_INSET - 76.0, btn_y, 76.0, T.BUTTON_HEIGHT))
        self._close_btn.setBezelStyle_(A.NSBezelStyleRounded)
        self._close_btn.setTitle_("关闭")
        self._close_btn.setFont_(T.sized_font(12.0, "medium"))
        self._close_btn.setTarget_(self._target)
        self._close_btn.setAction_("closeWindow:")
        self._close_btn.setAccessibilityLabel_("关闭 Token 统计窗口")
        footer.addSubview_(self._close_btn)

        # Persistent scroll document views
        doc_w = max(240.0, TOKEN_STATS_WIDTH)
        doc = FlippedView.alloc().initWithFrame_(rect(0.0, 0.0, doc_w, 438.0))
        scroll.setDocumentView_(doc)
        self._doc = doc
        self._build_static_document_sections(doc, doc_w)
        self._wire_focus_chain()
        self.layout_token_stats()

    def _wire_focus_chain(self) -> None:
        order = [
            getattr(self, "_range_seg", None),
            getattr(self, "_reset_btn", None),
            getattr(self, "_model_popup", None),
            getattr(self, "_source_popup", None),
            getattr(self, "_sort_popup", None),
            getattr(self, "_clear_focus_btn", None),
            getattr(self, "_mode_toggle", None),
            getattr(self, "_copy_btn", None),
            getattr(self, "_export_btn", None),
            getattr(self, "_settings_btn", None),
            getattr(self, "_close_btn", None),
        ]
        visible = [v for v in order if v is not None and not v.isHidden()]
        for cur, nxt in zip(visible, visible[1:] + visible[:1]):
            cur.setNextKeyView_(nxt)

    def _build_static_document_sections(self, doc, doc_w: float) -> None:
        # 4-card Bento KPI grid (unified hairline border + 20pt kpi_hero font)
        self._kpi_cards = []
        for idx in range(4):
            card = T.surface(doc, 0, 0, 120, 78, fill="card", corner=T.RADIUS_CARD,
                             border="hairline", border_width=1.0)
            t_lbl = text_label(card, "", 10.0, 9.0, 100.0, size=10.5, color=SECONDARY)
            v_lbl = text_label(card, "0", 10.0, 26.0, 100.0, size=20.0, bold=True, numeric=True)
            v_lbl.setFont_(T.label_font(role="kpi_hero", numeric=True))
            s_lbl = text_label(card, "", 10.0, 54.0, 100.0, size=10.0, color=SECONDARY, numeric=True)
            for lbl in (t_lbl, v_lbl, s_lbl):
                lbl.setMaximumNumberOfLines_(1)
                lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            d_pill = StatusPill.alloc().initWithFrame_(rect(10.0, 6.0, 48.0, 20.0))
            d_pill.setHidden_(True)
            card.addSubview_(d_pill)
            if idx == 3:
                ring = CacheHitRingView.alloc().initWithFrame_(rect(78.0, 18.0, 36.0, 36.0))
                card.addSubview_(ring)
                self._cache_ring = ring
            self._kpi_cards.append((card, t_lbl, v_lbl, s_lbl, d_pill))

        # Global overview card: 3 titled hairline-divided sections
        self._global_card = T.surface(
            doc, 0, 0, doc_w - 2 * T.PAGE_INSET, 240.0,
            fill="card", corner=T.RADIUS_CARD, border="hairline", border_width=1.0,
        )
        self._share_title = text_label(self._global_card, "模型占比", 12.0, 10.0, 160.0, size=11.5, bold=True)
        self._share_bar = ModelShareBarView.alloc().initWithFrame_(rect(12.0, 30.0, 480.0, 34.0))
        self._global_card.addSubview_(self._share_bar)

        self._global_sep1 = T.surface(self._global_card, 12.0, 72.0, 480.0, 1.0, fill="seam", behind=False)

        self._dim_title = text_label(self._global_card, "Token 构成", 12.0, 82.0, 160.0, size=11.5, bold=True)
        self._global_dim_bar = FourSegmentTokenBarView.alloc().initWithFrame_(rect(12.0, 102.0, 480.0, 8.0))
        self._global_card.addSubview_(self._global_dim_bar)

        self._dim_legend_items = []
        lx = 12.0
        for dim_key, dim_label in _DIM_LEGEND_ITEMS:
            mkey = DIMENSION_COLOR_ROLES[dim_key][1]
            dot = T.surface(self._global_card, lx, 118.0, 7.0, 7.0, fill=f"metered-{mkey}", corner="pill", behind=False)
            lbl = text_label(self._global_card, dim_label, lx + 11.0, 114.0, 48.0, size=10.0, color=SECONDARY)
            lbl.setMaximumNumberOfLines_(1)
            self._dim_legend_items.append((dot, lbl))
            lx += 62.0

        self._global_sep2 = T.surface(self._global_card, 12.0, 134.0, 480.0, 1.0, fill="seam", behind=False)

        self._trend_title = text_label(self._global_card, "活跃趋势", 12.0, 144.0, 120.0, size=11.5, bold=True)
        self._mode_toggle = SegmentedPillView.alloc().initWithFrame_(rect(80.0, 141.0, 136.0, 22.0))
        self._mode_toggle.configure(
            ("按维度", "按模型"),
            0 if self._sparkline_mode == "dimension" else 1,
            self._on_sparkline_mode_changed,
        )
        self._mode_toggle.setAccessibilityLabel_("趋势图堆叠模式")
        self._global_card.addSubview_(self._mode_toggle)

        self._sparkline = TokenSparklineView.alloc().initWithFrame_(rect(12.0, 168.0, 480.0, 84.0))
        self._global_card.addSubview_(self._sparkline)

        self._models_header = text_label(doc, "分模型明细", T.PAGE_INSET, 0.0, 240.0, size=12.5, bold=True)

        # Empty state container
        self._empty_card = T.surface(
            doc, T.PAGE_INSET, 0.0, doc_w - 2 * T.PAGE_INSET, 128.0,
            fill="card", corner=T.RADIUS_CARD, border="hairline", border_width=1.0,
        )
        self._empty_title_lbl = text_label(self._empty_card, "", 16.0, 20.0, 400.0, size=14.0, bold=True, color=T.TEXT)
        self._empty_sub_lbl = text_label(self._empty_card, "", 16.0, 46.0, 400.0, size=12.0, color=SECONDARY)
        self._empty_sub_lbl.setMaximumNumberOfLines_(2)
        self._empty_cta_btn = button(
            self._empty_card, "前往开启本机日志", 16.0, 86.0, 152.0,
            self._ui.actions, "open-metered-settings", accent=True, height=28,
        )
        self._empty_card.setHidden_(True)

    def _on_sparkline_mode_changed(self, idx: int) -> None:
        self._sparkline_mode = "model" if idx == 1 else "dimension"
        if self._last_snapshot is not None:
            self._sparkline.set_snapshot(self._last_snapshot, mode=self._sparkline_mode, animate=True)

    def set_range(self, range_key: str) -> None:
        if range_key in TOKEN_RANGE_KEYS and range_key != self._range_key:
            self._range_key = range_key
            self._delta_tracker.reset()
            self.render_token_stats(animate=True)

    def select_model_index(self, idx: int) -> None:
        if 0 <= idx < len(self._model_options):
            key = self._model_options[idx][0]
            self.focus_token_model(None if key == "__all__" else key, toggle=False)

    def select_source_index(self, idx: int) -> None:
        if 0 <= idx < len(self._source_options):
            src = self._source_options[idx][0]
            if src != self._source_filter:
                self._source_filter = src
                self._delta_tracker.reset()
                self.render_token_stats(animate=True)

    def select_sort_index(self, idx: int) -> None:
        if 0 <= idx < len(TOKEN_SORT_KEYS):
            sk = TOKEN_SORT_KEYS[idx]
            if sk != self._sort_key:
                self._sort_key = sk
                self.render_token_stats(animate=False)

    def focus_token_model(self, model_key: str | None, *, toggle: bool = True) -> None:
        normalized = canonical_model_key(model_key) if model_key and model_key.strip() else None
        if toggle:
            next_key = None if (normalized is None or normalized == self._model_filter) else normalized
        else:
            next_key = normalized
        if next_key == self._model_filter:
            return
        self._model_filter = next_key
        self._delta_tracker.reset()
        self.render_token_stats(animate=True)

    def reset_token_stats_session(self) -> None:
        rt = getattr(self._ui, "runtime", None)
        if rt is not None and hasattr(rt, "reset_token_session"):
            rt.reset_token_session()
        else:
            self._session_started_at = datetime.now(UTC)
        self._delta_tracker.reset()
        self.render_token_stats(animate=True)

    def refresh_if_visible(self, *, animate: bool = False) -> None:
        win = getattr(self._ui, "token_stats_window", None)
        if win is not None and win.isVisible():
            self.render_token_stats(animate=animate)

    def refresh_token_stats_clock(self, now: datetime | None = None) -> None:
        win = getattr(self._ui, "token_stats_window", None)
        if win is None or not win.isVisible():
            return
        check_now = now or datetime.now(UTC)
        local_date = check_now.astimezone().date() if now is not None else datetime.now().date()
        state = getattr(self._ui, "metered_state", None)
        rev = getattr(state, "revision", None)
        if local_date != getattr(self, "_last_local_date", None) or rev != getattr(self, "_last_metered_revision", None):
            self.render_token_stats(animate=False, now=check_now)
            return
        snap = self._last_snapshot
        if snap is None:
            return
        has_bursts = self._delta_tracker.has_active_bursts(time.monotonic())
        if not (snap.live_active or snap.recent_delta_tokens > 0 or has_bursts):
            return
        # On pure live-decay ticks with unchanged metered revision, avoid full 90d
        # rebuilds on every 1s tick; rebuild only when decay windows actually cross
        # or on short-range live views.
        last_ev = getattr(self, "_last_live_event_at", None)
        elapsed = (check_now - last_ev).total_seconds() if last_ev is not None else 999.0
        if snap.range_key in ("30d", "90d") and not has_bursts and elapsed < 15.0:
            return
        self.render_token_stats(animate=False, now=check_now)

    def _cancel_count_up(self) -> None:
        if self._count_up_timer is not None:
            self._count_up_timer.invalidate()
            self._count_up_timer = None
        self._count_up_kpi0 = None
        self._count_up_models = {}

    def _start_count_up(self, kpi0_anim, model_anims) -> None:
        self._cancel_count_up()
        if (kpi0_anim is None and not model_anims) or M.prefers_reduced_motion():
            if kpi0_anim is not None and self._kpi_cards:
                self._kpi_cards[0][2].setStringValue_(kpi0_anim[2])
            for mk, (_f, _t, final_txt) in model_anims.items():
                cv = self._model_cards.get(mk)
                if cv is not None:
                    cv.set_display_total_text(final_txt)
            return
        win = getattr(self._ui, "token_stats_window", None)
        if win is None or not win.isVisible() or self._target is None:
            return
        self._count_up_step = 0
        self._count_up_kpi0 = kpi0_anim
        self._count_up_models = model_anims
        self._count_up_timer = F.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            _COUNT_UP_INTERVAL, self._target, "countUpTick:", None, True,
        )

    def _advance_count_up(self) -> None:
        self._count_up_step += 1
        t = min(1.0, self._count_up_step / float(_COUNT_UP_STEPS))
        eased = 1.0 - (1.0 - t) ** 3
        if self._count_up_kpi0 is not None and self._kpi_cards:
            start, end, final_txt = self._count_up_kpi0
            val = final_txt if t >= 1.0 else format_tokens(round(start + (end - start) * eased))
            self._kpi_cards[0][2].setStringValue_(val)
        for mk, (start, end, final_txt) in self._count_up_models.items():
            cv = self._model_cards.get(mk)
            if cv is not None:
                val = final_txt if t >= 1.0 else format_tokens(round(start + (end - start) * eased))
                cv.set_display_total_text(val)
        if t >= 1.0:
            self._cancel_count_up()

    def sync_accessibility_animations(self) -> None:
        if hasattr(self, "_live_pill"):
            live = bool(getattr(self._last_snapshot, "live_active", False))
            self._live_pill.set_pulsing(live)
        for card_view in self._model_cards.values():
            M.set_pulse_animation(card_view._active_dot.layer(), bool(getattr(card_view, "_is_active", False)))

    def stop_token_stats_animations(self) -> None:
        self._cancel_count_up()
        if hasattr(self, "_live_pill"):
            self._live_pill.set_pulsing(False)
        for card_view in self._model_cards.values():
            M.set_pulse_animation(card_view._active_dot.layer(), False)

    def export_token_stats_csv(self) -> None:
        snap = self._last_snapshot
        if snap is None or not snap.models:
            return
        panel = A.NSSavePanel.savePanel()
        panel.setNameFieldStringValue_(f"token-stats-{snap.range_key}.csv")
        if hasattr(panel, "setAllowedFileTypes_"):
            panel.setAllowedFileTypes_(["csv"])
        if panel.runModal() != getattr(A, "NSModalResponseOK", 1):
            return
        url = panel.URL()
        if url is None:
            return
        path = str(url.path()) if hasattr(url, "path") else str(url)
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                fh.write(format_token_stats_csv(snap))
            alert(f"已导出到 {path}", title="导出成功")
        except OSError as exc:
            alert(str(exc), title="导出失败")

    def _layout_header_controls(self, w: float) -> None:
        range_w = 246.0
        self._range_seg.setFrame_(rect(T.PAGE_INSET, 10.0, range_w, 28.0))
        reset_w = 74.0
        self._reset_btn.setFrame_(rect(w - T.PAGE_INSET - reset_w, 11.0, reset_w, 26.0))
        right_limit = (w - T.PAGE_INSET - reset_w - 8.0) if not self._reset_btn.isHidden() else (w - T.PAGE_INSET)
        left_limit = T.PAGE_INSET + range_w + 8.0
        max_pill_w = max(40.0, right_limit - left_limit)
        pill_w = min(float(self._live_pill.frame().size.width), max_pill_w)
        pill_x = max(left_limit, right_limit - pill_w)
        self._live_pill.setFrame_(rect(pill_x, 14.0, pill_w, 20.0))
        if hasattr(self._live_pill, "_label") and self._live_pill._label is not None:
            lf = self._live_pill._label.frame()
            lbl_w = max(12.0, pill_w - 19.0 - 9.0)
            self._live_pill._label.setMaximumNumberOfLines_(1)
            self._live_pill._label.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            self._live_pill._label.setFrame_(rect(19.0, lf.origin.y, lbl_w, lf.size.height))

        avail_w = max(240.0, w - 2 * T.PAGE_INSET)
        clear_visible = not self._clear_focus_btn.isHidden()
        clear_w = 72.0
        if clear_visible:
            self._clear_focus_btn.setFrame_(rect(w - T.PAGE_INSET - clear_w, 49.0, clear_w, 24.0))
        row2_w = avail_w - (clear_w + 8.0 if clear_visible else 0.0)
        gap = 8.0
        src_w = min(120.0, max(92.0, row2_w * 0.27))
        sort_w = min(114.0, max(96.0, row2_w * 0.28))
        model_w = max(120.0, row2_w - src_w - sort_w - 2 * gap)
        self._model_popup.setFrame_(rect(T.PAGE_INSET, 48.0, model_w, 26.0))
        self._source_popup.setFrame_(rect(T.PAGE_INSET + model_w + gap, 48.0, src_w, 26.0))
        self._sort_popup.setFrame_(rect(T.PAGE_INSET + model_w + src_w + 2 * gap, 48.0, sort_w, 26.0))

    def layout_token_stats(self, *, rebuild_charts: bool = True) -> None:
        root = getattr(self._ui, "token_stats_root", None)
        if root is None:
            return
        size = root.bounds().size
        w = max(TOKEN_STATS_MIN_WIDTH, float(size.width))
        h = max(TOKEN_STATS_MIN_HEIGHT, float(size.height))

        self._ui.token_stats_header.setFrame_(rect(0, 0, w, _HEADER_HEIGHT))
        self._header_seam.setFrame_(rect(0, _HEADER_HEIGHT - T.SEAM_HEIGHT, w, T.SEAM_HEIGHT))
        self._ui.token_stats_scroll.setFrame_(rect(0, _HEADER_HEIGHT, w, max(0.0, h - _HEADER_HEIGHT - _FOOTER_HEIGHT)))
        self._ui.token_stats_footer.setFrame_(rect(0, h - _FOOTER_HEIGHT, w, _FOOTER_HEIGHT))

        btn_y = (_FOOTER_HEIGHT - T.BUTTON_HEIGHT) / 2.0
        self._layout_header_controls(w)
        self._close_btn.setFrameOrigin_(F.NSMakePoint(w - T.PAGE_INSET - 76.0, btn_y))
        self._relayout_document(w, rebuild_charts=rebuild_charts)

    def render_token_stats(self, *, animate: bool = False, now: datetime | None = None) -> None:
        if getattr(self._ui, "token_stats_window", None) is None:
            return
        effective_now = now or datetime.now(UTC)
        state = getattr(self._ui, "metered_state", None) or MeteredViewState()
        rt = getattr(self._ui, "runtime", None)
        sess_start = (
            getattr(rt, "session_started_at", None)
            if (rt is not None and getattr(rt, "session_started_at", None) is not None)
            else self._session_started_at
        )
        snap = build_token_stats(
            state,
            range_key=self._range_key,
            source_filter=self._source_filter,
            model_filter=self._model_filter,
            sort_key=self._sort_key,
            now=effective_now,
            session_started_at=sess_start,
        )
        self._last_snapshot = snap
        self._last_metered_revision = getattr(state, "revision", None)
        self._last_local_date = effective_now.astimezone().date() if now is not None else datetime.now().date()
        live_times = [m.last_event_at for m in snap.models if m.last_event_at is not None]
        self._last_live_event_at = max(live_times) if live_times else None
        vm = build_token_stats_view_model(
            snap,
            delta_tracker=self._delta_tracker,
            now_mono=time.monotonic(),
        )
        self._last_vm = vm
        self._model_filter = snap.model_filter
        self._source_filter = snap.source_filter

        # Header controls sync
        self._range_seg.setSelectedSegment_(TOKEN_RANGE_KEYS.index(snap.range_key))
        self._reset_btn.setHidden_(snap.range_key != "session")
        self._live_pill.set_status(vm.live_badge_text, "ok" if vm.live_active else "muted")
        self._live_pill.set_pulsing(bool(vm.live_active))

        self._model_options = vm.available_model_options
        model_titles = tuple(lbl for _, lbl in self._model_options)
        if model_titles != self._last_model_titles:
            set_popup_titles(self._model_popup, model_titles, icon_ids=token_stats_model_brand_icons(self._model_options))
            self._last_model_titles = model_titles
        model_sel_idx = 0
        if snap.model_filter is not None:
            for idx, (k, _) in enumerate(self._model_options):
                if k == snap.model_filter:
                    model_sel_idx = idx
                    break
        if int(self._model_popup.indexOfSelectedItem()) != model_sel_idx:
            self._model_popup.selectItemAtIndex_(model_sel_idx)

        self._source_options = vm.available_source_options
        source_titles = tuple(lbl for _, lbl in self._source_options)
        if source_titles != self._last_source_titles:
            set_popup_titles(self._source_popup, source_titles, icon_ids=token_stats_source_brand_icons(self._source_options))
            self._last_source_titles = source_titles
        src_sel_idx = 0
        for idx, (k, _) in enumerate(self._source_options):
            if k == snap.source_filter:
                src_sel_idx = idx
                break
        if int(self._source_popup.indexOfSelectedItem()) != src_sel_idx:
            self._source_popup.selectItemAtIndex_(src_sel_idx)

        sort_idx = TOKEN_SORT_KEYS.index(snap.sort_key)
        if int(self._sort_popup.indexOfSelectedItem()) != sort_idx:
            self._sort_popup.selectItemAtIndex_(sort_idx)
        self._clear_focus_btn.setHidden_(snap.model_filter is None)

        doc_w = max(TOKEN_STATS_MIN_WIDTH, float(self._ui.token_stats_root.bounds().size.width))
        self._layout_header_controls(doc_w)

        # KPI cards (content only; _relayout_document handles positions/2x2 grid)
        kpi0_anim = None
        for idx, (kpi, (_card, t_lbl, v_lbl, s_lbl, d_pill)) in enumerate(zip(vm.kpis, self._kpi_cards)):
            t_lbl.setStringValue_(kpi.title)
            prev_val = self._prev_kpi_values[idx] if idx < len(self._prev_kpi_values) else ""
            prev_raw = self._prev_kpi_raw[idx] if idx < len(self._prev_kpi_raw) else 0
            if animate and idx == 0 and prev_raw > 0 and kpi.raw_value != prev_raw and not M.prefers_reduced_motion():
                kpi0_anim = (prev_raw, kpi.raw_value, kpi.value_text)
            else:
                v_lbl.setStringValue_(kpi.value_text)
            if animate and prev_val and prev_val != kpi.value_text:
                M.animate_number_tick(M.ensure_layer(v_lbl), 1)
            if idx < len(self._prev_kpi_values):
                self._prev_kpi_values[idx] = kpi.value_text
                self._prev_kpi_raw[idx] = int(kpi.raw_value)
            s_lbl.setStringValue_(kpi.subtitle)
            if kpi.delta_text:
                d_pill.set_status(kpi.delta_text, "ok")
                d_pill.setHidden_(False)
            else:
                d_pill.setHidden_(True)

        # Prepare model card stack before layout so container frames are final first
        desired_keys = [m.model_key for m in vm.models]
        for key in list(self._model_cards.keys()):
            if key not in desired_keys:
                view = self._model_cards.pop(key)
                M.set_pulse_animation(view._active_dot.layer(), False)
                if hasattr(view, "removeFromSuperview"):
                    view.removeFromSuperview()
                else:
                    view.setHidden_(True)

        card_w = max(240.0, doc_w - 2 * T.PAGE_INSET)
        for m in vm.models:
            if m.model_key not in self._model_cards:
                view = TokenModelCardView.alloc().initWithFrame_(
                    rect(T.PAGE_INSET, 0.0, card_w, TokenStatsViewHelper.CARD_HEIGHT)
                )
                self._doc.addSubview_(view)
                self._model_cards[m.model_key] = view

        has_models = bool(vm.models)
        self._models_header.setHidden_(not has_models)
        self._empty_card.setHidden_(has_models)
        if not has_models:
            self._empty_title_lbl.setStringValue_(vm.empty_title)
            self._empty_sub_lbl.setStringValue_(vm.empty_subtitle)
            self._empty_cta_btn.setHidden_(not vm.show_enable_logs_cta)

        # Footer export state (preserve active "已复制 ✓" timer); compute clipboard lazily on click
        copy_provider = lambda s=snap: format_token_stats_clipboard(s)
        if getattr(self._copy_btn, "_timer", None) is not None:
            self._copy_btn._copy_text = copy_provider
        else:
            self._copy_btn.configure("复制摘要", copy_provider)
        self._copy_btn.setEnabled_(bool(snap.models))
        self._export_btn.setEnabled_(bool(snap.models))

        # Layout frames FIRST, then render animated charts/cards once
        self._share_bar.set_segments(vm.model_share_segments, on_select=self.focus_token_model)
        self._relayout_document(doc_w, ordered_keys=desired_keys, rebuild_charts=False)
        self._wire_focus_chain()

        if self._cache_ring is not None and vm.kpis[3].hit_ratio is not None:
            self._cache_ring.set_ratio(vm.kpis[3].hit_ratio, animate=animate)
        self._global_dim_bar.set_segments(vm.global_segments, animate=animate)
        self._sparkline.set_snapshot(snap, mode=self._sparkline_mode, animate=animate)
        model_anims: dict[str, tuple[int, int, str]] = {}
        for m in vm.models:
            prev_total = self._prev_model_totals.get(m.model_key, 0)
            if animate and prev_total > 0 and m.total_tokens != prev_total and not M.prefers_reduced_motion():
                model_anims[m.model_key] = (prev_total, m.total_tokens, m.total_text)
            self._prev_model_totals[m.model_key] = m.total_tokens
            self._model_cards[m.model_key].update_model(
                m, width=card_w, on_select=self.focus_token_model, animate=animate,
            )
        if kpi0_anim is not None or model_anims:
            self._start_count_up(kpi0_anim, model_anims)
        else:
            self._cancel_count_up()

    def _relayout_document(
        self,
        doc_w: float,
        *,
        ordered_keys: list[str] | None = None,
        rebuild_charts: bool = True,
    ) -> None:
        if not hasattr(self, "_doc") or self._doc is None:
            return
        content_w = max(240.0, doc_w - 2 * T.PAGE_INSET)
        y = 14.0

        # 4-card Bento KPI grid (2x2 below 640pt window width)
        gap = 8.0
        two_by_two = doc_w < 640.0
        cols = 2 if two_by_two else 4
        kpi_w = (content_w - (cols - 1) * gap) / float(cols)
        kpi_h = 78.0
        for idx, (card, t_lbl, v_lbl, s_lbl, d_pill) in enumerate(self._kpi_cards):
            col = idx % cols
            row = idx // cols
            cx = T.PAGE_INSET + col * (kpi_w + gap)
            cy = y + row * (kpi_h + gap)
            card.setFrame_(rect(cx, cy, kpi_w, kpi_h))
            text_w = max(40.0, kpi_w - (54.0 if idx == 3 else 18.0))
            title_w = text_w
            if not d_pill.isHidden():
                pw = float(d_pill.frame().size.width)
                d_pill.setFrame_(rect(max(50.0, kpi_w - pw - 8.0), 6.0, pw, 20.0))
                title_w = max(36.0, kpi_w - pw - 22.0)
            t_lbl.setFrame_(rect(10.0, 9.0, title_w, 15.0))
            v_lbl.setFrame_(rect(10.0, 26.0, text_w, 26.0))
            s_lbl.setFrame_(rect(10.0, 54.0, max(40.0, kpi_w - 18.0), 14.0))
            if idx == 3 and self._cache_ring is not None:
                self._cache_ring.setFrame_(rect(kpi_w - 44.0, 18.0, 36.0, 36.0))
        rows = 2 if two_by_two else 1
        y += rows * kpi_h + (rows - 1) * gap + 12.0

        # Global card: 3 titled hairline-divided sections
        inner_w = max(120.0, content_w - 24.0)
        share_h = self._share_bar.preferred_height(inner_w)
        cy = 10.0
        self._share_title.setFrame_(rect(12.0, cy, inner_w, 16.0))
        cy += 20.0
        self._share_bar.setFrame_(rect(12.0, cy, inner_w, share_h))
        cy += share_h + 10.0
        self._global_sep1.setFrame_(rect(12.0, cy, inner_w, 1.0))
        cy += 9.0
        self._dim_title.setFrame_(rect(12.0, cy, inner_w, 16.0))
        cy += 20.0
        self._global_dim_bar.setFrame_(rect(12.0, cy, inner_w, 8.0))
        cy += 14.0
        lx = 12.0
        step_x = min(72.0, max(54.0, inner_w / max(1, len(self._dim_legend_items))))
        for dot, lbl in self._dim_legend_items:
            dot.setFrame_(rect(lx, cy + 3.5, 7.0, 7.0))
            lbl.setFrame_(rect(lx + 11.0, cy, max(36.0, step_x - 14.0), 15.0))
            lx += step_x
        cy += 22.0
        self._global_sep2.setFrame_(rect(12.0, cy, inner_w, 1.0))
        cy += 9.0
        self._trend_title.setFrame_(rect(12.0, cy + 2.0, 64.0, 16.0))
        self._mode_toggle.setFrame_(rect(78.0, cy - 1.0, 136.0, 22.0))
        cy += 28.0
        self._sparkline.setFrame_(rect(12.0, cy, inner_w, 84.0))
        cy += 84.0 + 12.0
        gh = cy
        self._global_card.setFrame_(rect(T.PAGE_INSET, y, content_w, gh))
        if rebuild_charts and self._last_snapshot is not None and self._last_vm is not None:
            self._share_bar.set_segments(self._last_vm.model_share_segments, on_select=self.focus_token_model)
            self._global_dim_bar.set_segments(self._last_vm.global_segments, animate=False)
            self._sparkline.set_snapshot(self._last_snapshot, mode=self._sparkline_mode, animate=False)
        y += gh + 14.0

        if ordered_keys is not None:
            keys = ordered_keys
        elif self._last_vm is not None:
            keys = [m.model_key for m in self._last_vm.models]
        else:
            keys = list(self._model_cards.keys())
        if keys:
            self._models_header.setFrame_(rect(T.PAGE_INSET, y, content_w, 18.0))
            y += 24.0
            for key in keys:
                view = self._model_cards.get(key)
                if view is None:
                    continue
                view.setFrame_(rect(T.PAGE_INSET, y, content_w, TokenStatsViewHelper.CARD_HEIGHT))
                y += TokenStatsViewHelper.CARD_HEIGHT + 10.0
        else:
            eh = 128.0
            self._empty_card.setFrame_(rect(T.PAGE_INSET, y, content_w, eh))
            self._empty_title_lbl.setFrame_(rect(16.0, 20.0, content_w - 32.0, 20.0))
            self._empty_sub_lbl.setFrame_(rect(16.0, 46.0, content_w - 32.0, 34.0))
            y += eh + 12.0

        self._doc.setFrameSize_(F.NSMakeSize(max(240.0, doc_w), y + 8.0))
