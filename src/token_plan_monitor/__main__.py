from __future__ import annotations

import sys


def _dispatch_agent_hook_fast(argv: list[str]) -> int:
    """Fast fail-safe hook dispatch before importing UI, storage, or keyring."""
    try:
        from .agent.hook_cli import try_dispatch_cli_hook

        code = try_dispatch_cli_hook(["agent-hook", *argv])
        return 0 if code is None else code
    except Exception:
        is_agy = any(
            (arg == "--agent" and idx + 1 < len(argv) and argv[idx + 1].strip().lower() == "antigravity")
            or (arg.startswith("--agent=") and arg.split("=", 1)[1].strip().lower() == "antigravity")
            for idx, arg in enumerate(argv)
        )
        if is_agy and sys.stdout is not None:
            try:
                sys.stdout.write("{}\n")
                sys.stdout.flush()
            except (OSError, AttributeError):
                pass
        return 0


if __name__ == "__main__" and len(sys.argv) >= 2 and sys.argv[1] == "agent-hook":
    raise SystemExit(_dispatch_agent_hook_fast(sys.argv[2:]))

SELF_CHECK_REPORT = "self-check-result.txt"
SELF_CHECK_SERVICE = "TokenPlanMonitor.SelfCheck"
_FATAL_LOG_HANDLE = None
_ORIG_STDERR_FD: int | None = None
_ORIG_EXCEPTHOOK = sys.excepthook
_ORIG_THREAD_EXCEPTHOOK = None


def _log_uncaught_exception(exc_type, exc_value, exc_tb) -> None:
    import logging

    logging.getLogger(__name__).critical(
        "Uncaught exception", exc_info=(exc_type, exc_value, exc_tb)
    )
    if sys.stderr is not None and _ORIG_EXCEPTHOOK is not None:
        _ORIG_EXCEPTHOOK(exc_type, exc_value, exc_tb)


def _log_uncaught_thread_exception(args) -> None:
    import logging

    if args.exc_type is None or issubclass(args.exc_type, SystemExit):
        return
    thread_name = args.thread.name if args.thread is not None else "unknown"
    logging.getLogger(__name__).critical(
        "Uncaught thread exception in %s",
        thread_name,
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )
    if sys.stderr is not None and _ORIG_THREAD_EXCEPTHOOK is not None:
        _ORIG_THREAD_EXCEPTHOOK(args)


def _set_win32_std_error_handle() -> None:
    import ctypes
    import ctypes.wintypes as wintypes
    import msvcrt

    osf = msvcrt.get_osfhandle(2)
    if osf not in (0, -1):
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
        kernel32.SetStdHandle.restype = wintypes.BOOL
        kernel32.SetStdHandle(wintypes.DWORD(-12 & 0xFFFFFFFF), osf)


def _redirect_native_stderr(handle) -> None:
    global _ORIG_STDERR_FD
    import os

    if _ORIG_STDERR_FD is None:
        try:
            _ORIG_STDERR_FD = os.dup(2)
        except OSError:
            _ORIG_STDERR_FD = -1
    fd = handle.fileno()
    os.dup2(fd, 2)
    if sys.platform == "win32":
        _set_win32_std_error_handle()
    if sys.stderr is None:
        sys.stderr = handle


def _release_previous_fatal_handle(prev_handle) -> None:
    """Close previous fatal.log handle and reset fd 2 before rotating on Windows."""
    import faulthandler
    import os

    try:
        if faulthandler.is_enabled():
            faulthandler.disable()
    except Exception:
        pass
    if sys.stderr is prev_handle:
        sys.stderr = sys.__stderr__
    if sys.platform in ("win32", "darwin"):
        try:
            if _ORIG_STDERR_FD is not None and _ORIG_STDERR_FD >= 0:
                os.dup2(_ORIG_STDERR_FD, 2)
            else:
                devnull_fd = os.open(os.devnull, os.O_WRONLY)
                try:
                    os.dup2(devnull_fd, 2)
                finally:
                    os.close(devnull_fd)
            if sys.platform == "win32":
                try:
                    _set_win32_std_error_handle()
                except (ImportError, OSError):
                    pass
        except OSError:
            pass
    try:
        prev_handle.close()
    except OSError:
        pass


def _candidate_log_directories():
    import os
    import tempfile
    from pathlib import Path

    from .core.paths import log_directory

    candidates: list[Path] = [log_directory()]
    if sys.platform == "win32":
        local_app_data = (os.environ.get("LOCALAPPDATA") or "").strip()
        if local_app_data:
            candidates.append(Path(local_app_data) / "TokenPlanMonitor" / "logs")
        else:
            candidates.append(Path.home() / "AppData" / "Local" / "TokenPlanMonitor" / "logs")
    candidates.append(Path(tempfile.gettempdir()) / "TokenPlanMonitor" / "logs")
    unique: list[Path] = []
    for candidate in candidates:
        if candidate not in unique:
            unique.append(candidate)
    return unique


def _open_writable_log_dir():
    for candidate in _candidate_log_directories():
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            app_log = candidate / "app.log"
            with app_log.open("a", encoding="utf-8"):
                pass
            return candidate
        except OSError:
            continue
    return None


def configure_logging() -> None:
    global _FATAL_LOG_HANDLE, _ORIG_THREAD_EXCEPTHOOK
    import faulthandler
    import logging
    import threading
    from logging.handlers import RotatingFileHandler

    if _ORIG_THREAD_EXCEPTHOOK is None:
        _ORIG_THREAD_EXCEPTHOOK = threading.excepthook
    log_dir = _open_writable_log_dir()
    if log_dir is not None and sys.platform in ("win32", "darwin"):
        try:
            fatal_log = log_dir / "fatal.log"
            prev_handle = _FATAL_LOG_HANDLE
            if prev_handle is not None:
                _FATAL_LOG_HANDLE = None
                _release_previous_fatal_handle(prev_handle)
            if fatal_log.is_file() and fatal_log.stat().st_size > 512_000:
                fatal_log.replace(log_dir / "fatal.log.1")
            new_handle = fatal_log.open("a", encoding="utf-8", buffering=1)
            faulthandler.enable(file=new_handle, all_threads=True)
            _FATAL_LOG_HANDLE = new_handle
            if sys.platform in ("win32", "darwin") and (getattr(sys, "frozen", False) or sys.stderr is None):
                try:
                    _redirect_native_stderr(new_handle)
                except OSError:
                    pass
        except OSError:
            pass
    handlers: list[logging.Handler] = []
    if log_dir is not None:
        try:
            handlers.append(
                RotatingFileHandler(
                    log_dir / "app.log",
                    maxBytes=512_000,
                    backupCount=2,
                    encoding="utf-8",
                )
            )
        except OSError:
            pass
    if not handlers:
        handlers.append(logging.StreamHandler() if sys.stderr is not None else logging.NullHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )
    sys.excepthook = _log_uncaught_exception
    threading.excepthook = _log_uncaught_thread_exception


def _enable_dpi_awareness() -> None:
    import ctypes
    import ctypes.wintypes as wintypes

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if not user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def _show_already_running() -> None:
    import ctypes
    import ctypes.wintypes as wintypes

    from .core.models import APP_DISPLAY_TITLE

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.MessageBoxW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.UINT,
    ]
    user32.MessageBoxW.restype = ctypes.c_int
    user32.MessageBoxW(
        None,
        "程序已在运行，请从系统托盘打开用量窗口。",
        APP_DISPLAY_TITLE,
        0x00040040,
    )


def _run_windows_self_check() -> int:
    """Deterministic in-exe verification of the frozen bundle.

    The windowed bootloader has no console, so the report is written next to
    the executable instead of stdout. Nothing here starts the tray: the risky
    PyInstaller surfaces (backend imports, bundled resources, portable paths,
    JSON/JSONL storage, and a real Credential Manager round trip) are checked
    directly, and every probe artifact is removed before the build is zipped.
    """
    import traceback
    import uuid
    from datetime import UTC, datetime
    from pathlib import Path

    from .core.paths import data_directory, log_directory, resource_path
    from .core.storage import Storage

    lines: list[str] = []
    report = Path(sys.executable).resolve().parent / SELF_CHECK_REPORT

    def check(label: str) -> None:
        lines.append(f"ok: {label}")

    try:
        if not getattr(sys, "frozen", False):
            raise RuntimeError("self-check must run inside the frozen executable")
        if sys.platform != "win32":
            raise RuntimeError("self-check is Windows-only")

        import sqlite3
        import tkinter  # noqa: F401

        import certifi
        import keyring
        import keyring.backends.Windows as windows_keyring
        import PIL.Image  # noqa: F401
        import pystray._win32  # noqa: F401
        import requests  # noqa: F401

        import token_plan_monitor.agent.monitor  # noqa: F401
        import token_plan_monitor.core.codex_cli  # noqa: F401
        import token_plan_monitor.core.orca_discovery  # noqa: F401
        import token_plan_monitor.core.plan_monitor_helper  # noqa: F401
        import token_plan_monitor.core.plan_presentation  # noqa: F401
        import token_plan_monitor.core.plan_profiles  # noqa: F401
        import token_plan_monitor.metered.card_presentation  # noqa: F401
        import token_plan_monitor.metered.monitor  # noqa: F401
        import token_plan_monitor.metered.proxy  # noqa: F401
        import token_plan_monitor.metered.sqlite_log_reader  # noqa: F401
        import token_plan_monitor.metered.token_stats  # noqa: F401
        import token_plan_monitor.providers.codex  # noqa: F401
        import token_plan_monitor.providers.mimo  # noqa: F401
        import token_plan_monitor.ui_tk.codex_panel  # noqa: F401
        import token_plan_monitor.ui_tk.metered_views  # noqa: F401
        import token_plan_monitor.ui_tk.popup_plans  # noqa: F401
        import token_plan_monitor.ui_tk.quota_card_metered  # noqa: F401
        import token_plan_monitor.ui_tk.quota_card_plans  # noqa: F401
        import token_plan_monitor.ui_tk.token_stats_view  # noqa: F401
        if sqlite3.connect(":memory:").execute("SELECT 1").fetchone() != (1,):
            raise AssertionError("sqlite3 in-memory probe failed")
        check("imports: pystray._win32, keyring Windows backend, tkinter, "
              "Pillow, requests, certifi, sqlite3, multi-plan/metered/agent/orca modules")
        active_backend = keyring.get_keyring()
        if not isinstance(active_backend, windows_keyring.WinVaultKeyring):
            raise AssertionError(
                f"Credential Manager is not active, got {type(active_backend)!r}")

        portable_root = Path(sys.executable).resolve().parent
        data_dir = data_directory()
        logs_dir = log_directory()
        if data_dir != portable_root / "data":
            raise AssertionError(f"unexpected data dir: {data_dir}")
        if logs_dir != portable_root / "logs":
            raise AssertionError(f"unexpected log dir: {logs_dir}")
        check("portable data/log directories resolve next to the executable")

        icon = resource_path("assets", "app.ico")
        if not icon.is_file():
            raise AssertionError(f"missing bundled icon: {icon}")
        for icon_file in ("claude_code.png", "orca.png", "orca_dark.png"):
            brand_probe = resource_path("assets", "brand_icons", icon_file)
            if not brand_probe.is_file():
                raise AssertionError(f"missing bundled brand icon: {brand_probe}")
        if not Path(certifi.where()).is_file():
            raise AssertionError(f"missing CA bundle: {certifi.where()}")
        if windows_keyring.WinVaultKeyring.priority <= 0:
            raise AssertionError("Windows Credential Manager backend is not viable")
        check("bundled icon, brand icons, CA bundle and keyring backend are present")

        configure_logging()
        if not (logs_dir / "app.log").is_file():
            raise AssertionError("log file was not created")
        check("rotating file logging works")

        import json
        import subprocess
        import tempfile

        from .core.history import HistoryEntry
        from .core.models import QuotaWindow

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_data = Path(tmp_dir)
            storage = Storage(data_dir=tmp_data)
            settings = storage.load_settings()
            storage.save_settings(settings)
            if storage.load_settings() != settings:
                raise AssertionError("settings round trip mismatch")
            check("settings JSON round trip in temporary directory")

            entry = HistoryEntry(
                queried_at=datetime.now(UTC),
                account="0" * 12,
                plan_type="token_plan",
                windows=(QuotaWindow(kind="five_hour", used_percent=1.0),),
            )
            storage.append_history(entry, provider=settings.provider)
            history_path = storage.history_path(settings.provider)
            if not history_path.is_file() or not history_path.read_text(
                    encoding="utf-8").strip():
                raise AssertionError(f"history file not written: {history_path}")
            if not storage.load_history(settings.provider):
                raise AssertionError("history round trip returned no rows")
            check(f"history JSONL round trip ({history_path.name})")

            secret = f"self-check-{uuid.uuid4().hex}"
            keyring.set_password(SELF_CHECK_SERVICE, "probe", secret)
            try:
                if keyring.get_password(SELF_CHECK_SERVICE, "probe") != secret:
                    raise AssertionError("credential readback mismatch")
            finally:
                try:
                    keyring.delete_password(SELF_CHECK_SERVICE, "probe")
                except Exception:
                    pass
            if keyring.get_password(SELF_CHECK_SERVICE, "probe") is not None:
                raise AssertionError("credential was not deleted")
            check("Credential Manager write/read/delete round trip")

            hook_proc = subprocess.run(
                [
                    str(Path(sys.executable)),
                    "agent-hook",
                    "--agent",
                    "claude_code",
                    "--data-dir",
                    str(tmp_data),
                    "--marker",
                    "token-plan-monitor",
                ],
                input=b'{"hook_event_name":"PreToolUse","tool_name":"Bash","session_id":"selfcheck-claude"}',
                capture_output=True,
                timeout=15,
            )
            if hook_proc.returncode != 0:
                raise AssertionError(f"frozen agent-hook failed (exit {hook_proc.returncode})")
            state_files = list((tmp_data / "agent-state").glob("claude_code__*.json"))
            if not state_files:
                raise AssertionError("frozen agent-hook did not persist state file")
            check("frozen agent-hook claude_code persisted state file")

            agy_proc = subprocess.run(
                [
                    str(Path(sys.executable)),
                    "agent-hook",
                    "--agent",
                    "antigravity",
                    "--data-dir",
                    str(tmp_data),
                    "--marker",
                    "token-plan-monitor",
                ],
                input=b'{"hookEventName":"PreToolUse","conversationId":"selfcheck-agy","toolCall":{"name":"Bash"}}',
                capture_output=True,
                timeout=15,
            )
            if agy_proc.returncode != 0:
                raise AssertionError(f"frozen antigravity hook failed (exit {agy_proc.returncode})")
            if json.loads(agy_proc.stdout.decode("utf-8").strip()) != {}:
                raise AssertionError(f"frozen antigravity hook stdout was not {{}}: {agy_proc.stdout!r}")
            check("frozen agent-hook antigravity emitted {} JSON")

        lines.append("SELF-CHECK OK")
        report.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 0
    except Exception:  # noqa: BLE001 - the report is the failure channel
        lines.append("SELF-CHECK FAILED")
        lines.append(traceback.format_exc())
        report.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 1


def _show_startup_error(exc: BaseException) -> None:
    """Show a native fallback error dialog in frozen windowed mode."""
    if not getattr(sys, "frozen", False):
        return
    try:
        from .core.models import APP_DISPLAY_TITLE

        title = APP_DISPLAY_TITLE
    except Exception:
        title = "Token Plan 用量监控"
    message = f"应用启动失败：{type(exc).__name__}: {exc}\n\n请查看日志文件获取详细信息。"
    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes as wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.MessageBoxW.argtypes = [
                wintypes.HWND,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                wintypes.UINT,
            ]
            user32.MessageBoxW.restype = ctypes.c_int
            user32.MessageBoxW(None, message, title, 0x00040010)
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            import subprocess

            script = (
                "on run argv\n"
                "display dialog (item 1 of argv) with title (item 2 of argv) "
                'buttons {"OK"} default button "OK" with icon stop\n'
                "end run"
            )
            subprocess.run(
                ["osascript", "-e", script, message, title],
                check=False,
                timeout=10,
                capture_output=True,
            )
        except Exception:
            pass


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "agent-hook":
        raise SystemExit(_dispatch_agent_hook_fast(sys.argv[2:]))
    if sys.platform == "win32" and "--self-check" in sys.argv:
        raise SystemExit(_run_windows_self_check())
    if sys.platform == "darwin" and ("--preview" in sys.argv or "--smoke-test" in sys.argv):
        try:
            from tests.macos_preview import main as preview
        except ModuleNotFoundError as exc:
            raise SystemExit(
                "Offline preview is part of tests.macos_preview and is only available in a source checkout."
            ) from exc
        preview([arg for arg in sys.argv[1:] if arg != "--preview"])
        return
    if sys.platform == "darwin" and "--notify-probe" in sys.argv:
        # Dev entry, same class as --preview: needs a LaunchServices launch
        # (open -W ... --args --notify-probe) for authorization prompts to work.
        from .macos.notify_probe import run as notify_probe
        raise SystemExit(notify_probe())
    if sys.platform not in ("darwin", "win32"):
        raise SystemExit("Only Windows and macOS are supported")

    import logging
    import os

    logger = logging.getLogger(__name__)
    instance = None
    logging_configured = False
    try:
        from . import __version__
        from .core.instance import SingleInstance
        from .core.models import APP_DISPLAY_TITLE
        from .core.storage import Storage

        instance = SingleInstance()
        if not instance.acquire():
            darwin_sig = None
            if sys.platform == "darwin":
                from .macos.window_views import signal_existing_macos
                darwin_sig = signal_existing_macos
            signaled = instance.signal_existing(darwin_signal=darwin_sig)
            instance.release()
            instance = None
            if not signaled:
                if sys.platform == "darwin":
                    from .macos.ui import show_already_running
                else:
                    show_already_running = _show_already_running
                show_already_running()
            return

        configure_logging()
        logging_configured = True
        if sys.platform == "darwin":
            from .macos.ui import MonitorUI
        else:
            from .ui_tk.ui import MonitorUI
            _enable_dpi_awareness()
        mode = "frozen" if getattr(sys, "frozen", False) else "source"
        logger.info(
            "Starting %s v%s (pid=%d, mode=%s)",
            APP_DISPLAY_TITLE,
            __version__,
            os.getpid(),
            mode,
        )
        from .runtime import AppRuntime
        storage = Storage()
        runtime = AppRuntime(storage)
        app = MonitorUI(runtime.monitor, storage, runtime=runtime, instance=instance)
        app.run()
        logger.info("Clean shutdown completed (pid=%d)", os.getpid())
    except Exception as exc:
        if not logging_configured:
            configure_logging()
        logger.exception("Startup failed")
        _show_startup_error(exc)
        raise
    finally:
        if instance is not None:
            instance.release()


if __name__ == "__main__":
    main()
