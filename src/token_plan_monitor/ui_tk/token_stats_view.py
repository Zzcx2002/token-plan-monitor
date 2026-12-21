"""Embedded Token Usage Statistics view for the Windows Tk shell."""
from __future__ import annotations

import time
import tkinter as tk
from collections.abc import Mapping, Sequence
from contextlib import suppress
from datetime import UTC, date, datetime
from tkinter import filedialog, messagebox, ttk
from typing import Any

from PIL import ImageTk

from ..core.appearance import OUTER_PADDING, SECTION_GAP
from ..core.brand_icons import model_brand_icon, token_source_brand_icon
from ..metered.models import MeteredViewState
from ..metered.token_presentation import (
    DIMENSION_COLOR_ROLES,
    TokenDeltaTracker,
    TokenModelCardModel,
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
from .metered_views import CopyPillButton, SegmentedPill
from .tk_containers import ScrollableBody, SegmentedBar
from .tk_icons import dot_image
from .tk_select import FluentSelect
from .tk_widgets import HairlineSeam, RoundedPanel, StatusPill, VerticalSeam
from .token_stats_widgets import (
    AnimatedTokenCounter,
    CacheHitRingBadge,
    FourSegmentTokenBar,
    LiveTokenSparkline,
    ModelShareBar,
    _ModelCardRow,
)
from .typography import make_font_bundle, role_font
from .win32_display import dpi_scale

_DIM_LEGEND_ITEMS: tuple[tuple[str, str], ...] = (
    ("input", "输入"),
    ("cache_read", "缓存读"),
    ("cache_write", "缓存写"),
    ("pure_output", "输出"),
    ("reasoning", "思考"),
)


class TokenStatsView:
    """Embedded live per-model Token Usage Statistics view."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.window: tk.Toplevel | None = None
        self.container: tk.Misc | None = None
        self._embedded = False
        self.body: ScrollableBody | None = None
        self.doc: ttk.Frame | None = None
        self.metered_state: MeteredViewState = getattr(app, "_metered_state", MeteredViewState())

        self.range_key, self.source_filter, self.sort_key, self.sparkline_mode = "today", "all", "total", "dimension"
        self.model_filter: str | None = None
        rt = getattr(app, "runtime", None)
        self._session_started_at = rt.session_started_at if (rt is not None and getattr(rt, "session_started_at", None) is not None) else datetime.now(UTC)
        self._last_local_date: date | None = None
        self._delta_tracker = TokenDeltaTracker()
        self._last_snap: TokenStatsSnapshot | None = None
        self._last_vm: TokenStatsViewModel | None = None
        self._last_cols_mode = 0
        self._model_options_map: dict[str, str | None] = {"全部模型": None}
        self._model_option_keys: list[str | None] = [None]
        self._source_options_map: dict[str, str] = {"全部来源": "all"}
        self._sort_options_map: dict[str, str] = {TOKEN_SORT_LABELS[k]: k for k in TOKEN_SORT_KEYS}
        self._syncing_controls = False
        self._model_pool: dict[str, _ModelCardRow] = {}
        self._packed_order: tuple[str, ...] = ()
        self._kpi_cards: list[RoundedPanel] = []
        self._kpi_widgets: list[dict[str, Any]] = []
        self._legend_dots: list[tuple[tk.Canvas, int, str, tk.Label]] = []
        self._legend_dot_photos: list[ImageTk.PhotoImage] = []
        self._scale = 1.0
        self._scale_ready = False

    def _font_bundle(self) -> Any:
        return make_font_bundle(self.app, self.doc or self.window)

    def px(self, value: int) -> int:
        if self._scale_ready and not isinstance(getattr(self.app, "_popup_scale", None), (int, float)):
            return max(1, round(value * self._scale)) if value > 0 else round(value * self._scale)
        if hasattr(self.app, "px"):
            return int(self.app.px(value))
        win = self.window or self.container
        return max(1, round(value * dpi_scale(win))) if win is not None else value

    def winfo_exists(self) -> bool:
        try:
            return bool(self.body is not None and self.body.winfo_exists())
        except tk.TclError:
            return False

    def open(
        self,
        metered_state: MeteredViewState,
        *,
        container: tk.Misc | None = None,
        host_window: tk.Toplevel | None = None,
        defer_render: bool = False,
        model_filter: str | None = None,
    ) -> tk.Toplevel:
        self.metered_state = metered_state
        if model_filter is not None:
            self.model_filter = canonical_model_key(model_filter)
        embedded = container is not None and host_window is not None
        self._embedded = embedded
        self._reset_ui_state()
        if embedded:
            self.window, self.container = host_window, container
            for child in list(container.winfo_children()):  # type: ignore[union-attr]
                child.destroy()
            host: tk.Misc = container  # type: ignore[assignment]
        else:
            if self.window is not None:
                with suppress(tk.TclError):
                    if self.window.winfo_exists():
                        self.window.destroy()
            win = tk.Toplevel(self.app.root)
            win.title("Token 用量统计")
            win.configure(background=self.app.colors["surface"])
            win.protocol("WM_DELETE_WINDOW", self.close)
            self.window = self.container = host = win

        self.body = ScrollableBody(host, self.app.colors)
        self.body.pack(fill="both", expand=True)
        self.body.set_theme = self._on_body_theme  # type: ignore[method-assign]
        self.body.bind("<Unmap>", self._on_unmap, add=True)
        self.body.bind("<Map>", self._on_map, add=True)
        self.doc = self.body.content
        self._scale = max(0.75, dpi_scale(self.window or self.doc))
        self._scale_ready = True
        self._build_layout()
        if not defer_render:
            self.update_state(metered_state)
        return self.window  # type: ignore[return-value]

    def _reset_ui_state(self) -> None:
        if hasattr(self, "_live_pill"):
            self._live_pill.set_pulsing(False)
        for card in self._model_pool.values():
            card._pulse.set_active(False)
        self._hide_tooltips()
        self._model_pool.clear()
        self._packed_order = ()
        self._kpi_cards.clear()
        self._kpi_widgets.clear()
        self._legend_dots.clear()
        self._legend_dot_photos.clear()
        self._last_cols_mode = 0
        self._last_snap = None
        self._last_vm = None

    def pause_pulses(self) -> None:
        self._on_unmap(None)

    def resume_pulses(self) -> None:
        self._on_map(None)

    def _sync_legend_dots(self, colors: Mapping[str, str], *, font: Any = None) -> None:
        dot_sz, card_bg = max(7, self.px(8)), colors["card"]
        self._legend_dot_photos.clear()
        for dot, did, wkey, lbl in self._legend_dots:
            dot.configure(bg=card_bg, width=dot_sz, height=dot_sz)
            photo = ImageTk.PhotoImage(dot_image(dot_sz, colors.get(wkey, colors["accent"]), background=card_bg), master=dot)
            self._legend_dot_photos.append(photo)
            dot.itemconfigure(did, image=photo)
            lbl.configure(bg=card_bg, fg=colors["muted"], **({"font": font} if font is not None else {}))

    def rescale(self, scale: float) -> None:
        if not self.winfo_exists():
            return
        s = max(0.75, float(scale))
        self._scale = s
        self._scale_ready = True
        bundle = self._font_bundle()
        master = self.doc or self.window
        micro_f = role_font(master, bundle, "micro", s)
        kpi_f = role_font(master, bundle, "kpi_card", s)
        for chart in (self._sparkline, self._global_seg_bar, self._share_bar):
            chart.scale = s
        self._sparkline.configure(height=max(72, round(104 * s)))
        self._global_seg_bar.configure(height=max(4, round(8 * s)))
        self._share_bar.bar.configure(height=max(8, round(10 * s)))
        self._share_bar.legend.pack_configure(pady=(max(4, round(5 * s)), 0))
        self._sparkline._rebuild_and_draw(animate=False)
        self._global_seg_bar._redraw()
        self._share_bar._redraw_bar()
        self._share_bar._rebuild_legend()
        self._sync_legend_dots(self.app.colors, font=micro_f)
        self._empty_title_lbl.configure(font=role_font(master, bundle, "section", s))
        self._empty_sub_lbl.configure(font=role_font(master, bundle, "caption", s), wraplength=self.px(440))
        for w_map in self._kpi_widgets:
            w_map["title"].configure(font=micro_f)
            w_map["sub"].configure(font=micro_f)
            if w_map["counter"] is not None:
                w_map["counter"].rescale(s)
            if w_map["val"] is not None:
                w_map["val"].configure(font=kpi_f)
            ring = w_map["ring"]
            if ring is not None:
                ring.scale = s
                ring._px_size = max(28, round(36 * s))
                ring._stroke = max(2, round(4 * s))
                ring._last_key = None
                ring.configure(width=ring._px_size, height=ring._px_size)
                ring._draw(ring._ratio)
        for card in self._model_pool.values():
            card.rescale(self.px, s)

    def _on_body_theme(self, colors: Mapping[str, str]) -> None:
        ScrollableBody.set_theme(self.body, colors)  # type: ignore[arg-type]
        self.set_theme(colors, recursive=False)

    def _hide_tooltips(self) -> None:
        for attr in ("_share_bar", "_global_seg_bar", "_sparkline"):
            tip = getattr(getattr(self, attr, None), "_tip", None)
            if tip is not None:
                tip.hide()
        for card in self._model_pool.values():
            card.seg_bar._tip.hide()

    def _on_unmap(self, event: tk.Event | None = None) -> None:
        if event is not None and event.widget is not self.body:
            return
        if hasattr(self, "_live_pill"):
            self._live_pill.set_pulsing(False)
        for card in self._model_pool.values():
            card._pulse.set_active(False)
        self._hide_tooltips()

    def _on_map(self, event: tk.Event | None = None) -> None:
        if event is not None and event.widget is not self.body:
            return
        if hasattr(self, "_live_pill"):
            self._live_pill.set_pulsing(bool(self._last_vm and self._last_vm.live_active))
        for mk in self._packed_order:
            card = self._model_pool.get(mk)
            if card is not None:
                card._pulse.set_active(card._is_active)

    def _build_layout(self) -> None:
        assert self.doc is not None
        c, ff, px = self.app.colors, self.app.font_family, self.px

        self._top_row = tk.Frame(self.doc, bg=c["surface"])
        self._top_row.pack(fill="x", pady=(0, px(SECTION_GAP)))
        range_items = [(k, TOKEN_RANGE_LABELS[k]) for k in TOKEN_RANGE_KEYS]
        self._range_bar = SegmentedBar(
            self._top_row, c, ff, range_items, selected_key=self.range_key,
            on_select=self._on_range_change, variant="compact", bg_key="surface", proportional=True,
        )
        self._range_bar.pack(side="left")
        self._live_pill = StatusPill(self._top_row, c, ff, bg_key="surface", height=24)
        self._live_pill.pack(side="right")

        self._ctrl_row = tk.Frame(self.doc, bg=c["surface"])
        self._ctrl_row.pack(fill="x", pady=(0, px(6)))
        sort_vals = tuple(TOKEN_SORT_LABELS[k] for k in TOKEN_SORT_KEYS)
        self._model_select = FluentSelect(self._ctrl_row, c, ff, values=("全部模型",), width=15, bg_key="surface", compact=True)
        self._source_select = FluentSelect(self._ctrl_row, c, ff, values=("全部来源",), width=11, bg_key="surface", compact=True)
        self._sort_select = FluentSelect(self._ctrl_row, c, ff, values=sort_vals, width=9, bg_key="surface", compact=True)
        self._model_select.set("全部模型")
        self._model_select.pack(side="left", padx=(0, px(6)))
        self._model_select.bind("<<ComboboxSelected>>", self._on_model_select)
        self._source_select.set("全部来源")
        self._source_select.pack(side="left", padx=(0, px(8)))
        self._source_select.bind("<<ComboboxSelected>>", self._on_source_select)
        self._ctrl_seam = VerticalSeam(self._ctrl_row, c, height=16)
        self._ctrl_seam.pack(side="left", padx=(0, px(8)))
        self._sort_select.set(TOKEN_SORT_LABELS[self.sort_key])
        self._sort_select.pack(side="left")
        self._sort_select.bind("<<ComboboxSelected>>", self._on_sort_select)

        self._action_row = tk.Frame(self.doc, bg=c["surface"])
        self._action_row.pack(fill="x", pady=(0, px(8)))
        self._reset_btn = ttk.Button(self._action_row, text="重置会话", style="CompactDanger.TButton", command=self._reset_session)
        self._back_all_btn = ttk.Button(self._action_row, text="返回全部", style="CompactGhost.TButton", command=lambda: self.focus_model(None, toggle=False))
        self._export_btn = ttk.Button(self._action_row, text="导出 CSV", style="CompactSecondary.TButton", command=self._export_csv)
        self._export_btn.pack(side="right")
        self._copy_btn = CopyPillButton(
            self._action_row, "复制摘要", "", style="CompactSecondary.TButton",
        )
        self._copy_btn.pack(side="right", padx=(0, px(8)))
        self._toolbar_seam = HairlineSeam(self.doc, c)
        self._toolbar_seam.pack(fill="x", pady=(0, px(SECTION_GAP)))

        self._kpi_grid = tk.Frame(self.doc, bg=c["surface"])
        self._kpi_grid.pack(fill="x", pady=(0, px(SECTION_GAP)))
        self._kpi_grid.bind("<Configure>", lambda e: self._relayout_kpis(e.width))
        self._build_kpi_cards()

        self._global_card = RoundedPanel(
            self.doc, radius=12, fill=c["card"], background=c["surface"], outline=c["border_subtle"],
            padding=(12, 10), fill_key="card", bg_key="surface", shadow=False,
        )
        self._global_card.pack(fill="x", pady=(0, px(SECTION_GAP)))
        g_in = self._global_card.content
        ttk.Label(g_in, text="模型占比", style="CardSubhead.TLabel").pack(anchor="w", pady=(0, px(4)))
        self._share_bar = ModelShareBar(g_in, c, ff, on_select_model=lambda mk: self.focus_model(mk, toggle=True), bg_key="card")
        self._share_bar.pack(fill="x", pady=(0, px(8)))
        self._global_seam_1 = HairlineSeam(g_in, c)
        self._global_seam_1.pack(fill="x", pady=(0, px(8)))

        ttk.Label(g_in, text="Token 构成", style="CardSubhead.TLabel").pack(anchor="w", pady=(0, px(4)))
        self._dim_row = tk.Frame(g_in, bg=c["card"])
        self._dim_row.pack(fill="x", pady=(0, px(4)))
        bundle = self._font_bundle()
        micro_f = role_font(g_in, bundle, "micro", self._scale)
        self._legend_dot_photos.clear()
        for key, label in _DIM_LEGEND_ITEMS:
            wkey = DIMENSION_COLOR_ROLES[key][0]
            dot_sz = max(7, px(8))
            dot = tk.Canvas(self._dim_row, width=dot_sz, height=dot_sz, bg=c["card"], highlightthickness=0)
            dot.pack(side="left", padx=(0, 3))
            dot_photo = ImageTk.PhotoImage(
                dot_image(dot_sz, c.get(wkey, c["accent"]), background=c["card"]),
                master=dot,
            )
            self._legend_dot_photos.append(dot_photo)
            did = dot.create_image(0, 0, image=dot_photo, anchor="nw")
            lbl = tk.Label(self._dim_row, text=label, font=micro_f, bg=c["card"], fg=c["muted"])
            lbl.pack(side="left", padx=(0, px(10)))
            self._legend_dots.append((dot, did, wkey, lbl))

        self._global_seg_bar = FourSegmentTokenBar(g_in, c, height=8, bg_key="card", font_family=ff)
        self._global_seg_bar.pack(fill="x", pady=(0, px(8)))
        self._global_seam_2 = HairlineSeam(g_in, c)
        self._global_seam_2.pack(fill="x", pady=(0, px(8)))
        self._sp_hdr = tk.Frame(g_in, bg=c["card"])
        self._sp_hdr.pack(fill="x", pady=(0, px(4)))
        self._sp_title = ttk.Label(self._sp_hdr, text="活跃趋势", style="CardSubhead.TLabel")
        self._sp_title.pack(side="left")
        self._spark_toggle = SegmentedPill(
            self._sp_hdr, c, ff, labels=("按维度", "按模型"), selected=0,
            on_select=self._on_spark_mode, bg_key="card", width=116, height=22,
        )
        self._spark_toggle.pack(side="right")
        self._sparkline = LiveTokenSparkline(g_in, c, ff, height=104, bg_key="card")
        self._sparkline.pack(fill="x")

        self._models_container = tk.Frame(self.doc, bg=c["surface"])
        self._models_container.pack(fill="x", pady=(0, px(OUTER_PADDING)))
        self._empty_card = RoundedPanel(
            self.doc, radius=12, fill=c["card"], background=c["surface"], outline=c["border_subtle"],
            padding=(16, 14), fill_key="card", bg_key="surface", shadow=False,
        )
        e_in = self._empty_card.content
        self._empty_title_lbl = tk.Label(e_in, text="", font=role_font(e_in, bundle, "section", self._scale), bg=c["card"], fg=c["text"], anchor="w")
        self._empty_title_lbl.pack(anchor="w")
        self._empty_sub_lbl = tk.Label(e_in, text="", font=role_font(e_in, bundle, "caption", self._scale), bg=c["card"], fg=c["muted"], anchor="w", justify="left", wraplength=px(440))
        self._empty_sub_lbl.pack(anchor="w", pady=(px(4), px(8)))
        self._empty_cta_btn = ttk.Button(e_in, text="前往设置 → 按量", style="CardPrimary.TButton", command=lambda: self.app.open_settings("metered"))
        self._relayout_kpis(px(560))

    def _build_kpi_cards(self) -> None:
        c, ff, px = self.app.colors, self.app.font_family, self.px
        bundle = self._font_bundle()
        s = self._scale
        micro_f = role_font(self.doc, bundle, "micro", s)
        kpi_f = role_font(self.doc, bundle, "kpi_card", s)
        for idx in range(4):
            card = RoundedPanel(self._kpi_grid, radius=12, fill=c["card"], background=c["surface"], outline=c["border_subtle"], padding=(10, 8), fill_key="card", bg_key="surface", shadow=False)
            cin = card.content
            title_lbl = tk.Label(cin, text="", font=micro_f, bg=c["card"], fg=c["muted"], anchor="w")
            title_lbl.pack(anchor="w")
            mid = tk.Frame(cin, bg=c["card"])
            mid.pack(fill="x", pady=(px(2), px(2)))
            counter = ring = val_lbl = None
            if idx == 0:
                counter = AnimatedTokenCounter(mid, c, bundle.ui, numeric_font=bundle.numeric, size=22, scale=s, bg_key="card")
                counter.pack(side="left")
            else:
                if idx == 3:
                    ring = CacheHitRingBadge(mid, c, ff, size=36, stroke=4, bg_key="card")
                    ring.pack(side="right")
                val_lbl = tk.Label(mid, text="0%" if idx == 3 else "0", font=kpi_f, bg=c["card"], fg=c["text"], anchor="w")
                val_lbl.pack(side="left")
            sub_lbl = tk.Label(cin, text="", font=micro_f, bg=c["card"], fg=c["muted"], anchor="w")
            sub_lbl.pack(anchor="w")
            self._kpi_cards.append(card)
            self._kpi_widgets.append({"card": card, "mid": mid, "title": title_lbl, "counter": counter, "ring": ring, "val": val_lbl, "sub": sub_lbl})

    def _relayout_kpis(self, width: int) -> None:
        if not self._kpi_cards or width <= 1:
            return
        cols = 4 if width >= self.px(640) else 2
        if cols == self._last_cols_mode:
            return
        self._last_cols_mode = cols
        px = self.px
        for col in range(4):
            self._kpi_grid.columnconfigure(col, weight=1 if col < cols else 0, uniform="kpi" if col < cols else "")
        for idx, card in enumerate(self._kpi_cards):
            r, c_idx = (0, idx) if cols == 4 else (idx // 2, idx % 2)
            card.grid(
                row=r, column=c_idx, sticky="nsew",
                padx=(0, 0 if c_idx == cols - 1 else px(8)),
                pady=(0, 0 if (cols == 4 or r == 1) else px(8)),
            )

    def _on_range_change(self, key: str) -> None:
        if key != self.range_key:
            self.range_key = key
            self._delta_tracker.reset()
            self.update_state(self.metered_state)

    def _on_model_select(self, _event: Any = None) -> None:
        if not self._syncing_controls:
            cur_fn = getattr(self._model_select, "current", None)
            idx = cur_fn() if callable(cur_fn) else -1
            key = self._model_option_keys[idx] if 0 <= idx < len(self._model_option_keys) else self._model_options_map.get(self._model_select.get())
            self.focus_model(key, toggle=False)

    def _on_source_select(self, _event: Any = None) -> None:
        if not self._syncing_controls:
            chosen = self._source_options_map.get(self._source_select.get(), "all")
            if chosen != self.source_filter:
                self.source_filter = chosen
                self._delta_tracker.reset()
                self.update_state(self.metered_state)

    def _on_sort_select(self, _event: Any = None) -> None:
        if not self._syncing_controls:
            chosen = self._sort_options_map.get(self._sort_select.get(), "total")
            if chosen != self.sort_key:
                self.sort_key = chosen
                self.update_state(self.metered_state)

    def _on_spark_mode(self, idx: int) -> None:
        self.sparkline_mode = "model" if idx == 1 else "dimension"
        self._sparkline.set_mode(self.sparkline_mode)

    def _current_session_started_at(self) -> datetime:
        rt = getattr(self.app, "runtime", None)
        if rt is not None and getattr(rt, "session_started_at", None) is not None:
            return rt.session_started_at
        return self._session_started_at

    def _reset_session(self) -> None:
        rt = getattr(self.app, "runtime", None)
        if rt is not None and callable(getattr(rt, "reset_token_session", None)):
            self._session_started_at = rt.reset_token_session()
        else:
            self._session_started_at = datetime.now(UTC)
        self._delta_tracker.reset()
        self.update_state(self.metered_state)

    def _export_csv(self) -> None:
        if self._last_snap is None or not self._last_snap.models:
            return
        path = filedialog.asksaveasfilename(
            parent=self.window, title="导出 Token 用量统计", defaultextension=".csv",
            filetypes=[("CSV 文件", "*.csv")], initialfile=f"token_stats_{self.range_key}.csv",
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                fh.write(format_token_stats_csv(self._last_snap))
        except OSError as exc:
            messagebox.showerror("导出失败", f"无法写入 CSV 文件：\n{exc}", parent=self.window)

    def focus_model(self, model_key: str | None, *, toggle: bool = False) -> None:
        target = canonical_model_key(model_key) if model_key else None
        if toggle and target is not None and target == self.model_filter:
            self.model_filter = None
        else:
            self.model_filter = target
        self._delta_tracker.reset()
        self.update_state(self.metered_state)

    def needs_clock_tick(self, now: datetime | None = None) -> bool:
        if self._last_snap is None:
            return True
        if (now or datetime.now(UTC)).astimezone().date() != self._last_local_date:
            return True
        return bool(
            self._last_snap.live_active
            or self._last_snap.recent_delta_tokens > 0
            or self._delta_tracker.has_active_bursts(time.monotonic())
        )

    def tick_clock(self, now: datetime | None = None) -> None:
        self.update_state(self.metered_state, now=now)

    def update_state(self, metered_state: MeteredViewState, *, now: datetime | None = None) -> None:
        self.metered_state = metered_state
        if not self.winfo_exists():
            return
        cur_now = now or datetime.now(UTC)
        self._last_local_date = cur_now.astimezone().date()
        snap = build_token_stats(
            metered_state, range_key=self.range_key, source_filter=self.source_filter,
            model_filter=self.model_filter, sort_key=self.sort_key, now=cur_now,
            session_started_at=self._current_session_started_at(),
        )
        self.model_filter = snap.model_filter
        self.source_filter = snap.source_filter
        vm = build_token_stats_view_model(snap, delta_tracker=self._delta_tracker, now_mono=time.monotonic())
        self._last_snap, self._last_vm = snap, vm
        self._render_view_model(snap, vm)

    @staticmethod
    def _sync_select(
        sel: FluentSelect, opts: Sequence[tuple[str, str]], cur_key: str | None,
        fallback: str, icons: Sequence[str | None] | None = None,
    ) -> None:
        vals = tuple(lbl for _k, lbl in opts)
        icon_tuple = tuple(icons) if icons is not None else ()
        if vals != tuple(sel.cget("values")) or icon_tuple != tuple(sel.cget("icons")):
            sel.configure(values=vals, icons=icon_tuple)
        idx = next((i for i, (k, _lbl) in enumerate(opts) if k == cur_key), None)
        cur_fn = getattr(sel, "current", None)
        if idx is not None and callable(cur_fn):
            if cur_fn() != idx:
                cur_fn(idx)
            return
        target = opts[idx][1] if idx is not None else fallback
        if sel.get() != target:
            sel.set(target)

    def _render_view_model(self, snap: TokenStatsSnapshot, vm: TokenStatsViewModel) -> None:
        c, px = self.app.colors, self.px
        self._live_pill.set_status(vm.live_badge_text, "ok" if vm.live_active else "muted")
        self._live_pill.set_pulsing(vm.live_active)

        self._syncing_controls = True
        try:
            self._model_option_keys = [None if k == "__all__" else k for k, _lbl in vm.available_model_options]
            self._model_options_map = {lbl: (None if k == "__all__" else k) for k, lbl in vm.available_model_options}
            self._sync_select(
                self._model_select, vm.available_model_options, snap.model_filter or "__all__", "全部模型",
                icons=[None if k == "__all__" else (model_brand_icon(k) or model_brand_icon(lbl)) for k, lbl in vm.available_model_options],
            )
            self._source_options_map = {lbl: k for k, lbl in vm.available_source_options}
            self._sync_select(
                self._source_select, vm.available_source_options, snap.source_filter, "全部来源",
                icons=[token_source_brand_icon(k) for k, _lbl in vm.available_source_options],
            )
        finally:
            self._syncing_controls = False

        for btn, show, pad_r in (
            (self._reset_btn, snap.range_key == "session", px(8)),
            (self._back_all_btn, snap.model_filter is not None, 0),
        ):
            if show and not btn.winfo_manager():
                btn.pack(side="left", padx=(0, pad_r))
            elif not show and btn.winfo_manager():
                btn.pack_forget()

        has_models = bool(snap.models)
        self._export_btn.configure(state="normal" if has_models else "disabled")
        self._copy_btn.configure(state="normal" if has_models else "disabled")
        self._copy_btn.configure_copy("复制摘要", (lambda s=snap: format_token_stats_clipboard(s)) if has_models else "")

        for kpi, w_map in zip(vm.kpis, self._kpi_widgets):
            w_map["title"].configure(text=kpi.title)
            w_map["sub"].configure(text=kpi.subtitle)
            if w_map["counter"] is not None:
                w_map["counter"].set_value(kpi.raw_value, display_text=kpi.value_text, delta_text=kpi.delta_text)
            elif w_map["val"] is not None:
                w_map["val"].configure(text=kpi.value_text)
            if w_map["ring"] is not None and kpi.hit_ratio is not None:
                w_map["ring"].set_ratio(kpi.hit_ratio)

        legend_rebuilt = bool(self._share_bar.set_segments(vm.model_share_segments))
        self._global_seg_bar.set_segments(vm.global_segments)
        self._sparkline.set_snapshot(snap, mode=self.sparkline_mode)
        prev_order = self._packed_order
        self._sync_model_pool(vm.models, c)

        empty_toggled = False
        if not vm.models:
            if self._models_container.winfo_manager():
                self._models_container.pack_forget()
                empty_toggled = True
            self._empty_title_lbl.configure(text=vm.empty_title)
            self._empty_sub_lbl.configure(text=vm.empty_subtitle)
            if vm.show_enable_logs_cta:
                if not self._empty_cta_btn.winfo_manager():
                    self._empty_cta_btn.pack(anchor="w")
            elif self._empty_cta_btn.winfo_manager():
                self._empty_cta_btn.pack_forget()
            if not self._empty_card.winfo_manager():
                self._empty_card.pack(fill="x", pady=(0, px(OUTER_PADDING)))
                empty_toggled = True
        else:
            if self._empty_card.winfo_manager():
                self._empty_card.pack_forget()
                empty_toggled = True
            if not self._models_container.winfo_manager():
                self._models_container.pack(fill="x", pady=(0, px(OUTER_PADDING)))
                empty_toggled = True
        if self.body is not None and (legend_rebuilt or empty_toggled or self._packed_order != prev_order):
            self.body._bind_children()

    def _sync_model_pool(self, models: tuple[TokenModelCardModel, ...], colors: Mapping[str, str]) -> None:
        px = self.px
        want_keys = tuple(m.model_key for m in models)
        want_set = set(want_keys)
        for mk, card in self._model_pool.items():
            if mk not in want_set and card.panel.winfo_manager():
                card._pulse.set_active(False)
                card.panel.pack_forget()
        for m in models:
            if m.model_key not in self._model_pool:
                self._model_pool[m.model_key] = _ModelCardRow(
                    self._models_container, colors, self.app.font_family, m.model_key,
                    lambda mk: self.focus_model(mk, toggle=True), self.px,
                    scale=self._scale, font_bundle=self._font_bundle(),
                )
        if want_keys != self._packed_order:
            for card in self._model_pool.values():
                if card.panel.winfo_manager():
                    card._pulse.set_active(False)
                    card.panel.pack_forget()
            for idx, mk in enumerate(want_keys):
                self._model_pool[mk].panel.pack(fill="x", pady=(0 if idx == 0 else px(8), 0))
            self._packed_order = want_keys
        for m in models:
            self._model_pool[m.model_key].update(m, colors)

    def set_theme(self, colors: Mapping[str, str], *, recursive: bool = True) -> None:
        if not self.winfo_exists():
            return
        surf, card_bg = colors["surface"], colors["card"]
        for frame in (self._top_row, self._ctrl_row, self._action_row, self._kpi_grid, self._models_container):
            frame.configure(bg=surf)
        if recursive:
            if self.body is not None:
                ScrollableBody.set_theme(self.body, colors)
            for w in (
                self._range_bar, self._live_pill, self._model_select, self._source_select,
                self._ctrl_seam, self._sort_select, self._toolbar_seam, self._global_card,
                self._share_bar, self._global_seam_1, self._global_seg_bar, self._global_seam_2,
                self._spark_toggle, self._sparkline, self._empty_card,
            ):
                w.set_theme(colors)
        for w_map in self._kpi_widgets:
            if recursive:
                w_map["card"].set_theme(colors)
                if w_map["counter"] is not None:
                    w_map["counter"].set_theme(colors)
                if w_map["ring"] is not None:
                    w_map["ring"].set_theme(colors)
            w_map["mid"].configure(bg=card_bg)
            w_map["title"].configure(bg=card_bg, fg=colors["muted"])
            w_map["sub"].configure(bg=card_bg, fg=colors["muted"])
            if w_map["val"] is not None:
                w_map["val"].configure(bg=card_bg, fg=colors["text"])
        self._dim_row.configure(bg=card_bg)
        self._sp_hdr.configure(bg=card_bg)
        self._sync_legend_dots(colors)
        for card in self._model_pool.values():
            card.set_theme(colors, recursive=recursive)
        self._empty_title_lbl.configure(bg=card_bg, fg=colors["text"])
        self._empty_sub_lbl.configure(bg=card_bg, fg=colors["muted"])

    def close(self, *, return_to_overview: bool = False) -> None:
        if hasattr(self, "_live_pill"):
            self._live_pill.set_pulsing(False)
        for card in self._model_pool.values():
            card._pulse.set_active(False)
        self._hide_tooltips()
        self._model_pool.clear()
        self._legend_dots.clear()
        self._legend_dot_photos.clear()
        self._packed_order = ()
        target = self.window if not self._embedded else self.body
        if target is not None:
            with suppress(tk.TclError):
                if target.winfo_exists():
                    target.destroy()
        self.body = self.doc = None
        if getattr(self.app, "token_stats_view", None) is self:
            self.app.token_stats_view = None
        if return_to_overview and hasattr(self.app, "popup_ctrl"):
            self.app.popup_ctrl._show_main_view("overview", show_window=False, activate=False)
