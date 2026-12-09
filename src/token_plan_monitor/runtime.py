"""Cross-platform application runtime coordinating monitors and shared UI state."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .agent.monitor import AgentActivityMonitor
from .core.claude_controller import ClaudeHookupState
from .core.model_catalog import fetch_model_ids
from .core.monitor import UsageMonitor
from .core.storage import Storage
from .metered.monitor import MeteredMonitor


class AppRuntime:
    """Own background monitors, shared view-mode state, and Claude hookup state."""

    def __init__(
        self,
        storage: Storage,
        *,
        monitor: UsageMonitor | None = None,
        agent_monitor: AgentActivityMonitor | None = None,
        metered_monitor: MeteredMonitor | None = None,
        on_state: Callable[[Any], None] | None = None,
        on_multi_state: Callable[[Any], None] | None = None,
        on_quota_alert: Callable[[Any], None] | None = None,
        on_agent: Callable[[Any], None] | None = None,
        on_agent_notify: Callable[[Any], None] | None = None,
        on_metered: Callable[[Any], None] | None = None,
        on_metered_alert: Callable[[Any], None] | None = None,
        fetch_model_ids_fn: Callable[..., list[str]] | None = None,
    ) -> None:
        self.storage = storage
        self.monitor = monitor if monitor is not None else UsageMonitor(storage)
        if on_state is not None:
            self.monitor.on_state = on_state
        if on_multi_state is not None:
            self.monitor.on_multi_state = on_multi_state
        if on_quota_alert is not None and getattr(self.monitor, "notifier", None) is None:
            self.monitor.notifier = on_quota_alert

        self.agent_monitor = (
            agent_monitor
            if agent_monitor is not None
            else AgentActivityMonitor(storage, on_snapshot=on_agent, on_notify=on_agent_notify)
        )
        self.metered_monitor = (
            metered_monitor
            if metered_monitor is not None
            else MeteredMonitor(storage, on_state=on_metered, on_alert=on_metered_alert)
        )
        self.claude_state = ClaudeHookupState(
            storage,
            fetch_model_ids_fn=fetch_model_ids_fn or fetch_model_ids,
        )
        self.view_mode: str = "plan"
        self.metered_expanded_accounts: set[str] = set()
        self.collapsed_agent_groups: set[str] = set()

    def start_all(self) -> None:
        self.monitor.start()
        if self.agent_monitor is not None:
            self.agent_monitor.start()
        if self.metered_monitor is not None:
            self.metered_monitor.start()

    def stop_all(self) -> None:
        self.claude_state.key_drafts.clear()
        self.claude_state.drafts.clear()
        self.claude_state.pending_writes.clear()
        self.monitor.on_state = None
        if hasattr(self.monitor, "on_multi_state"):
            self.monitor.on_multi_state = None
        self.monitor.notifier = None
        self.monitor.stop()
        if self.agent_monitor is not None:
            self.agent_monitor.on_snapshot = None
            self.agent_monitor.on_notify = None
            self.agent_monitor.stop()
        if self.metered_monitor is not None:
            self.metered_monitor.on_state = None
            self.metered_monitor.on_alert = None
            self.metered_monitor.stop()

    def request_refresh(self, *, state: Any = None, target_id: str | None = None) -> None:
        if target_id is not None:
            self.monitor.request_refresh(target_id)
        elif state is not None:
            if state.status != "unconfigured" and not state.is_refreshing:
                self.monitor.request_refresh()
        else:
            get_multi = getattr(self.monitor, "get_multi_state", None)
            if callable(get_multi):
                multi = get_multi()
                has_configured = any(item.status != "unconfigured" for item in multi.items)
                if has_configured and not multi.is_refreshing:
                    self.monitor.request_refresh()
            else:
                current = self.monitor.get_state()
                if current.status != "unconfigured" and not current.is_refreshing:
                    self.monitor.request_refresh()
        if self.view_mode == "metered" and self.metered_monitor is not None:
            self.metered_monitor.request_refresh()

    def set_view_mode(self, mode: str) -> str:
        self.view_mode = "metered" if mode == "metered" else "plan"
        return self.view_mode

    def toggle_metered_account_expand(self, account_id: str) -> bool:
        if account_id in self.metered_expanded_accounts:
            self.metered_expanded_accounts.discard(account_id)
            return False
        self.metered_expanded_accounts.add(account_id)
        return True

    def toggle_agent_group_collapse(self, group_key: str) -> bool:
        if group_key in self.collapsed_agent_groups:
            self.collapsed_agent_groups.discard(group_key)
            return False
        self.collapsed_agent_groups.add(group_key)
        return True
