import sys


def _is_antigravity(argv: list[str]) -> bool:
    for idx, arg in enumerate(argv):
        if arg == "--agent" and idx + 1 < len(argv):
            return argv[idx + 1].strip().lower() == "antigravity"
        if arg.startswith("--agent="):
            return arg.split("=", 1)[1].strip().lower() == "antigravity"
    return False


def _dispatch_agent_hook(argv: list[str]) -> int:
    """Dispatch agent-hook before importing __main__, keyring, or providers."""
    completed = False
    try:
        from token_plan_monitor.agent.hook_cli import handle_hook_cli

        code = handle_hook_cli(argv)
        completed = True
        return code
    except Exception:
        return 0
    finally:
        if not completed and _is_antigravity(argv) and sys.stdout is not None:
            try:
                sys.stdout.write("{}\n")
                sys.stdout.flush()
            except (OSError, AttributeError):
                pass


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "agent-hook":
        raise SystemExit(_dispatch_agent_hook(sys.argv[2:]))
    from token_plan_monitor.__main__ import main

    main()
