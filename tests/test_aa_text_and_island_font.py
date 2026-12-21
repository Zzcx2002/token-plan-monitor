"""Tests for segmented Latin/CJK FreeType AA text rendering and AgentIslandWindow font metrics."""
from __future__ import annotations

import sys
import tkinter as tk
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageFont
from tests.tk_test_helpers import canvas_text_items

from token_plan_monitor.agent.models import AgentActivitySnapshot, AgentSession
from token_plan_monitor.core.appearance import LIGHT
from token_plan_monitor.metered.token_stats import TokenIslandModelRow, TokenIslandSummary
from token_plan_monitor.ui_tk import aa_text
from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow
from token_plan_monitor.ui_tk.agent_island_renderer import (
    ISLAND_COMPACT_MAX_W,
    ISLAND_COMPACT_TOKEN_MAX_W,
)

_TEST_SIZES = (11, 12, 14, 15, 16, 18, 21, 24)
_TEST_STRINGS = (
    "Antigravity",
    "Antigravity · 执行中",
    "Antigravity ↳ 子代理",
    "gyqjp",
)


def _alpha_nonzero_bbox(img: Image.Image) -> tuple[int, int, int, int] | None:
    return img.getchannel("A").getbbox()


def _render_oversized_runs_alpha(runs: list[tuple[str, ImageFont.FreeTypeFont]], pad: int = 32) -> Image.Image:
    w, h, x_off, baseline_y, positions = aa_text._measure_runs_layout(runs)
    big = Image.new("L", (w + 2 * pad, h + 2 * pad), 0)
    draw = ImageDraw.Draw(big)
    for pen_x, run_text, pil_font in positions:
        draw.text((pad + round(pen_x + x_off), pad + baseline_y), run_text, fill=255, font=pil_font, anchor="ls")
    return big


def test_split_script_runs_groups_latin_and_cjk_cleanly() -> None:
    assert aa_text._split_script_runs("") == []
    assert aa_text._split_script_runs("Antigravity · Writer-Fudan") == [
        ("Antigravity · Writer-Fudan", False),
    ]
    assert aa_text._split_script_runs("Antigravity · 执行中") == [
        ("Antigravity · ", False),
        ("执行中", True),
    ]
    assert aa_text._split_script_runs("Antigravity ↳ 子代理") == [
        ("Antigravity ", False),
        ("↳", True),
        (" ", False),
        ("子代理", True),
    ]
    assert aa_text._split_script_runs("Antigravity · hermes-同步 · 执行中") == [
        ("Antigravity · hermes-", False),
        ("同步", True),
        (" · ", False),
        ("执行中", True),
    ]
    assert aa_text._split_script_runs("  Antigravity  ") == [("  Antigravity  ", False)]
    assert aa_text._split_script_runs("配置…") == [("配置", True), ("…", False)]


def test_apply_variation_axes_handles_multi_axis_clamping_and_defaults() -> None:
    recorded: list[list[float]] = []

    class _FakeVarFont:
        def get_variation_axes(self) -> list[dict[str, object]]:
            return [
                {"name": b"Weight", "minimum": 300, "default": 400, "maximum": 700},
                {"name": b"Optical size", "minimum": 8, "default": 12, "maximum": 36},
                {"name": "Slant", "minimum": -10, "default": 0, "maximum": 10},
            ]

        def set_variation_by_axes(self, vals: list[float]) -> None:
            recorded.append(list(vals))

    fake = _FakeVarFont()
    assert aa_text._apply_variation_axes(fake, 15, "segoe ui variable text", "semibold") is True  # type: ignore[arg-type]
    assert recorded[-1] == [600.0, 15.0, 0.0]

    assert aa_text._apply_variation_axes(fake, 4, "segoe ui variable text", "bold") is True  # type: ignore[arg-type]
    assert recorded[-1] == [700.0, 8.0, 0.0]

    assert aa_text._apply_variation_axes(fake, 48, "segoe ui variable text", "normal") is True  # type: ignore[arg-type]
    assert recorded[-1] == [400.0, 36.0, 0.0]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows FreeType fonts required")
def test_seguivar_variation_axes_succeed_without_exception() -> None:
    seg_var = aa_text._FONTS_DIR / "SegUIVar.ttf"
    if not seg_var.is_file():
        pytest.skip("SegUIVar.ttf not installed")

    for px in (11, 15, 24):
        for weight in ("normal", "semibold", "bold"):
            font = ImageFont.truetype(str(seg_var), px)
            assert aa_text._apply_variation_axes(font, px, "segoe ui variable text", weight) is True

    normal_font = aa_text._load_freetype_font(str(seg_var), 0, 15, "segoe ui variable text", "normal")
    bold_font = aa_text._load_freetype_font(str(seg_var), 0, 15, "segoe ui variable text", "bold")
    assert normal_font is not None and bold_font is not None
    # Bold variation must render noticeably more ink than normal variation.
    img_n = aa_text._render_aa_text_runs([("Antigravity", normal_font)], (255, 255, 255))
    img_b = aa_text._render_aa_text_runs([("Antigravity", bold_font)], (255, 255, 255))
    sum_n = sum(img_n.getchannel("A").tobytes())
    sum_b = sum(img_b.getchannel("A").tobytes())
    assert sum_b > sum_n


@pytest.mark.skipif(sys.platform != "win32", reason="Windows FreeType fonts required")
@pytest.mark.parametrize("px", _TEST_SIZES)
def test_zero_pixel_clipping_single_and_segmented(px: int) -> None:
    # 1. Single-font _render_aa_text_runs across YaHei and Segoe faces
    for family_cf, weight in (
        ("microsoft yahei ui", "normal"),
        ("microsoft yahei ui", "bold"),
        ("segoe ui", "normal"),
        ("segoe ui", "semibold"),
    ):
        f_spec = aa_text._resolve_font_file(family_cf, weight)
        assert f_spec is not None
        pil_f = aa_text._load_freetype_font(f_spec[0], f_spec[1], px, family_cf, weight)
        assert pil_f is not None
        for text in _TEST_STRINGS:
            runs = [(text, pil_f)]
            img = aa_text._render_aa_text_runs(runs, (240, 242, 245))
            w, h, x_off, baseline_y, _pos = aa_text._measure_runs_layout(runs)
            assert img.size == (w, h)
            bb = pil_f.getbbox(text, anchor="ls")
            assert bb is not None
            assert 0 <= x_off + bb[0] and x_off + bb[2] <= w
            assert 0 <= baseline_y + bb[1] and baseline_y + bb[3] <= h
            # Verify against an oversized reference canvas: zero ink pixels clipped on any edge
            pad = 24
            big = _render_oversized_runs_alpha(runs, pad=pad)
            actual = big.getbbox()
            assert actual is not None
            assert actual[0] >= pad
            assert actual[1] >= pad
            assert actual[2] <= pad + w
            assert actual[3] <= pad + h
            assert sum(img.getchannel("A").tobytes()) == sum(big.tobytes())

    # 2. Segmented Latin + CJK rendering
    for family_cf, weight in (
        ("microsoft yahei ui", "normal"),
        ("microsoft yahei ui", "bold"),
        ("segoe ui", "normal"),
        ("segoe ui", "bold"),
    ):
        for text in _TEST_STRINGS:
            run_specs = aa_text._resolve_segmented_run_specs(text, family_cf, weight)
            assert run_specs is not None
            loaded = aa_text._load_segmented_runs(run_specs, px)
            assert loaded is not None
            img = aa_text._render_aa_text_runs(loaded, (240, 242, 245))
            w, h, x_off, baseline_y, positions = aa_text._measure_runs_layout(loaded)
            assert img.size == (w, h)
            # Symmetric vertical padding keeps baseline centered relative to font metrics box
            base_asc = max(f.getmetrics()[0] for _rt, f in loaded)
            base_desc = max(f.getmetrics()[1] for _rt, f in loaded)
            pad_v = baseline_y - base_asc
            assert pad_v >= 0
            assert h == base_asc + base_desc + 2 * pad_v
            for pen_x, run_text, pil_f in positions:
                bb = pil_f.getbbox(run_text, anchor="ls")
                if bb is not None:
                    draw_x = round(pen_x + x_off)
                    assert 0 <= draw_x + bb[0] and draw_x + bb[2] <= w
                    assert 0 <= baseline_y + bb[1] and baseline_y + bb[3] <= h
            pad = 24
            big = _render_oversized_runs_alpha(loaded, pad=pad)
            actual = big.getbbox()
            assert actual is not None
            assert actual[0] >= pad
            assert actual[1] >= pad
            assert actual[2] <= pad + w
            assert actual[3] <= pad + h
            assert sum(img.getchannel("A").tobytes()) == sum(big.tobytes())
            assert _alpha_nonzero_bbox(img) is not None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows FreeType fonts required")
def test_mixed_latin_cjk_selects_segoe_and_yahei_and_preserves_mono() -> None:
    latin_ui_names = {"segoeui.ttf", "seguisb.ttf", "seguivar.ttf", "segoeuib.ttf"}
    cjk_ui_names = {"msyh.ttc", "msyhbd.ttc"}

    specs_bold = aa_text._resolve_segmented_run_specs("Antigravity ↳ 子代理", "microsoft yahei ui", "bold")
    assert specs_bold is not None
    by_text = {rt: (Path(path).name.casefold(), idx, rw) for rt, (path, idx, _rf, rw) in specs_bold}
    assert by_text["Antigravity "][0] in latin_ui_names
    assert by_text["Antigravity "][0] in {"seguisb.ttf", "seguivar.ttf"}
    assert by_text["↳"][0] in cjk_ui_names
    assert by_text["↳"][0] == "msyhbd.ttc"
    assert by_text["子代理"][0] == "msyhbd.ttc"

    specs_norm = aa_text._resolve_segmented_run_specs("Antigravity · 执行中", "microsoft yahei ui", "normal")
    assert specs_norm is not None
    by_norm = {rt: Path(path).name.casefold() for rt, (path, _idx, _rf, _rw) in specs_norm}
    assert by_norm["Antigravity · "] in {"segoeui.ttf", "seguivar.ttf"}
    assert by_norm["执行中"] == "msyh.ttc"

    # Mono keeps mono for Latin and YaHei for CJK
    specs_mono = aa_text._resolve_segmented_run_specs("gpt-5 · 执行中", "consolas", "normal")
    assert specs_mono is not None
    by_mono = {rt: Path(path).name.casefold() for rt, (path, _idx, _rf, _rw) in specs_mono}
    assert by_mono["gpt-5 · "] in {"consola.ttf", "consolab.ttf", "cascadiamono.ttf"}
    assert by_mono["执行中"] == "msyh.ttc"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows FreeType fonts required")
def test_resolve_run_font_spec_preserves_explicit_segoe_ui_bold() -> None:
    segoe_bold = aa_text._resolve_run_font_spec("segoe ui", "bold", False)
    assert segoe_bold is not None
    assert segoe_bold[3] == "bold"
    if (aa_text._FONTS_DIR / "segoeuib.ttf").is_file():
        assert Path(segoe_bold[0]).name.casefold() == "segoeuib.ttf"

    yahei_bold_latin = aa_text._resolve_run_font_spec("microsoft yahei ui", "bold", False)
    assert yahei_bold_latin is not None
    assert yahei_bold_latin[3] == "semibold"
    if (aa_text._FONTS_DIR / "seguisb.ttf").is_file():
        assert Path(yahei_bold_latin[0]).name.casefold() == "seguisb.ttf"

    segoe_semi = aa_text._resolve_run_font_spec("segoe ui", "semibold", False)
    assert segoe_semi is not None
    assert segoe_semi[3] == "semibold"
    segoe_norm = aa_text._resolve_run_font_spec("segoe ui", "normal", False)
    assert segoe_norm is not None
    assert segoe_norm[3] == "normal"


def test_measure_and_fit_canvas_text_matches_rendered_photo_and_falls_back(tk_root: tk.Tk) -> None:
    host = tk.Toplevel(tk_root)
    host.withdraw()
    try:
        canvas = tk.Canvas(host, width=400, height=80, bg="#1D2028", highlightthickness=0)
        samples = (
            "Antigravity",
            "Antigravity · Writer-Fudan",
            "Antigravity · hermes-同步 · 执行中",
            "Antigravity ↳ 子代理",
            "今日 Token",
            " · 12.4K",
            "配置…",
        )
        fonts = (
            ("Microsoft YaHei UI", -12, "normal"),
            ("Microsoft YaHei UI", -15, "bold"),
            ("Segoe UI", -15, "normal"),
            ("Segoe UI", -15, "bold"),
        )
        if sys.platform == "win32":
            for font in fonts:
                for text in samples:
                    measured = aa_text.measure_canvas_text(canvas, text, font)
                    photo = aa_text._cached_aa_text_photo(canvas, text, font, "#F5F7FA")
                    assert photo is not None
                    assert abs(measured - photo.width()) <= 2.0

                long_txt = "Antigravity · hermes-同步-超长工作区名称 · 执行中"
                for max_w in (60.0, 100.0, 150.0, 220.0):
                    fitted = aa_text.fit_canvas_text(canvas, long_txt, font, max_w)
                    assert fitted.endswith("…")
                    assert aa_text.measure_canvas_text(canvas, fitted, font) <= max_w
                    photo = aa_text._cached_aa_text_photo(canvas, fitted, font, "#F5F7FA")
                    assert photo is not None
                    assert photo.width() <= max_w + 1

        assert aa_text.measure_canvas_text(canvas, "", ("Segoe UI", -12)) == 0.0
        assert aa_text.fit_canvas_text(canvas, "Antigravity", ("Segoe UI", -12), 0.0) == ""

        # Fake/mock canvas fallback
        fake_font = SimpleNamespace(measure=lambda s: len(s) * 8)
        fake_canvas = SimpleNamespace()
        assert aa_text.measure_canvas_text(fake_canvas, "Antigravity", fake_font) == 88.0
        assert aa_text.fit_canvas_text(fake_canvas, "Antigravity", fake_font, 40.0) == "Anti…"
    finally:
        host.destroy()


def _rects_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _rect_contains(outer: tuple[int, int, int, int], inner: tuple[int, int, int, int], tol: int = 1) -> bool:
    return (
        outer[0] - tol <= inner[0]
        and outer[1] - tol <= inner[1]
        and outer[2] + tol >= inner[2]
        and outer[3] + tol >= inner[3]
    )


def _assert_no_island_text_overlaps(island: AgentIslandWindow) -> None:
    canvas = island.canvas
    cw = int(float(canvas.cget("width")))
    ch = int(float(canvas.cget("height")))
    text_entries = canvas_text_items(canvas)
    assert text_entries, "Expected rendered text items on island canvas"

    text_boxes: list[tuple[int, str, tuple[int, int, int, int]]] = []
    for item_id, txt in text_entries:
        bb = canvas.bbox(item_id)
        assert bb is not None, f"Missing bbox for text item {txt!r}"
        assert bb[0] >= 0 and bb[1] >= 0 and bb[2] <= cw + 1 and bb[3] <= ch + 1, (
            f"Text {txt!r} bbox {bb} exceeds canvas ({cw}, {ch})"
        )
        text_boxes.append((item_id, txt, bb))

    # 1. Zero pairwise overlap among any two text items
    for i, (_id1, t1, b1) in enumerate(text_boxes):
        for _id2, t2, b2 in text_boxes[i + 1 :]:
            assert not _rects_overlap(b1, b2), f"Text overlap: {t1!r} {b1} vs {t2!r} {b2}"

    # 2. Zero overlap between text items and non-container small icons (brand icons / subagent branch / phase icons)
    brand_photo_names = {str(p) for p in getattr(island, "_brand_images", ())}
    icon_photo_names = {str(p) for p in getattr(island, "_icon_images", ())}
    small_icon_names = brand_photo_names | icon_photo_names
    for item_id in canvas.find_all():
        if canvas.type(item_id) != "image":
            continue
        img_name = str(canvas.itemcget(item_id, "image"))
        if img_name not in small_icon_names:
            continue
        ib = canvas.bbox(item_id)
        if ib is None:
            continue
        # Only check small foreground icons (<= 24px), skipping halo/background elements if larger
        if (ib[2] - ib[0]) > 28 or (ib[3] - ib[1]) > 28:
            continue
        for _tid, txt, tb in text_boxes:
            assert not _rects_overlap(ib, tb), f"Icon {ib} overlaps text {txt!r} {tb}"

    # 3. Any pill badge image must either strictly contain its own label or not overlap unrelated text
    text_ids = {tid for tid, _t, _b in text_boxes}
    for item_id in canvas.find_all():
        if canvas.type(item_id) != "image" or item_id in text_ids:
            continue
        img_name = str(canvas.itemcget(item_id, "image"))
        if img_name in small_icon_names:
            continue
        pb = canvas.bbox(item_id)
        if pb is None:
            continue
        pw, ph = pb[2] - pb[0], pb[3] - pb[1]
        # Pill badges have compact width (< half canvas width) and small height (<= 34px)
        if pw >= cw * 0.5 or ph > 36:
            continue
        for _tid, txt, tb in text_boxes:
            if _rects_overlap(pb, tb):
                # If a text item overlaps a pill badge, it must be that pill's own centered/inner label
                assert _rect_contains(pb, tb, tol=3), (
                    f"External text {txt!r} {tb} collides with pill badge {pb}"
                )


def test_island_width_constants_and_zero_overlap_across_dpi_scales(tk_root: tk.Tk) -> None:
    assert ISLAND_COMPACT_MAX_W == 328
    assert ISLAND_COMPACT_TOKEN_MAX_W == 372

    now = datetime.now(UTC)
    parent = AgentSession(
        session_key="ag-main",
        agent_id="antigravity",
        label="Antigravity",
        phase="running",
        source="orca_session",
        detail="执行中",
        started_at=now - timedelta(minutes=3, seconds=12),
        updated_at=now,
        host_app="orca",
        workspace_label="hermes-同步",
    )
    sub = AgentSession(
        session_key="ag-sub-1",
        agent_id="antigravity",
        label="Antigravity",
        phase="running",
        source="orca_session",
        detail="检索代码库",
        started_at=now - timedelta(seconds=48),
        updated_at=now,
        is_subagent=True,
        parent_session_id="ag-main",
        subagent_id="sub-1",
        subagent_type="Researcher",
        host_app="orca",
        workspace_label="hermes-同步",
    )
    orphan = AgentSession(
        session_key="ag-orphan",
        agent_id="antigravity",
        label="Antigravity",
        phase="waiting_approval",
        source="orca_session",
        detail="等待审批",
        started_at=now - timedelta(minutes=1, seconds=5),
        updated_at=now,
        is_subagent=True,
        parent_session_id="missing-parent",
        subagent_id="sub-orphan",
        subagent_type="Reviewer",
        host_app="orca",
        workspace_label="Writer-Fudan",
    )
    snap = AgentActivitySnapshot(sessions=(parent, sub, orphan), observed_at=now)
    token_summary = TokenIslandSummary(
        today_total=12400,
        session_total=4800,
        live_tokens_per_min=620,
        recent_delta=320,
        active_model="claude-sonnet-4-5",
        active_model_short="Sonnet 4.5",
        cache_hit_ratio=0.72,
        is_live=True,
        has_data=True,
        top_models=(
            TokenIslandModelRow("claude-sonnet-4-5", "Sonnet 4.5", 7200, 1800, 1200, 4200, True, 320),
            TokenIslandModelRow("gpt-5.3-codex", "GPT-5.3 Codex", 3800, 1500, 900, 1400, False, 0),
            TokenIslandModelRow("gemini-2.5-pro", "Gemini 2.5 Pro", 1400, 600, 400, 400, False, 0),
        ),
    )

    island = AgentIslandWindow(
        tk_root,
        colors=LIGHT.colors,
        font_family="Microsoft YaHei UI",
        on_open=lambda: None,
        on_save_position=lambda _x, _y: None,
        on_open_settings=lambda: None,
    )
    try:
        island._last_snapshot = snap
        island._show_enabled = True
        island._show_idle = False

        for scale in (1.0, 1.25, 1.5):
            island.scale = scale
            island._apply_fonts(scale)
            island._morph_from_size = island._morph_target_size = None

            # Collapsed without token suffix
            island._token_summary = None
            island._expanded = False
            island._redraw_collapsed()
            _assert_no_island_text_overlaps(island)

            # Collapsed with token suffix
            island._token_summary = token_summary
            island._expanded = False
            island._redraw_collapsed()
            _assert_no_island_text_overlaps(island)

            # Expanded with parent + subagent + orphan + Orca pill + token section + footer
            island._expanded = True
            island._redraw_expanded()
            _assert_no_island_text_overlaps(island)
    finally:
        island.close()
