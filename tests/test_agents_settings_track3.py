"""Unit tests for Track 3: AA probe dots, 3-column agent cells, role_font badges, and 600px Hook row fit."""
from __future__ import annotations

import ast
import gc
import inspect
import json
import sys
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import ttk

import pytest

from token_plan_monitor.agent.activity import AGENT_CATALOG
from token_plan_monitor.core.agent_discovery_probe import AgentProbeStatus
from token_plan_monitor.core.appearance import DARK, LIGHT
from token_plan_monitor.core.brand_icons import agent_brand_icon
from token_plan_monitor.core.models import Credentials, Settings
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.ui_tk import popup_dpi, tk_icons
from token_plan_monitor.ui_tk import settings_agents_page as agents_page
from token_plan_monitor.ui_tk.tk_collapsible import CollapsibleSection
from token_plan_monitor.ui_tk.ui import MonitorUI

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk Agents settings Track 3 tests")


class _MemKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.values[(service, username)] = value

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


class _FakeMonitor:
    def update_preferences(self, _settings: Settings) -> None:
        return None

    def update_configuration(self, _settings, _credentials, *, query: bool = False) -> tuple[int, int]:
        return (1, 1)

    def stop(self, timeout: float = 0.0) -> None:
        return None


def _make_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tk_root: tk.Tk,
    *,
    scale: float = 1.0,
) -> MonitorUI:
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui.tk.Tk", lambda: tk_root)
    monkeypatch.setattr(tk_root, "destroy", lambda: None)
    storage = Storage(tmp_path, _MemKeyring())
    storage.save_settings(Settings(provider="volcengine", region="cn-beijing"))
    storage.save_credentials(Credentials("ak-track3", "sk-track3"), "volcengine")
    app = MonitorUI(_FakeMonitor(), storage)
    app._popup_scale = scale
    app.theme_ctrl._set_theme("light")
    return app


def _open_standalone_agents_dialog(app: MonitorUI, *, width: int = 600, height: int = 720):
    app.open_settings("agents")
    dlg = app._settings_dialog
    assert dlg is not None and dlg.window is not None
    dlg.window.geometry(f"{width}x{height}")
    dlg.window.update()
    if dlg.body is not None:
        dlg.body.flush_wrap()
    dlg.window.update()
    return dlg


def _resolve_label_font(widget: tk.Label) -> tkfont.Font:
    font_name = str(widget.cget("font"))
    return tkfont.Font(root=widget.winfo_toplevel(), name=font_name, exists=True)


# ---------------------------------------------------------------------------
# 1. Anti-aliased probe dots via tk_icons.dot_image (zero create_oval)
# ---------------------------------------------------------------------------


def test_probe_dots_use_dot_image_and_zero_create_oval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    src_path = Path(inspect.getsourcefile(agents_page))  # type: ignore[arg-type]
    src = src_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(src_path))
    oval_calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "create_oval"
    ]
    assert oval_calls == [], "settings_agents_page.py must not call Canvas.create_oval"
    assert "dot_image" in src

    dot_calls: list[tuple[int, str, str | None]] = []
    orig_dot_image = tk_icons.dot_image

    def _spy_dot_image(diameter: int, color: str, *, background: str | None = None):
        dot_calls.append((diameter, color, background))
        return orig_dot_image(diameter, color, background=background)

    monkeypatch.setattr(agents_page, "dot_image", _spy_dot_image)

    app = _make_app(tmp_path, monkeypatch, tk_root)
    try:
        dlg = _open_standalone_agents_dialog(app)
        probe_widgets = dlg._agent_probe_widgets
        assert len(probe_widgets) == len(AGENT_CATALOG)
        assert len(dot_calls) >= 1
        assert all(bg == LIGHT.colors["card"] for _d, _c, bg in dot_calls)

        dot_cache = dlg._agent_dot_photos
        assert isinstance(dot_cache, dict) and len(dot_cache) >= 1

        for agent_id, (dot_lbl, _badge_lbl) in probe_widgets.items():
            assert isinstance(dot_lbl, tk.Label), f"{agent_id} dot must be a tk.Label"
            assert not isinstance(dot_lbl, tk.Canvas)
            assert str(dot_lbl.cget("image")) != ""
            strong_ref = getattr(dot_lbl, "_dot_photo", None)
            assert strong_ref is not None
            assert strong_ref in dot_cache.values()
            # No Canvas widget inside any agent cell
            cell = dot_lbl.master
            assert not any(isinstance(ch, tk.Canvas) for ch in cell.winfo_children())
    finally:
        app.shutdown()


# ---------------------------------------------------------------------------
# 2. Light/Dark theme switch & detected/undetected probe refresh + cache reuse
# ---------------------------------------------------------------------------


def test_probe_dots_retheme_and_probe_status_refresh_without_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    app = _make_app(tmp_path, monkeypatch, tk_root)
    try:
        dlg = _open_standalone_agents_dialog(app)
        probe_widgets = dlg._agent_probe_widgets
        target_id = "claude_code"
        dot_lbl, badge_lbl = probe_widgets[target_id]

        # Force initial state: undetected in LIGHT theme
        undetected_map = {
            e.agent_id: AgentProbeStatus(False, "Hook" if e.agent_id == target_id else "进程", "未发现")
            for e in AGENT_CATALOG
        }
        agents_page.refresh_agent_probe_status(dlg, undetected_map)
        assert dot_lbl.cget("bg") == LIGHT.colors["card"]
        light_muted_photo = dot_lbl._dot_photo
        assert badge_lbl.cget("fg") == LIGHT.colors["muted"]

        # Flip to detected in LIGHT theme
        detected_map = dict(undetected_map)
        detected_map[target_id] = AgentProbeStatus(True, "Hook", "已发现")
        agents_page.refresh_agent_probe_status(dlg, detected_map)
        light_ok_photo = dot_lbl._dot_photo
        assert light_ok_photo is not light_muted_photo
        assert str(dot_lbl.cget("image")) == str(light_ok_photo)
        assert badge_lbl.cget("fg") == LIGHT.colors["status_ok_text"]

        # Switch theme LIGHT -> DARK: preserves detected state, updates dot image & card bg
        app.theme_ctrl._set_theme("dark")
        dlg.window.update()
        assert dot_lbl.cget("bg") == DARK.colors["card"]
        dark_ok_photo = dot_lbl._dot_photo
        assert dark_ok_photo is not light_ok_photo
        assert str(dot_lbl.cget("image")) == str(dark_ok_photo)
        assert badge_lbl.cget("bg") == DARK.colors["well_inset"]
        assert badge_lbl.cget("fg") == DARK.colors["status_ok_text"]

        # Toggle back to undetected while in DARK theme
        agents_page.refresh_agent_probe_status(dlg, undetected_map)
        dark_muted_photo = dot_lbl._dot_photo
        assert dark_muted_photo is not dark_ok_photo
        assert dot_lbl.cget("bg") == DARK.colors["card"]
        assert badge_lbl.cget("fg") == DARK.colors["muted"]

        # Repeated DARK <-> LIGHT switches must reuse cached PhotoImages (no GDI leak)
        cache_size_after_both = len(dlg._agent_dot_photos)
        assert cache_size_after_both <= 4
        for mode in ("light", "dark", "light", "dark", "light"):
            app.theme_ctrl._set_theme(mode)
        dlg.window.update()
        assert len(dlg._agent_dot_photos) == cache_size_after_both
        assert dot_lbl.cget("bg") == LIGHT.colors["card"]
        assert dot_lbl._dot_photo is light_muted_photo
        assert light_muted_photo in dlg._agent_dot_photos.values()
    finally:
        app.shutdown()


# ---------------------------------------------------------------------------
# 3. 3-column grid inside every agent cell + preserved 2-col uniform L1/L2
# ---------------------------------------------------------------------------


def test_agent_cells_use_3_col_grid_and_preserve_batch_a_structure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    app = _make_app(tmp_path, monkeypatch, tk_root)
    try:
        dlg = _open_standalone_agents_dialog(app)
        assert isinstance(dlg.agents_notif_section, CollapsibleSection)
        assert isinstance(dlg.agents_extended_section, CollapsibleSection)
        assert dlg.agents_notif_section.expanded is False
        assert dlg.agents_extended_section.expanded is False

        hosts: set[tk.Misc] = set()
        for agent_id, (dot_lbl, badge_lbl) in dlg._agent_probe_widgets.items():
            cell = dot_lbl.master
            hosts.add(cell.master)

            # 3-column grid weights: col0=0 (dot), col1=1 (cb), col2=0 (badge)
            assert int(cell.columnconfigure(0)["weight"]) == 0
            assert int(cell.columnconfigure(1)["weight"]) == 1
            assert int(cell.columnconfigure(2)["weight"]) == 0

            # Children placement via grid
            assert dot_lbl.winfo_manager() == "grid"
            assert int(dot_lbl.grid_info()["column"]) == 0
            assert badge_lbl.winfo_manager() == "grid"
            assert int(badge_lbl.grid_info()["column"]) == 2

            cbs = [w for w in cell.winfo_children() if isinstance(w, ttk.Checkbutton)]
            assert len(cbs) == 1, f"{agent_id} cell must contain exactly one Checkbutton"
            cb = cbs[0]
            assert cb.winfo_manager() == "grid"
            assert int(cb.grid_info()["column"]) == 1

        # L1 & L2 parent grids preserve 2-column uniform layout
        uniforms = {
            (str(h.columnconfigure(0)["uniform"]), str(h.columnconfigure(1)["uniform"]))
            for h in hosts
        }
        assert ("agent_col", "agent_col") in uniforms
        if len(hosts) > 1:
            assert ("agent_l2_col", "agent_l2_col") in uniforms
    finally:
        app.shutdown()


# ---------------------------------------------------------------------------
# 4. Pixel-scaled badge font via typography.role_font (negative pixel size)
# ---------------------------------------------------------------------------


def test_badge_font_uses_pixel_scaled_role_font_and_tracks_dpi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    app = _make_app(tmp_path, monkeypatch, tk_root, scale=1.0)
    try:
        # Open embedded Agents page inside popup so apply_popup_dpi_change rescales it live
        app._create_popup()
        app.open_settings("agents")
        dlg = app._settings_dialog
        assert dlg is not None and dlg._embedded is True
        assert app.theme.name == "light"
        tk_root.update()

        sizes_1x: set[int] = set()
        dot_widths_1x: set[int] = set()
        for _agent_id, (dot_lbl, badge_lbl) in dlg._agent_probe_widgets.items():
            f = _resolve_label_font(badge_lbl)
            sz = int(f.cget("size"))
            assert sz < 0, f"Badge font size must be negative pixel size, got {sz}"
            sizes_1x.add(sz)
            dot_widths_1x.add(dot_lbl._dot_photo.width())
        assert sizes_1x == {-11}
        assert dot_widths_1x == {6}
        assert dlg._agent_brand_photos
        assert all(p.width() == 16 for p in dlg._agent_brand_photos)

        # Live DPI change via apply_popup_dpi_change WITHOUT switching theme
        theme_calls: list[str] = []
        orig_set_theme = app.theme_ctrl._set_theme

        def _spy_set_theme(mode: str, *, persist: bool = False) -> None:
            theme_calls.append(mode)
            orig_set_theme(mode, persist=persist)

        monkeypatch.setattr(app.theme_ctrl, "_set_theme", _spy_set_theme)

        popup_dpi.apply_popup_dpi_change(app, 144)  # 150% DPI -> scale 1.5
        tk_root.update()

        assert theme_calls == [], "DPI rescale must not require a theme switch"
        assert app.theme.name == "light"

        sample_dot, sample_badge = next(iter(dlg._agent_probe_widgets.values()))
        assert int(_resolve_label_font(sample_badge).cget("size")) == -16
        assert sample_dot._dot_photo.width() == 9
        assert sample_dot._dot_photo.height() == 9
        assert dlg._agent_brand_photos
        assert all(p.width() == 24 and p.height() == 24 for p in dlg._agent_brand_photos)
    finally:
        app.shutdown()


# ---------------------------------------------------------------------------
# 5. Destroy cleanup releases dot/brand refs and Tcl PhotoImages without leaks
# ---------------------------------------------------------------------------


def test_destroy_clears_probe_dot_and_brand_photo_refs_without_tcl_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    app = _make_app(tmp_path, monkeypatch, tk_root, scale=1.0)
    try:
        dlg = _open_standalone_agents_dialog(app)
        dot_cache = dlg._agent_dot_photos
        probe_widgets = dlg._agent_probe_widgets
        brand_widgets = dlg._agent_brand_widgets
        assert len(dot_cache) >= 1
        assert len(probe_widgets) == len(AGENT_CATALOG)
        assert len(brand_widgets) >= 2

        captured_dots = [dot_lbl for dot_lbl, _badge in probe_widgets.values()]
        dot_tcl_names = {str(photo) for photo in dot_cache.values()}
        assert dot_tcl_names.issubset(set(tk_root.tk.call("image", "names")))

        # Destroying only grid_frame must clear surviving sibling dot labels (e.g. L2) cleanly
        grid_frame = next(iter(probe_widgets.values()))[0].master.master
        grid_frame.destroy()
        tk_root.update()
        gc.collect()

        assert dot_cache == {}
        assert probe_widgets == {}
        assert brand_widgets == []
        assert dlg._agent_brand_photos == []
        for dot_lbl in captured_dots:
            assert not hasattr(dot_lbl, "_dot_photo")
            if dot_lbl.winfo_exists():
                assert str(dot_lbl.cget("image")) == ""

        live_images = set(tk_root.tk.call("image", "names"))
        assert dot_tcl_names.isdisjoint(live_images)
    finally:
        app.shutdown()


# ---------------------------------------------------------------------------
# 6. brand_widgets records resolved agent_brand_icon(agent_id), not raw agent_id
# ---------------------------------------------------------------------------


def test_brand_widgets_record_resolved_agent_brand_icon_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    def _aliased_brand_icon(agent_id: str | None) -> str | None:
        if agent_id == "claude_code":
            return "claude"
        return agent_brand_icon(agent_id)

    monkeypatch.setattr(agents_page, "agent_brand_icon", _aliased_brand_icon)

    app = _make_app(tmp_path, monkeypatch, tk_root, scale=1.0)
    try:
        dlg = _open_standalone_agents_dialog(app)
        well_entries = [
            icon_id for _w, icon_id, bg_key in dlg._agent_brand_widgets if bg_key == "well_inset"
        ]
        assert "claude" in well_entries
        assert "claude_code" not in well_entries
        assert agent_brand_icon("antigravity") in well_entries

        card_entries = {
            icon_id for _w, icon_id, bg_key in dlg._agent_brand_widgets if bg_key == "card"
        }
        assert "xiaomi_mimo" in card_entries and "mimo_code" not in card_entries
        assert "qwen" in card_entries and "qwen_code" not in card_entries
    finally:
        app.shutdown()


# ---------------------------------------------------------------------------
# 5. Hook action rows fit within 600px settings window without horizontal clip
# ---------------------------------------------------------------------------


def test_hook_rows_fit_within_600px_window_and_wrap_when_narrow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tk_root: tk.Tk
) -> None:
    claude_settings = tmp_path / "very_long_profile_directory_name_for_wrap_test" / ".claude" / "settings.json"
    claude_settings.parent.mkdir(parents=True, exist_ok=True)
    agy_hooks = tmp_path / "very_long_profile_directory_name_for_wrap_test" / ".gemini" / "antigravity" / "hooks.json"
    agy_hooks.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(agents_page, "antigravity_hooks_path", lambda: agy_hooks)

    app = _make_app(tmp_path, monkeypatch, tk_root, scale=1.0)
    app.claude_paths_override = (claude_settings, tmp_path / ".claude.json")
    try:
        dlg = _open_standalone_agents_dialog(app, width=600, height=760)
        assert dlg.body is not None
        # Client viewport width at 600px settings window (<= 600px after chrome/borders)
        if dlg.window.winfo_width() > 600:
            delta = dlg.window.winfo_width() - 600
            dlg.window.minsize(max(200, 600 - delta), 260)
            dlg.window.geometry(f"{600 - delta}x760")
            dlg.window.update()
        assert dlg.window.winfo_width() <= 600
        assert dlg.body.winfo_width() <= 600

        def _assert_hook_bounds() -> None:
            dlg.window.update()
            if dlg.body is not None:
                dlg.body.flush_wrap()
            dlg.window.update()
            for inst_btn, rem_btn, status_lbl, pill in (
                (dlg._agent_install_hook_btn, dlg._agent_remove_hook_btn, dlg._agent_hook_status, dlg._agent_hook_pill),
                (dlg.agy_install_hook_btn, dlg.agy_remove_hook_btn, dlg.agy_hook_status, dlg.agy_hook_pill),
            ):
                row = inst_btn.master
                row_w = row.winfo_width()
                assert row_w > 100
                assert inst_btn.winfo_manager() == "grid"
                assert rem_btn.winfo_manager() == "grid"
                assert row.winfo_reqwidth() <= row_w
                assert inst_btn.winfo_x() + inst_btn.winfo_width() <= row_w
                assert rem_btn.winfo_x() + rem_btn.winfo_width() <= row_w
                # Status path & header pill stay inside their well containers
                assert status_lbl.winfo_x() + status_lbl.winfo_width() <= status_lbl.master.winfo_width()
                assert pill.winfo_x() + pill.winfo_width() <= pill.master.winfo_width()

        # State A: neither hook installed (longest button text: "安装 Claude Code Hook" / "安装 Antigravity Hook")
        _assert_hook_bounds()

        # State B: legacy Claude hook (upgrade label) + installed Antigravity hook
        from token_plan_monitor.agent.hooks import CLAUDE_HOOK_MARKER

        claude_settings.write_text(
            json.dumps({
                "hooks": {
                    "PreToolUse": [{"hooks": [{"type": "command", "command": f"python -m token_plan_monitor agent-hook --marker {CLAUDE_HOOK_MARKER}"}]}]
                }
            }),
            encoding="utf-8",
        )
        agents_page.apply_antigravity_hook_install(agy_hooks, "python -m token_plan_monitor agent-hook --agent antigravity")
        agents_page.refresh_agent_hook_status(dlg)
        _assert_hook_bounds()

        # Direct narrow-width test: responsive grid unconditionally wraps to 2 rows without clip
        narrow_win = tk.Toplevel(tk_root)
        narrow_win.geometry("210x120")
        try:
            row_test = ttk.Frame(narrow_win, style="Card.TFrame")
            row_test.pack(fill="x")
            b1 = ttk.Button(row_test, text="安装 Antigravity Hook", style="CompactCardPrimary.TButton")
            b2 = ttk.Button(row_test, text="移除 Antigravity Hook", style="CompactCardDanger.TButton")
            agents_page._bind_responsive_hook_row(row_test, b1, b2, gap=8, vgap=6)
            narrow_win.update()
            assert int(b1.grid_info()["row"]) == 0
            assert int(b2.grid_info()["row"]) == 1
            assert b1.winfo_x() + b1.winfo_width() <= row_test.winfo_width()
            assert b2.winfo_x() + b2.winfo_width() <= row_test.winfo_width()

            # Widening restores single horizontal row cleanly
            narrow_win.geometry("480x120")
            narrow_win.update()
            assert int(b1.grid_info()["row"]) == 0
            assert int(b2.grid_info()["row"]) == 0
            assert b2.winfo_x() + b2.winfo_width() <= row_test.winfo_width()
        finally:
            narrow_win.destroy()

        _assert_hook_bounds()
    finally:
        app.shutdown()
