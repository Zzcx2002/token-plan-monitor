"""Unified package-external launcher for Windows (PyInstaller) and macOS (py2app)."""
from __future__ import annotations

import sys


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "agent-hook":
        try:
            from token_plan_monitor.agent.hook_cli import try_dispatch_cli_hook

            code = try_dispatch_cli_hook(sys.argv[1:])
        except Exception:
            raise SystemExit(0) from None
        if code is not None:
            raise SystemExit(code)
    from token_plan_monitor.__main__ import main as app_main

    app_main()


if __name__ == "__main__":
    main()
