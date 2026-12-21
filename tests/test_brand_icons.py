"""Tests for official brand icon assets, resolution, packaging paths, and macOS/Tk helpers."""
from __future__ import annotations

import importlib
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
from token_plan_monitor.agent.models import AGENT_CATALOG, agent_brand_icon_id
from token_plan_monitor.agent.presentation import agent_menu_entries, agent_menu_lines
from token_plan_monitor.core import paths
from token_plan_monitor.core.brand_icons import (
    ADAPTIVE_BRAND_ICONS,
    BRAND_ICON_IDS,
    agent_brand_icon,
    brand_icon_path,
    load_brand_icon_image,
    load_brand_icon_png_bytes,
    metered_account_brand_icon,
    model_brand_icon,
    provider_brand_icon,
    token_source_brand_icon,
)
from token_plan_monitor.core.models import MonitorViewState, QuotaWindow, UsageSnapshot
from token_plan_monitor.core.plan_presentation import multi_plan_menu_entries, multi_plan_menu_lines
from token_plan_monitor.core.plan_profiles import MultiPlanViewState
from token_plan_monitor.core.provider_constants import PROVIDER_IDS
from token_plan_monitor.metered.models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredViewState,
)
from token_plan_monitor.metered.presentation import metered_menu_entries, metered_menu_lines
from token_plan_monitor.metered.pricing import BUILTIN_PRICE_RULES
from token_plan_monitor.metered.providers import METERED_PROVIDERS
from token_plan_monitor.providers.registry import BAILIAN_CLAUDE_MODELS, MIMO_CLAUDE_MODELS, PROVIDERS


def test_provider_and_agent_brand_icon_resolution() -> None:
    for provider_id in PROVIDER_IDS:
        icon_id = provider_brand_icon(provider_id)
        assert icon_id in BRAND_ICON_IDS, f"missing icon for provider {provider_id}"

    for spec in PROVIDERS:
        assert spec.brand_icon == provider_brand_icon(spec.id)

    for mspec in METERED_PROVIDERS:
        if mspec.id == METERED_PROVIDER_OPENAI_COMPAT:
            assert provider_brand_icon(mspec.id) is None
            assert mspec.brand_icon == ""
        else:
            assert provider_brand_icon(mspec.id) in BRAND_ICON_IDS
            assert mspec.brand_icon == provider_brand_icon(mspec.id)

    for entry in AGENT_CATALOG:
        assert agent_brand_icon(entry.agent_id) in BRAND_ICON_IDS
        assert agent_brand_icon_id(entry.agent_id) == agent_brand_icon(entry.agent_id)

    for aid, expected_icon in (
        ("hermes", "hermes"),
        ("trae", "trae"),
        ("qoder", "qoder"),
        ("openclaw", "openclaw"),
        ("windsurf", "windsurf"),
        ("kiro", "kiro"),
        ("qwen_code", "qwen"),
    ):
        assert agent_brand_icon(aid) == expected_icon

    assert agent_brand_icon("custom:mybot") is None
    assert agent_brand_icon_id("custom:mybot") == ""


def test_model_brand_icon_resolution() -> None:
    for rule in BUILTIN_PRICE_RULES:
        assert model_brand_icon(rule.model_prefix) in BRAND_ICON_IDS, (
            f"missing icon for BUILTIN_PRICE_RULES prefix {rule.model_prefix}"
        )

    for opt in (*BAILIAN_CLAUDE_MODELS, *MIMO_CLAUDE_MODELS):
        if opt.id == "auto":
            assert model_brand_icon(opt.id) is None
        else:
            assert model_brand_icon(opt.id) in BRAND_ICON_IDS, f"missing icon for {opt.id}"

    vendor_cases = {
        "anthropic/claude-opus-4-6": "claude",
        "openai/gpt-5": "openai",
        "openai/gpt-5-codex": "codex",
        "openai/o3-mini": "openai",
        "google/gemini-3-pro": "gemini",
        "moonshotai/kimi-k2.5": "kimi",
        "z-ai/glm-5": "glm",
        "minimax/minimax-m2.5": "minimax",
        "volcengine/doubao-seed-2-0-pro": "doubao",
        "xiaomi/mimo-v2.6-pro": "xiaomi_mimo",
        "deepseek/deepseek-r1": "deepseek",
        "qwen/qwen3.8-max": "qwen",
    }
    for model_id, expected in vendor_cases.items():
        assert model_brand_icon(model_id) == expected

    assert model_brand_icon("auto") is None
    assert model_brand_icon("unknown-model") is None
    assert model_brand_icon("") is None


def test_bundled_brand_png_assets_are_valid_rgba() -> None:
    expected_files = len(BRAND_ICON_IDS) + len(ADAPTIVE_BRAND_ICONS)
    assert expected_files == 33

    for icon_id in sorted(BRAND_ICON_IDS):
        path = brand_icon_path(icon_id, dark=False)
        assert path is not None and path.is_file(), f"missing PNG for {icon_id}"
        raw = load_brand_icon_png_bytes(icon_id, dark=False)
        assert raw is not None and len(raw) > 100

        with Image.open(path) as img:
            assert img.size == (64, 64)
            assert img.mode == "RGBA"
            alpha_pixels = sum(1 for a in img.getchannel("A").tobytes() if a > 16)
            assert alpha_pixels > 200, f"{icon_id}.png appears visually empty"

        resized = load_brand_icon_image(icon_id, 16, dark=False, background="#FFFFFF")
        assert resized is not None and resized.size == (16, 16)

        if icon_id in ADAPTIVE_BRAND_ICONS:
            dark_path = brand_icon_path(icon_id, dark=True)
            assert dark_path is not None and dark_path.name == f"{icon_id}_dark.png"
            assert dark_path.is_file()
            with Image.open(path) as l_img, Image.open(dark_path) as d_img:
                assert l_img.size == (64, 64) and d_img.size == (64, 64)
                assert l_img.tobytes() != d_img.tobytes(), (
                    f"{icon_id}_dark.png must differ from {icon_id}.png"
                )


def test_resource_path_frozen_modes(monkeypatch, tmp_path: Path) -> None:
    # 1. Windows PyInstaller _MEIPASS
    meipass_dir = tmp_path / "meipass"
    meipass_dir.mkdir()
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass_dir), raising=False)
    monkeypatch.delenv("RESOURCEPATH", raising=False)
    assert paths.resource_path("assets", "brand_icons") == meipass_dir / "assets" / "brand_icons"

    # 2. macOS py2app RESOURCEPATH
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    res_dir = tmp_path / "TokenPlanMonitor.app" / "Contents" / "Resources"
    res_dir.mkdir(parents=True)
    monkeypatch.setenv("RESOURCEPATH", str(res_dir))
    assert paths.resource_path("assets", "brand_icons").resolve() == (res_dir / "assets" / "brand_icons").resolve()

    # 3. macOS .app fallback via sys.executable -> ../Resources
    monkeypatch.delenv("RESOURCEPATH", raising=False)
    exe_path = tmp_path / "TokenPlanMonitor.app" / "Contents" / "MacOS" / "TokenPlanMonitor"
    exe_path.parent.mkdir(parents=True)
    exe_path.write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(exe_path))
    assert paths.resource_path("assets", "brand_icons").resolve() == (res_dir / "assets" / "brand_icons").resolve()

    # 4. Source mode fallback
    monkeypatch.setattr(paths, "is_frozen", lambda: False)
    assert paths.resource_path("assets", "brand_icons") == paths.PROJECT_ROOT / "assets" / "brand_icons"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS AppKit test")
def test_macos_brand_icon_view_and_stub_fallback(monkeypatch) -> None:
    brand_mod = importlib.import_module("token_plan_monitor.macos.brand_icons")

    view = brand_mod.BrandIconView.alloc().initWithFrame_(((0, 0), (16, 16)))
    assert view.set_brand("openai", size=16.0, force_dark=False) is True
    assert view.image() is not None
    assert view.set_brand("openai", size=16.0, force_dark=True) is True
    view.viewDidChangeEffectiveAppearance()

    assert view.set_brand(None, size=16.0, fallback_symbol="network") is True
    assert view.set_brand(None, size=16.0) is False
    assert view.isHidden() is True

    # Verify fake_cocoa-style stubs without setSize_ / setImageScaling_ still work.
    class _FakeImg:
        def initWithData_(self, _d):
            return self
        @classmethod
        def alloc(cls):
            return cls()

    class _FakeAppKit:
        NSImage = _FakeImg

    class _FakeFoundation:
        class NSData:
            @classmethod
            def dataWithBytes_length_(cls, b, n):
                return SimpleNamespace(b=b, n=n)
        @staticmethod
        def NSMakeSize(w, h):
            return (w, h)

    monkeypatch.setattr(brand_mod, "A", _FakeAppKit)
    monkeypatch.setattr(brand_mod, "F", _FakeFoundation)
    brand_mod.ns_brand_image.cache_clear()
    stub_img = brand_mod.ns_brand_image("claude_code", 14.0, dark=False)
    assert stub_img is not None
    brand_mod.ns_brand_image.cache_clear()


def test_metered_account_brand_icon_and_menu_entries() -> None:
    assert metered_account_brand_icon(METERED_PROVIDER_OPENAI_COMPAT, "local_claude_log") == "claude_code"
    assert metered_account_brand_icon(METERED_PROVIDER_OPENAI_COMPAT, "local_codex_log") == "codex"
    assert metered_account_brand_icon(METERED_PROVIDER_OPENAI_COMPAT, "local_antigravity_log") == "antigravity"
    assert metered_account_brand_icon(METERED_PROVIDER_OPENAI_COMPAT, "local_mimocode_log") == "xiaomi_mimo"
    assert metered_account_brand_icon(METERED_PROVIDER_OPENAI_COMPAT, "local_opencode_log") == "opencode"
    assert agent_brand_icon("mimo_code") == "xiaomi_mimo"
    assert token_source_brand_icon("orca") == "orca"
    assert token_source_brand_icon("mimo_code") == "xiaomi_mimo"
    assert metered_account_brand_icon(METERED_PROVIDER_OPENAI_COMPAT, "custom-openai-1") is None
    assert metered_account_brand_icon("deepseek", "ds-main") == "deepseek"
    assert metered_account_brand_icon("volcengine_metered", "volc-1") == "volcengine"

    now = datetime.now(UTC).replace(microsecond=0)
    agent_snap = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                agent_id="codex",
                label="Codex",
                phase="running",
                source="hook",
                session_key="codex-1",
                detail="Running",
                started_at=now - timedelta(seconds=10),
                updated_at=now,
            ),
        ),
        observed_at=now,
    )
    a_entries = agent_menu_entries(agent_snap)
    assert [text for text, _ in a_entries] == list(agent_menu_lines(agent_snap))
    assert a_entries[0][1] == "codex"

    snap1 = UsageSnapshot(
        plan_type="coding_plan",
        plan_name="Coding Plan",
        queried_at=now,
        windows=(QuotaWindow(kind="five_hour", used_percent=20.0, quota=100.0, used=20.0),),
    )
    snap2 = UsageSnapshot(
        plan_type="agent_plan",
        plan_name="Agent Plan",
        queried_at=now,
        windows=(QuotaWindow(kind="five_hour", used_percent=50.0, quota=100.0, used=50.0),),
    )
    st1 = MonitorViewState(target_id="p1", account_id="a1", account_label="百炼", provider="bailian", status="ok", snapshot=snap1)
    st2 = MonitorViewState(target_id="p2", account_id="a2", account_label="Codex", provider="codex", status="ok", snapshot=snap2)
    multi = MultiPlanViewState(items=(st1, st2), active_target_id="p1")
    p_entries = multi_plan_menu_entries(multi, now=now, extra_entries=agent_menu_entries(agent_snap))
    assert [text for text, _ in p_entries] == multi_plan_menu_lines(
        multi, now=now, extra_lines=agent_menu_lines(agent_snap)
    )
    assert p_entries[0][1] == "bailian"
    assert p_entries[1][1] == "codex"
    assert p_entries[-1][1] == "codex"

    m_acct = MeteredAccountState(
        config=MeteredAccountConfig(account_id="ds-1", provider="deepseek", label="DeepSeek"),
        status="ok",
        balance=MeteredBalance(currency="CNY", total_available=Decimal("12.00")),
    )
    m_state = MeteredViewState(accounts=(m_acct,), totals_today=(("CNY", Decimal("1.00")),), totals_month=(("CNY", Decimal("5.00")),))
    m_entries = metered_menu_entries(m_state)
    assert [text for text, _ in m_entries] == metered_menu_lines(m_state)
    assert m_entries[0][1] is None
    assert m_entries[1][1] == "deepseek"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS AppKit test")
def test_macos_popup_and_menu_brand_icons() -> None:
    AppKit = importlib.import_module("AppKit")
    brand_mod = importlib.import_module("token_plan_monitor.macos.brand_icons")
    widgets_mod = importlib.import_module("token_plan_monitor.macos.widgets")

    adaptive = brand_mod.ns_adaptive_brand_image("openai", 14.0, dark=False)
    assert adaptive is not None

    popup = AppKit.NSPopUpButton.alloc().initWithFrame_pullsDown_(((0, 0), (180, 24)), False)
    widgets_mod.set_popup_titles(
        popup,
        ["Claude", "OpenAI", "Custom"],
        selected_index=1,
        icon_ids=["claude", "openai", None],
    )
    assert popup.itemAtIndex_(0).image() is not None
    assert popup.itemAtIndex_(1).image() is not None
    assert popup.itemAtIndex_(2).image() is None
    assert popup.indexOfSelectedItem() == 1

    # Minimal stub popup/item without setImage_/itemAtIndex_ (fake_cocoa parity)
    stub_popup = SimpleNamespace()
    stub_item = SimpleNamespace()
    brand_mod.set_popup_brand_icons(stub_popup, ["claude"])
    brand_mod.set_menu_item_brand_icon(stub_item, "openai")


def test_windows_menu_action_and_header_brand_icon_fields() -> None:
    render_mod = importlib.import_module("token_plan_monitor.ui_tk.popup_menu_render")
    hover_mod = importlib.import_module("token_plan_monitor.ui_tk.card_hover")
    select_mod = importlib.import_module("token_plan_monitor.ui_tk.tk_select")

    act = render_mod.MenuAction("百炼", brand_icon="bailian")
    assert act.brand_icon == "bailian"
    hdr = render_mod.MenuSummaryHeader(title="Test", status="ok", brand_icon="volcengine", agent_brand_icon="codex")
    assert hdr.brand_icon == "volcengine"
    assert hdr.agent_brand_icon == "codex"
    assert callable(hover_mod.build_menu_summary_header)

    stub_sel = SimpleNamespace(
        _values=("gpt-5", "claude-sonnet-4-6", "custom"),
        _icons=("openai", None),
        _icon_resolver=model_brand_icon,
        _selected_idx=1,
        get=lambda: "claude-sonnet-4-6",
    )
    assert select_mod.FluentSelect._resolved_icons(stub_sel) == ("openai", None, None)
    assert select_mod.FluentSelect._selected_icon(stub_sel) is None
    stub_sel._icons = ()
    assert select_mod.FluentSelect._resolved_icons(stub_sel) == ("openai", "claude", None)
    assert select_mod.FluentSelect._selected_icon(stub_sel) == "claude"

    controls_mod = importlib.import_module("token_plan_monitor.ui_tk.tk_controls")
    seg_stub = SimpleNamespace(
        colors={"surface": "#ffffff", "card": "#ffffff"},
        items=[("claude", "Claude Code"), ("codex", "Codex")],
        _thumb_photos={"k": object()},
        _icon_photos=[object(), object()],
        _trough_cache_key="k",
        _thumb_cache_key="k",
        _hover_cache_key="k",
        _bg_key="surface",
        configure=lambda **_kw: None,
        _draw=lambda: None,
    )
    controls_mod.SegmentedBar.set_theme(seg_stub, {"surface": "#111111", "card": "#111111"})
    assert len(seg_stub._icon_photos) == len(seg_stub.items)


def test_brand_icon_aliases_and_windows_regressions(tk_root, monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    import tkinter as tk

    from token_plan_monitor.core.appearance import DARK, LIGHT
    from token_plan_monitor.core.presentation import quota_display
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.metered.models import METERED_PROVIDER_OPENAI_COMPAT
    from token_plan_monitor.ui_tk import quota_card as qc_mod
    from token_plan_monitor.ui_tk.brand_icons import (
        make_brand_icon_label,
        make_generic_network_icon_label,
    )
    from token_plan_monitor.ui_tk.card_hover_summary import build_menu_summary_header
    from token_plan_monitor.ui_tk.history_view import HistoryWindow
    from token_plan_monitor.ui_tk.quota_card import QuotaCard
    from token_plan_monitor.ui_tk.tk_select import FluentSelect

    # 1) Bare Claude family, ark-code endpoint, and mimo provider alias
    assert provider_brand_icon("mimo") == "xiaomi_mimo"
    assert model_brand_icon("sonnet-4-6") == "claude"
    assert model_brand_icon("opus-4-6") == "claude"
    assert model_brand_icon("haiku-4-5") == "claude"
    assert model_brand_icon("ark-code-latest") == "volcengine"

    # 2) QuotaCard 320px minimum width preserves header brand icon even with multi-plan + metered + stale
    now = datetime.now(UTC)
    snap = UsageSnapshot(
        plan_type="agent_plan",
        queried_at=now,
        windows=(QuotaWindow(kind="five_hour", used_percent=20.0, reset_at=now + timedelta(hours=2)),),
    )
    s1 = MonitorViewState(status="stale", provider="volcengine", account_id="a1", target_id="a1:agent_plan", snapshot=snap, snapshot_from_cache=True)
    s2 = MonitorViewState(status="ok", provider="bailian", account_id="b1", target_id="b1:coding_plan", snapshot=snap)
    multi = MultiPlanViewState(items=(s1, s2), active_target_id=s1.target_id)
    m_compat = MeteredAccountState(
        config=MeteredAccountConfig(account_id="compat1", provider=METERED_PROVIDER_OPENAI_COMPAT, label="中转 A"),
        status="ok",
        balance=MeteredBalance(currency="CNY", total_available=Decimal("10.00")),
    )
    m_state = MeteredViewState(accounts=(m_compat,))

    host = tk.Toplevel(tk_root)
    host.withdraw()
    try:
        hdr_advances: list[float] = []
        orig_hdr_icon = qc_mod.draw_card_header_brand_icon

        def _spy_hdr_icon(c, inset, header_y, icon_id, *, avail_w=None):
            adv = orig_hdr_icon(c, inset, header_y, icon_id, avail_w=avail_w)
            hdr_advances.append(adv)
            return adv

        monkeypatch.setattr(qc_mod, "draw_card_header_brand_icon", _spy_hdr_icon)
        card = QuotaCard(host, dict(LIGHT.colors), "Microsoft YaHei UI")
        card.configure(width=round(320 * card.scale), height=round(130 * card.scale))
        card.pack()
        host.update_idletasks()
        card.metered_state = m_state
        card.view_mode = "plan"
        card.render(s1, quota_display(s1), multi_state=multi)
        assert hdr_advances and hdr_advances[-1] > 0.0
        hdr_advances.clear()
        card._card_hovered = True
        card._refresh_reveal_t = 1.0
        card.draw()
        assert hdr_advances and hdr_advances[-1] > 0.0

        # 3) FluentSelect reserves brand icon width so trigger text isn't truncated
        sel = FluentSelect(
            host,
            LIGHT.colors,
            "Microsoft YaHei UI",
            values=("Claude Code", "Antigravity"),
            icons=("claude_code", "antigravity"),
            width=11,
        )
        sel.current(0)
        sel.pack()
        host.update_idletasks()
        assert sel.itemcget(sel._text_item, "text") == "Claude Code"

        # 4) Label photo retention and generic network fallback for openai_compatible
        built_brand = make_brand_icon_label(host, "claude_code", 16, colors=LIGHT.colors)
        assert built_brand is not None and built_brand[0]._brand_photo is built_brand[1]
        built_net = make_generic_network_icon_label(host, 16, colors=DARK.colors)
        assert built_net is not None and built_net[0]._brand_photo is built_net[1]

        # 5) Menu summary header populates per-account metered_rows with icons / __network__ sentinel
        hdr = build_menu_summary_header(
            s1,
            quota_display(s1),
            metered_state=MeteredViewState(
                accounts=(
                    MeteredAccountState(
                        config=MeteredAccountConfig(account_id="ds", provider="deepseek", label="DeepSeek"),
                        status="ok",
                        balance=MeteredBalance(currency="CNY", total_available=Decimal("20.00")),
                    ),
                    m_compat,
                ),
                totals_today=(("CNY", Decimal("1.50")),),
                totals_month=(("CNY", Decimal("8.00")),),
                approx_today=("CNY", Decimal("1.50")),
            ),
        )
        assert "今日 ¥1.50" in hdr.metered_line
        assert hdr.metered_rows == (
            ("DeepSeek · 余额 ¥20.00", "deepseek"),
            ("中转 A · 余额 ¥10.00", "__network__"),
        )

        # 6) Embedded HistoryWindow attaches brand icon onto context_label in Plan & Metered modes
        hist_container = tk.Frame(host)
        hist_container.pack()
        hist_app = SimpleNamespace(
            root=tk_root,
            storage=Storage(tmp_path),
            colors=dict(LIGHT.colors),
            theme=LIGHT,
            font_family="Microsoft YaHei UI",
            numeric_font="Segoe UI",
            mono_font="Cascadia Mono",
            px=lambda n: n,
            view_mode="plan",
            _metered_state=MeteredViewState(
                accounts=(
                    MeteredAccountState(
                        config=MeteredAccountConfig(account_id="ds", provider="deepseek", label="DeepSeek"),
                        status="ok",
                    ),
                ),
            ),
            multi_state=multi,
            _popup_scale=1.0,
            _active_view="history",
            popup_ctrl=SimpleNamespace(_quota_action=lambda: None, _show_main_view=lambda _view: None),
        )
        hw = HistoryWindow(hist_app)
        hw.open(s1, container=hist_container, host_window=host)
        assert hw.title_label is None and hw.context_label is not None
        assert getattr(hw.context_label, "_brand_photo", None) is not None
        hw.set_view_mode("metered")
        assert getattr(hw.context_label, "_brand_photo", None) is not None
        hw.close()
    finally:
        host.destroy()
