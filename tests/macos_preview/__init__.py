"""Isolated fake-data native preview and deterministic GUI smoke checks."""
from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import AppKit as A
import Foundation as F
from PyObjCTools import AppHelper

from token_plan_monitor.core.models import Credentials
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.macos.ui import MonitorUI

from .assertions import key_event
from .checks_card import check_card_modes, check_quota_rings, check_states_and_details
from .checks_claude import check_claude_and_catalog
from .checks_features import check_agent_indicators, check_metered_ui, check_multi_plan_ui
from .checks_history import check_history_window
from .checks_settings import check_settings_and_providers, check_window_geometry_and_drafts
from .fixtures import FakeAgentMonitor, FakeMonitor, MemoryKeyring, offline_fetch, states

__all__ = ["FakeAgentMonitor", "FakeMonitor", "MemoryKeyring", "main", "states"]


def _verify_frozen_bundle() -> None:
    if not getattr(sys, "frozen", False):
        return
    import ssl

    import certifi
    import keyring.backends.macOS as backend
    import objc
    import PIL.Image
    import requests

    import token_plan_monitor

    contents = Path(sys.executable).resolve().parents[1]
    for module in (certifi, backend, requests, ssl, objc, PIL.Image, token_plan_monitor):
        assert Path(module.__file__).resolve().is_relative_to(contents), module.__file__
    assert Path(certifi.where()).is_file()
    assert backend.Keyring.priority > 0


def _write_smoke_report(artifacts: Path, appearance: str, focus_modes: list[str]) -> None:
    # Explicit UTF-8: inside the py2app bundle the preferred encoding is ASCII.
    (artifacts / "smoke-result.txt").write_text(
        f"PASS: appearance={appearance} (captures never include blur, window shadows or the stock focus ring)\n"
        + f"NOTE: focus-ring end-to-end branch exercised = {sorted(set(focus_modes)) or 'none'}"
          " (key-window lighting needs the on-display check)\n"
        + f"PASS: {len(states())} fake states across both providers, capped/scrollable settings window with width-following footer, default/small/wide responsive windows, remaining progress and AX labels, focus/scroll preservation, settings validation/help, card refresh button, click/move/resize gestures and no details buttons, geometry preferences, desktop/floating modes and menus, hidden/visible restart, shutdown\n"
        + "PASS: history window — menu entry/exclusion, per-cycle line+area layers against the real pure rules, grid/threshold/endpoint/crosshair by layer name, tooltip value-first honesty (percent-only never gains absolutes), 24h/90d range rescope, table twin rows/columns and collapse, empty/thin/unconfigured copy, width-following charts, scroll preservation, refresh hold, close/reopen\n"
        + "PASS: centered native field/editor, long URL scrolling, padded hit targets, collapsed Claude options and validation focus, pinned write feedback, Escape and titlebar close\n"
        + "PASS: quota style save, retry, cancel, restart, ring values, minimum card layout and details focus\n"
        + ("PASS: bundled runtime, certificates and Keychain backend imports\n" if getattr(sys, "frozen", False) else ""),
        encoding="utf-8",
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--state", choices=states(), default="agent")
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts/macos"))
    parser.add_argument("--appearance", choices=("system", "light", "dark"), default="system")
    args = parser.parse_args(argv)
    with TemporaryDirectory(prefix="token-monitor-preview-") as temporary:
        storage = Storage(Path(temporary), MemoryKeyring())
        storage.save_credentials(Credentials("preview-ak", "preview-secret"))
        if args.appearance != "system":
            A.NSApplication.sharedApplication().setAppearance_(A.NSAppearance.appearanceNamed_(
                A.NSAppearanceNameAqua if args.appearance == "light"
                else A.NSAppearanceNameDarkAqua))
        ui = MonitorUI(FakeMonitor(states()[args.state], storage), storage, agent_monitor=FakeAgentMonitor())
        ui.notifier = SimpleNamespace(
            authorization_status=lambda: "unavailable",
            request_authorization=lambda: None,
            notify=lambda event: None,
            notify_agent=lambda event: None,
        )
        claude_home = Path(temporary) / "claude-home"
        ui.claude_paths_override = (claude_home / "settings.json", claude_home / ".claude.json")
        ui._fetch_model_ids = offline_fetch
        ui.setup()
        ui.show_details()
        failure = []
        focus_modes: list[str] = []

        def smoke():
            try:
                args.artifacts.mkdir(parents=True, exist_ok=True)
                _verify_frozen_bundle()
                check_states_and_details(ui, args.artifacts)
                check_history_window(ui, args.artifacts)
                check_settings_and_providers(ui, storage, args.artifacts, focus_modes)
                check_claude_and_catalog(ui, storage, claude_home, args.artifacts)
                check_window_geometry_and_drafts(ui, storage, claude_home, args.artifacts)

                ui.toggle_card()
                assert not ui.card.isVisible()
                ui.toggle_card()
                assert ui.card.isVisible()
                ui.toggle_topmost()
                assert ui.card.level() == A.NSNormalWindowLevel
                check_card_modes(ui, storage)
                ui.preferences = replace(ui.preferences, x=-100000, y=-100000)
                ui.position_card()
                ui.clamp_and_save_card()
                assert storage.load_widget_preferences() == ui.preferences
                ui.show_details()
                ui.details.sendEvent_(key_event(ui.details, "\x1b", 53))
                assert not ui.details.isVisible()
                ui.show_details()
                ui.details.performClose_(None)
                assert not ui.details.isVisible()
                check_quota_rings(ui, storage, args.artifacts)
                check_agent_indicators(ui, storage, args.artifacts)
                check_metered_ui(ui, storage, args.artifacts)
                check_multi_plan_ui(ui, storage, args.artifacts)
                assert "winreg" not in sys.modules
                _write_smoke_report(args.artifacts, args.appearance, focus_modes)
                print("Native macOS smoke checks passed", flush=True)
            except BaseException as exc:
                import traceback
                traceback.print_exc()
                failure.append(exc)
            finally:
                ui.shutdown()
                ui.app.stop_(None)
                event = A.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                    A.NSEventTypeApplicationDefined, F.NSMakePoint(0, 0), 0, 0, 0, None, 0, 0, 0)
                ui.app.postEvent_atStart_(event, True)

        if args.smoke_test:
            AppHelper.callLater(0.5, smoke)
        try:
            ui.app.run()
        finally:
            ui.shutdown()
        if failure:
            raise SystemExit(1)
