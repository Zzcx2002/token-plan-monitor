"""Tests for official brand icon assets, resolution, packaging paths, and macOS/Tk helpers."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from token_plan_monitor.agent.models import AGENT_CATALOG, agent_brand_icon_id
from token_plan_monitor.core import paths
from token_plan_monitor.core.brand_icons import (
    ADAPTIVE_BRAND_ICONS,
    BRAND_ICON_IDS,
    agent_brand_icon,
    brand_icon_path,
    load_brand_icon_image,
    load_brand_icon_png_bytes,
    model_brand_icon,
    provider_brand_icon,
)
from token_plan_monitor.core.provider_constants import PROVIDER_IDS
from token_plan_monitor.metered.models import METERED_PROVIDER_OPENAI_COMPAT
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
    assert expected_files == 23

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
