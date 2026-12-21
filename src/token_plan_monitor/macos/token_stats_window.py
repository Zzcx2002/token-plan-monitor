"""Dedicated Token Usage Statistics window controller for macOS AppKit."""
from __future__ import annotations

import time
from datetime import UTC, datetime

import AppKit as A
import Foundation as F

from ..metered.models import MeteredViewState
from ..metered.presentation import format_tokens
from ..metered.token_presentation import (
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
from .metered_views import CopyPillButton
from .token_stats_layout import (
    build_static_document_sections,
    layout_header_controls,
    relayout_document,
)
from .token_stats_views import (
    CacheHitRingView,
    TokenModelCardView,
    TokenStatsViewHelper,
)
from .widgets import (
    FlippedView,
    alert,
    button,
    rect,
    set_popup_titles,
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
        build_static_document_sections(self, doc, doc_w)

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
        layout_header_controls(self, w)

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
        def copy_provider(s=snap):
            return format_token_stats_clipboard(s)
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
        relayout_document(self, doc_w, ordered_keys=ordered_keys, rebuild_charts=rebuild_charts)
