import sys


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "agent-hook":
        from token_plan_monitor.agent.hook_cli import try_dispatch_cli_hook

        argv = sys.argv[2:]
        try:
            code = try_dispatch_cli_hook(sys.argv[1:])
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
            raise SystemExit(0)
        if code is not None:
            raise SystemExit(code)
    from token_plan_monitor.__main__ import main as app_main

    app_main()


if __name__ == "__main__":
    main()
