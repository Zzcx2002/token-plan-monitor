"""Tests for __main__.py fast agent-hook dispatch and logging/self-check guards."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import token_plan_monitor.__main__ as main_mod


def test_antigravity_fast_dispatch_emits_ok_json_on_import_error(monkeypatch, capsys):
    import builtins

    orig_import = builtins.__import__

    def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name.endswith("hook_cli") or "hook_cli" in str(fromlist):
            raise RuntimeError("simulated hook_cli failure")
        return orig_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _guarded_import)
    rc = main_mod._dispatch_agent_hook_fast(["--agent", "antigravity"])
    assert rc == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out.strip()) == {}


def test_subprocess_agent_hook_antigravity_skips_heavy_imports_and_prints_json(tmp_path):
    env = dict(os.environ)
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    # Verify both `{}` stdout on invalid args/stdin AND that heavy modules are not imported.
    code = (
        "import runpy, sys; "
        "sys.argv = ['token_plan_monitor', 'agent-hook', '--agent', 'antigravity', '--pid', 'notanint', '--data-dir', "
        + repr(str(tmp_path))
        + "]; "
        "rc = 0\n"
        "try:\n"
        "    runpy.run_module('token_plan_monitor', run_name='__main__')\n"
        "except SystemExit as exc:\n"
        "    rc = exc.code if isinstance(exc.code, int) else 0\n"
        "assert rc == 0\n"
        "assert 'token_plan_monitor.core.storage' not in sys.modules\n"
        "assert 'keyring' not in sys.modules\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        input=b"{broken json",
        capture_output=True,
        env=env,
        timeout=10,
    )
    assert proc.returncode == 0
    assert json.loads(proc.stdout.decode("utf-8").strip()) == {}


def test_subprocess_module_agent_hook_antigravity_always_prints_empty_json(tmp_path):
    env = dict(os.environ)
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "token_plan_monitor",
            "agent-hook",
            "--agent",
            "antigravity",
            "--data-dir",
            str(tmp_path),
        ],
        input=b'{"hookEventName":"PreToolUse","conversationId":"cli-test-1","toolCall":{"name":"Bash"}}',
        capture_output=True,
        env=env,
        timeout=10,
    )
    assert proc.returncode == 0
    assert json.loads(proc.stdout.decode("utf-8").strip()) == {}
    state_files = list((tmp_path / "agent-state").glob("antigravity__*.json"))
    assert len(state_files) == 1


def test_subprocess_windows_launcher_agent_hook_antigravity(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    launcher = repo_root / "scripts" / "windows_launcher.py"
    env = dict(os.environ)
    src_root = str(repo_root / "src")
    env["PYTHONPATH"] = src_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        [
            sys.executable,
            str(launcher),
            "agent-hook",
            "--agent",
            "antigravity",
            "--data-dir",
            str(tmp_path),
        ],
        input=b'{"hookEventName":"PreToolUse","conversationId":"launcher-test-1","toolCall":{"name":"Bash"}}',
        capture_output=True,
        env=env,
        timeout=10,
    )
    assert proc.returncode == 0
    assert json.loads(proc.stdout.decode("utf-8").strip()) == {}
    state_files = list((tmp_path / "agent-state").glob("antigravity__*.json"))
    assert len(state_files) == 1


def test_configure_logging_rotates_oversized_fatal_log(monkeypatch, tmp_path):
    import faulthandler
    import logging
    import threading

    import token_plan_monitor.core.paths as paths_mod

    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    fatal_log = log_dir / "fatal.log"
    fatal_log.write_bytes(b"x" * 520_000)

    root_logger = logging.getLogger()
    orig_handlers = list(root_logger.handlers)
    orig_level = root_logger.level
    orig_excepthook = sys.excepthook
    orig_thread_excepthook = threading.excepthook

    monkeypatch.setattr(paths_mod, "log_directory", lambda: log_dir)
    monkeypatch.setattr(main_mod.sys, "platform", "win32")
    monkeypatch.setattr(faulthandler, "enable", lambda **_kw: None)
    monkeypatch.setattr(main_mod, "_redirect_native_stderr", lambda _h: None)

    main_mod.configure_logging()
    try:
        assert (log_dir / "fatal.log.1").is_file()
        assert (log_dir / "fatal.log.1").stat().st_size == 520_000
        assert fatal_log.stat().st_size < 1024
    finally:
        sys.excepthook = orig_excepthook
        threading.excepthook = orig_thread_excepthook
        if main_mod._FATAL_LOG_HANDLE is not None:
            main_mod._FATAL_LOG_HANDLE.close()
            main_mod._FATAL_LOG_HANDLE = None
        for h in list(root_logger.handlers):
            if h not in orig_handlers:
                h.close()
                root_logger.removeHandler(h)
        for h in orig_handlers:
            if h not in root_logger.handlers:
                root_logger.addHandler(h)
        root_logger.setLevel(orig_level)
