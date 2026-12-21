"""Cross-platform application runtime coordinating monitors and shared UI state."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from .agent.monitor import AgentActivityMonitor
from .core.agent_log_common import MtimeDirCache
from .core.claude_controller import ClaudeHookupState
from .core.codex_controller import CodexHookupState
from .core.hookup_state import AgentHookupState
from .core.model_catalog import fetch_model_ids
from .core.monitor import UsageMonitor
from .core.orca_discovery import OrcaDiscoveryCache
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
        fetch_model_ids_fn: Callable[..., tuple[str, ...]] | None = None,
        fetch_openai_model_ids_fn: Callable[..., tuple[str, ...]] | None = None,
    ) -> None:
        self.storage = storage
        shared_dir_cache = MtimeDirCache()
        shared_orca_discovery = OrcaDiscoveryCache()
        self.monitor = (
            monitor
            if monitor is not None
            else UsageMonitor(
                storage,
                orca_discovery=shared_orca_discovery,
                dir_cache=shared_dir_cache,
            )
        )
        if on_state is not None:
            self.monitor.on_state = on_state
        if on_multi_state is not None:
            self.monitor.on_multi_state = on_multi_state
        if on_quota_alert is not None and getattr(self.monitor, "notifier", None) is None:
            self.monitor.notifier = on_quota_alert

        self.session_started_at: datetime = datetime.now(UTC)
        self.metered_monitor = (
            metered_monitor
            if metered_monitor is not None
            else MeteredMonitor(
                storage,
                on_state=on_metered,
                on_alert=on_metered_alert,
                dir_cache=shared_dir_cache,
                orca_discovery=shared_orca_discovery,
                session_started_at=self.session_started_at,
            )
        )
        if metered_monitor is not None:
            if on_metered is not None:
                self.metered_monitor.on_state = on_metered
            if on_metered_alert is not None and getattr(self.metered_monitor, "on_alert", None) is None:
                self.metered_monitor.on_alert = on_metered_alert

        self.agent_monitor = (
            agent_monitor
            if agent_monitor is not None
            else AgentActivityMonitor(
                storage,
                on_notify=on_agent_notify,
                dir_cache=shared_dir_cache,
                orca_discovery=shared_orca_discovery,
            )
        )
        if self.agent_monitor is not None:
            self.bind_agent_callbacks(on_agent, on_agent_notify)
        self.claude_state = ClaudeHookupState(
            storage,
            fetch_model_ids_fn=fetch_model_ids_fn or fetch_model_ids,
        )
        self.codex_state = CodexHookupState(
            storage,
            fetch_model_ids_fn=fetch_openai_model_ids_fn,
        )
        self.hookup_states: dict[str, Any] = {
            "claude": self.claude_state,
            "codex": self.codex_state,
            "hermes": AgentHookupState(
                storage,
                "hermes",
                fetch_model_ids_fn=fetch_openai_model_ids_fn,
                fetch_anthropic_model_ids_fn=fetch_model_ids_fn or fetch_model_ids,
            ),
            "openclaw": AgentHookupState(
                storage,
                "openclaw",
                fetch_model_ids_fn=fetch_openai_model_ids_fn,
                fetch_anthropic_model_ids_fn=fetch_model_ids_fn or fetch_model_ids,
            ),
        }
        self.view_mode: str = "plan"
        self.metered_expanded_accounts: set[str] = set()
        self.collapsed_agent_groups: set[str] = set()

    def bind_agent_callbacks(
        self,
        on_agent: Callable[[Any], None] | None,
        on_notify: Callable[[Any], None] | None = None,
    ) -> None:
        """Bind agent snapshot/notify callbacks while preserving live-boost wiring."""
        if self.agent_monitor is None:
            return

        def _handle_agent_snapshot(snapshot: Any) -> None:
            boost = getattr(self.metered_monitor, "set_live_boost", None)
            if callable(boost):
                boost(bool(getattr(snapshot, "has_live_activity", False)))
            if on_agent is not None:
                on_agent(snapshot)

        self.agent_monitor.on_snapshot = _handle_agent_snapshot
        if on_notify is not None:
            self.agent_monitor.on_notify = on_notify

    def reset_token_session(self) -> datetime:
        """Reset the in-memory token statistics session start timestamp."""
        self.session_started_at = datetime.now(UTC)
        setter = getattr(self.metered_monitor, "set_session_started_at", None)
        if callable(setter):
            setter(self.session_started_at)
        return self.session_started_at

    def start_all(self) -> None:
        self.monitor.start()
        if self.agent_monitor is not None:
            self.agent_monitor.start()
        if self.metered_monitor is not None:
            try:
                self.metered_monitor.start(async_hydrate=True)
            except TypeError:
                self.metered_monitor.start()

    def stop_all(self) -> None:
        seen_states: set[int] = set()
        for state_obj in (self.claude_state, self.codex_state, *self.hookup_states.values()):
            if id(state_obj) in seen_states:
                continue
            seen_states.add(id(state_obj))
            state_obj.clear_secrets()
        self.monitor.on_state = None
        if hasattr(self.monitor, "on_multi_state"):
            self.monitor.on_multi_state = None
        self.monitor.notifier = None
        if self.agent_monitor is not None:
            self.agent_monitor.on_snapshot = None
            self.agent_monitor.on_notify = None
        if self.metered_monitor is not None:
            self.metered_monitor.on_state = None
            self.metered_monitor.on_alert = None
        monitors = [m for m in (self.monitor, self.agent_monitor, self.metered_monitor) if m is not None]
        for monitor in monitors:
            try:
                monitor.stop(timeout=0.0)
            except TypeError:
                pass
        for monitor in monitors:
            monitor.stop()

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
        if target_id is None and self.view_mode == "metered" and self.metered_monitor is not None:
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

    def prune_collapsed_agent_groups(self, active_group_keys: Iterable[str]) -> None:
        """Drop collapsed group keys that are no longer present in active groups."""
        self.collapsed_agent_groups.intersection_update(active_group_keys)
