"""Regression tests for Wave 1C P0 fixes (macOS bundle/hook CLI, hook_install lock/ancestors, __main__ startup)."""
from __future__ import annotations

import logging
import os
import plistlib
import sys
import types
from contextlib import contextmanager
from pathlib import Path

import pytest


def test_setup_macos_and_build_macos_bundle_executable_consistency():
    root = Path(__file__).resolve().parents[1]
    setup_text = (root / "setup_macos.py").read_text(encoding="utf-8")
    build_text = (root / "scripts/build_macos.py").read_text(encoding="utf-8")

    assert 'name="TokenPlanMonitor"' in setup_text
    assert '"CFBundleExecutable": "TokenPlanMonitor"' in setup_text
    assert 'APP / "Contents/MacOS/TokenPlanMonitor"' in build_text


def test_default_hook_argv_macos_reads_info_plist_and_fallbacks(tmp_path, monkeypatch):
    import token_plan_monitor.agent.hook_cli as hook_cli_mod

    monkeypatch.setattr(hook_cli_mod, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "platform", "darwin")

    contents = tmp_path / "App.app/Contents"
    macos = contents / "MacOS"
    macos.mkdir(parents=True)
    py_bin = macos / "python"
    py_bin.write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(py_bin))

    # 1. Reads CFBundleExecutable from ../Info.plist
    custom_bin = macos / "CustomExec"
    custom_bin.write_text("", encoding="utf-8")
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump({"CFBundleExecutable": "CustomExec"}, handle)
    argv = hook_cli_mod.default_hook_argv("claude_code")
    assert Path(argv[0]) == custom_bin.resolve()

    # 2. Ignores path traversal in Info.plist and falls back to macos_launcher
    custom_bin.unlink()
    launcher_bin = macos / "macos_launcher"
    launcher_bin.write_text("", encoding="utf-8")
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump({"CFBundleExecutable": "../../evil"}, handle)
    argv = hook_cli_mod.default_hook_argv("claude_code")
    assert Path(argv[0]) == launcher_bin.resolve()

    # 3. Falls back to sys.executable when no sibling exists
    launcher_bin.unlink()
    (contents / "Info.plist").unlink()
    argv = hook_cli_mod.default_hook_argv("claude_code")
    assert Path(argv[0]) == py_bin.resolve()


def test_default_hook_command_windows_quotes_path_without_spaces(monkeypatch):
    import token_plan_monitor.agent.hook_cli as hook_cli_mod

    raw_exe = r"C:\TpmNoSpaceTools\TokenPlanMonitor\TokenPlanMonitor.exe"
    expected_exe = str(Path(raw_exe).resolve()) if os.name == "nt" else raw_exe
    assert " " not in expected_exe
    monkeypatch.setattr(hook_cli_mod, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", raw_exe)

    cmd = hook_cli_mod.default_hook_command("claude_code")
    assert cmd.startswith(f'"{expected_exe}" ')
    assert "'" not in cmd
    assert "agent-hook --agent claude_code" in cmd


def test_hook_install_rejects_unsafe_ancestor_before_advisory_lock(tmp_path, monkeypatch):
    import token_plan_monitor.agent.hook_install as hook_install_mod
    from token_plan_monitor.core.claude_code import ClaudeConfigError

    lock_called = False

    @contextmanager
    def _fail_if_locked(*args, **kwargs):
        nonlocal lock_called
        lock_called = True
        yield

    monkeypatch.setattr(hook_install_mod, "advisory_lock", _fail_if_locked)

    unsafe_ancestor = tmp_path / "unsafe_root"
    target = unsafe_ancestor / "nested" / "deep" / "settings.json"
    monkeypatch.setattr(
        hook_install_mod,
        "is_unsafe_path",
        lambda p: Path(p) == unsafe_ancestor,
    )

    for fn in (
        lambda: hook_install_mod.apply_claude_hook_install(target, "tpm agent-hook"),
        lambda: hook_install_mod.remove_claude_hook_install(target),
        lambda: hook_install_mod.apply_antigravity_hook_install(target, "tpm agent-hook"),
        lambda: hook_install_mod.remove_antigravity_hook_install(target),
    ):
        with pytest.raises(ClaudeConfigError):
            fn()
        assert lock_called is False


def test_hook_install_passes_lock_dir_and_fail_closed_when_supported(tmp_path, monkeypatch):
    import token_plan_monitor.agent.hook_install as hook_install_mod
    import token_plan_monitor.core.paths as paths_mod

    recorded: list[tuple[Path, dict]] = []

    @contextmanager
    def _fake_lock(path: Path, *, lock_dir: Path | None = None, fail_closed: bool = False):
        recorded.append((path, {"lock_dir": lock_dir, "fail_closed": fail_closed}))
        yield

    monkeypatch.setattr(hook_install_mod, "advisory_lock", _fake_lock)
    monkeypatch.setattr(paths_mod, "data_directory", lambda: tmp_path / "appdata")

    settings_path = tmp_path / "claude" / "settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    hook_install_mod.apply_claude_hook_install(settings_path, "tpm agent-hook", clock=lambda: 100.0)

    assert len(recorded) == 1
    assert recorded[0][0] == settings_path
    assert recorded[0][1]["lock_dir"] == tmp_path / "appdata" / "locks"
    assert recorded[0][1]["fail_closed"] is True


def test_configure_logging_falls_back_on_readonly_portable_dir_and_rotates_fatal_log(
    tmp_path, monkeypatch
):
    import token_plan_monitor.__main__ as main_mod
    import token_plan_monitor.core.paths as paths_mod

    ro_dir = tmp_path / "readonly_logs"
    local_app = tmp_path / "localappdata"
    monkeypatch.setattr(paths_mod, "log_directory", lambda: ro_dir)
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    monkeypatch.setattr(sys, "platform", "win32")

    orig_mkdir = Path.mkdir

    def _guarded_mkdir(self, *args, **kwargs):
        if self == ro_dir:
            raise PermissionError("read-only portable directory")
        return orig_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", _guarded_mkdir)

    fallback_dir = local_app / "TokenPlanMonitor" / "logs"
    fallback_dir.mkdir(parents=True, exist_ok=True)
    fatal_log = fallback_dir / "fatal.log"
    fatal_log.write_bytes(b"x" * 600_000)

    root_logger = logging.getLogger()
    prev_handlers = list(root_logger.handlers)
    prev_level = root_logger.level
    try:
        main_mod.configure_logging()
        assert (fallback_dir / "app.log").is_file()
        assert (fallback_dir / "fatal.log.1").is_file()
        assert fatal_log.stat().st_size < 512_000
    finally:
        if main_mod._FATAL_LOG_HANDLE is not None:
            main_mod._release_previous_fatal_handle(main_mod._FATAL_LOG_HANDLE)
            main_mod._FATAL_LOG_HANDLE = None
        for h in list(root_logger.handlers):
            if h not in prev_handlers:
                root_logger.removeHandler(h)
                h.close()
        root_logger.handlers[:] = prev_handlers
        root_logger.setLevel(prev_level)


def test_configure_logging_enables_faulthandler_on_macos(tmp_path, monkeypatch):
    import faulthandler

    import token_plan_monitor.__main__ as main_mod
    import token_plan_monitor.core.paths as paths_mod

    mac_logs = tmp_path / "mac_logs"
    monkeypatch.setattr(paths_mod, "log_directory", lambda: mac_logs)
    monkeypatch.setattr(sys, "platform", "darwin")

    enabled_files: list[Path] = []
    orig_enable = faulthandler.enable

    def _spy_enable(file=None, all_threads=True):
        if file is not None and hasattr(file, "name"):
            enabled_files.append(Path(file.name))
        return orig_enable(file=file, all_threads=all_threads)

    monkeypatch.setattr(faulthandler, "enable", _spy_enable)

    root_logger = logging.getLogger()
    prev_handlers = list(root_logger.handlers)
    prev_level = root_logger.level
    try:
        main_mod.configure_logging()
        assert any(p == mac_logs / "fatal.log" for p in enabled_files)
    finally:
        if main_mod._FATAL_LOG_HANDLE is not None:
            main_mod._release_previous_fatal_handle(main_mod._FATAL_LOG_HANDLE)
            main_mod._FATAL_LOG_HANDLE = None
        for h in list(root_logger.handlers):
            if h not in prev_handlers:
                root_logger.removeHandler(h)
                h.close()
        root_logger.handlers[:] = prev_handlers
        root_logger.setLevel(prev_level)


def test_main_logs_early_and_shows_native_dialog_on_frozen_startup_error(tmp_path, monkeypatch):
    import ctypes
    import subprocess

    import token_plan_monitor.__main__ as main_mod

    logged_events: list[str] = []
    monkeypatch.setattr(main_mod, "configure_logging", lambda: logged_events.append("configured"))
    monkeypatch.setattr(sys, "argv", ["TokenPlanMonitor.exe"])
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    # Simulate UI import failure before SingleInstance
    broken_ui = types.ModuleType("token_plan_monitor.ui_tk.ui")
    monkeypatch.setitem(sys.modules, "token_plan_monitor.ui_tk.ui", broken_ui)

    # Windows MessageBoxW check
    msgbox_calls: list[tuple] = []

    class _FakeFunc:
        def __call__(self, *args):
            msgbox_calls.append(args)
            return 1

    class _FakeUser32:
        MessageBoxW = _FakeFunc()

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(main_mod, "_enable_dpi_awareness", lambda: None)
    import token_plan_monitor.core.instance as instance_mod
    monkeypatch.setattr(
        instance_mod,
        "SingleInstance",
        lambda *_a, **_kw: types.SimpleNamespace(acquire=lambda: True, release=lambda: None),
    )
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **kw: _FakeUser32(), raising=False)

    with pytest.raises(ImportError):
        main_mod.main()

    assert logged_events == ["configured"]
    assert len(msgbox_calls) == 1
    assert "ImportError" in msgbox_calls[0][1]

    # macOS osascript check
    osa_calls: list[list[str]] = []
    broken_mac_ui = types.ModuleType("token_plan_monitor.macos.ui")
    monkeypatch.setitem(sys.modules, "token_plan_monitor.macos.ui", broken_mac_ui)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: osa_calls.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0),
    )

    with pytest.raises(ImportError):
        main_mod.main()

    assert len(osa_calls) == 1
    assert osa_calls[0][0] == "osascript"
    assert "ImportError" in osa_calls[0][3]
