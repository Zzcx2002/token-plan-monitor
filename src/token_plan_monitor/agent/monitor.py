"""Background local AI agent activity monitor thread.

Polls local ``agent-state/`` mtime every 0.5s for near-instant hook updates and
samples OS processes adaptively every 1.5-2.5s. Completely isolated from the
network quota refresh loop in ``monitor.py``.
"""
from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import MtimeDirCache
from ..core.orca_discovery import OrcaDiscoveryCache
from .activity import merge_agent_signals
from .detector import (
    ProcessActivityTracker,
    ProcessSample,
    candidate_exes_for,
    candidate_markers_for,
    sample_processes,
)
from .hooks import (
    HOOK_ALIVE_PID_MAX_TTL_SECONDS,
    HOOK_COMPLETED_TTL_SECONDS,
    HOOK_STANDBY_WAITING_TTL_SECONDS,
    agent_state_dir,
    clear_hook_parse_cache,
    hook_ttl_for_phase,
    read_hook_sessions,
)
from .log_watcher import AgentLogWatcher
from .models import (
    AgentActivitySnapshot,
    AgentNotificationEvent,
    AgentPreferences,
)
from .notifications import evaluate_agent_notifications

logger = logging.getLogger(__name__)


def _elapsed_seconds_safe(last: datetime | None, now: datetime) -> float:
    """Return elapsed seconds since ``last``, treating backward clock jumps as expired."""
    if last is None:
        return float("inf")
    delta = (now - last).total_seconds()
    return float("inf") if delta < 0 else delta


def _filter_live_hook_sessions(
    sessions: list[Any],
    now: datetime,
    *,
    alive_pids: set[int] | None = None,
) -> list[Any]:
    """Expire cached hook sessions promptly in-memory between full directory reads."""
    if not sessions:
        return []
    now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    live: list[Any] = []
    for sess in sessions:
        pid = getattr(sess, "pid", None)
        is_pid_alive = (
            alive_pids is not None
            and isinstance(pid, int)
            and pid > 0
            and pid in alive_pids
        )
        age = (now_utc - sess.updated_at).total_seconds()
        if age < -5.0:
            continue
        if sess.phase == "completed" and is_pid_alive:
            if age <= HOOK_COMPLETED_TTL_SECONDS:
                live.append(sess)
            elif age <= HOOK_STANDBY_WAITING_TTL_SECONDS:
                live.append(replace(sess, phase="waiting", detail="等待输入", started_at=None))
            continue
        if sess.phase == "waiting":
            if alive_pids is not None and isinstance(pid, int) and pid > 0 and pid not in alive_pids:
                continue
            if age <= HOOK_STANDBY_WAITING_TTL_SECONDS:
                live.append(sess)
            continue
        ttl = (
            HOOK_ALIVE_PID_MAX_TTL_SECONDS
            if is_pid_alive and sess.phase in ("running", "waiting_approval")
            else hook_ttl_for_phase(sess.phase)
        )
        if age <= ttl:
            live.append(sess)
    return live


def _dir_signature(state_dir: Path) -> tuple[int, tuple[tuple[str, int, int], ...]]:
    """Fast stat-based change signature for ``agent-state/`` (zero file reads)."""
    try:
        dir_mtime = state_dir.stat().st_mtime_ns
        items: list[tuple[str, int, int]] = []
        for entry in state_dir.iterdir():
            if entry.suffix == ".json" and not entry.name.startswith("."):
                try:
                    st = entry.stat()
                    items.append((entry.name, st.st_mtime_ns, st.st_size))
                except OSError:
                    continue
        items.sort()
        return dir_mtime, tuple(items)
    except OSError:
        return 0, ()


class AgentActivityMonitor:
    """Watches local hooks + processes and publishes ``AgentActivitySnapshot`` updates."""

    HOOK_TICK_SECONDS = 0.25
    HOOK_IDLE_TICK_SECONDS = 1.0
    PROCESS_IDLE_SECONDS = 2.5
    PROCESS_MACOS_IDLE_SECONDS = 4.5
    PROCESS_ACTIVE_SECONDS = 1.5
    LOG_IDLE_SECONDS = 2.5
    LOG_ACTIVE_SECONDS = 0.75

    def __init__(
        self,
        storage: Any,
        *,
        on_snapshot: Callable[[AgentActivitySnapshot], None] | None = None,
        on_notify: Callable[[AgentNotificationEvent], None] | None = None,
        clock: Callable[[], datetime] | None = None,
        process_sampler: Callable[[], Iterable[ProcessSample]] | None = None,
        state_dir: Path | None = None,
        log_watcher: AgentLogWatcher | None = None,
        dir_cache: MtimeDirCache | None = None,
        orca_discovery: OrcaDiscoveryCache | None = None,
    ) -> None:
        self.storage = storage
        self.on_snapshot = on_snapshot
        self.on_notify = on_notify
        self.clock = clock or (lambda: datetime.now(UTC))
        self.process_sampler = process_sampler or sample_processes
        self.state_dir = state_dir or agent_state_dir(getattr(storage, "data_dir", None))
        if log_watcher is not None:
            self.log_watcher: AgentLogWatcher | None = log_watcher
        elif process_sampler is None:
            self.log_watcher = AgentLogWatcher(
                dir_cache=dir_cache,
                orca_discovery=orca_discovery,
            )
        else:
            self.log_watcher = None

        self._lock = threading.RLock()
        self._publish_lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self._prefs = AgentPreferences()
        self._snapshot = AgentActivitySnapshot()
        self._snapshot_seq = 0
        self._tracker = ProcessActivityTracker()
        self._cooldowns: dict[tuple[str, ...], datetime] = {}
        self._last_process_at: datetime | None = None
        self._last_proc_sessions: list[Any] = []
        self._last_alive_pids: set[int] | None = None
        self._last_alive_pids_sampled_at: datetime | None = None
        self._last_log_at: datetime | None = None
        self._last_log_sessions: list[Any] = []
        self._last_hook_sessions: list[Any] = []
        self._last_hook_read_at: datetime | None = None
        self._last_dir_sig: tuple | None = None
        self._published_once = False
        self._prefs_gen = 0

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._wake.clear()
            try:
                self._prefs = self.storage.load_agent_preferences()
            except Exception:
                logger.exception("Could not load agent preferences; using defaults")
                self._prefs = AgentPreferences()
            self._snapshot = AgentActivitySnapshot()
            self._snapshot_seq += 1
            self._published_once = False
            self._thread = threading.Thread(
                target=self._run,
                name="agent-activity-monitor",
                daemon=True,
            )
            self._thread.start()
        self._wake.set()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = None
            self._stop.clear()
            self._wake.clear()
            self._cooldowns.clear()
            self._tracker = ProcessActivityTracker()
            self._last_process_at = None
            self._last_proc_sessions = []
            self._last_alive_pids = None
            self._last_alive_pids_sampled_at = None
            self._last_log_at = None
            self._last_log_sessions = []
            self._last_hook_sessions = []
            self._last_hook_read_at = None
            self._last_dir_sig = None
            self._published_once = False
        clear_hook_parse_cache()

    def get_snapshot(self) -> AgentActivitySnapshot:
        with self._lock:
            return self._snapshot

    def get_preferences(self) -> AgentPreferences:
        with self._lock:
            return self._prefs

    def update_preferences(self, prefs: AgentPreferences) -> None:
        snapshot_to_publish: AgentActivitySnapshot | None = None
        publish_seq = 0
        with self._lock:
            self._prefs = prefs
            self._prefs_gen += 1
            self._last_process_at = None
            self._last_alive_pids = None
            self._last_alive_pids_sampled_at = None
            self._last_log_at = None
            self._last_hook_read_at = None
            self._last_dir_sig = None
            if not prefs.enabled:
                self._snapshot = AgentActivitySnapshot(sessions=(), observed_at=self.clock())
                self._snapshot_seq += 1
                snapshot_to_publish = self._snapshot
                publish_seq = self._snapshot_seq
        if not prefs.enabled:
            clear_hook_parse_cache()
        self._wake.set()
        if snapshot_to_publish is not None:
            self._publish(snapshot_to_publish, [], publish_seq)

    def poll_once(self) -> AgentActivitySnapshot:
        """Execute one deterministic poll cycle (useful for tests and initial seeding)."""
        now = self.clock()
        with self._lock:
            prefs = self._prefs
            prefs_gen = self._prefs_gen
            previous = self._snapshot
            last_proc_at = self._last_process_at
            last_log_at = self._last_log_at
            last_sig = self._last_dir_sig
            last_hook_read_at = self._last_hook_read_at

        if not prefs.enabled:
            clear_hook_parse_cache()
            empty = AgentActivitySnapshot(sessions=(), observed_at=now)
            with self._lock:
                if self._prefs_gen != prefs_gen:
                    return self._snapshot
                changed = (not self._published_once) or empty.structural_key() != self._snapshot.structural_key()
                self._snapshot = empty
                self._snapshot_seq += 1
                publish_seq = self._snapshot_seq
                self._published_once = True
            if changed:
                self._publish(empty, [], publish_seq)
            return empty

        if previous.has_live_activity:
            process_interval = self.PROCESS_ACTIVE_SECONDS
        elif sys.platform == "darwin":
            process_interval = self.PROCESS_MACOS_IDLE_SECONDS
        else:
            process_interval = self.PROCESS_IDLE_SECONDS
        need_process = _elapsed_seconds_safe(last_proc_at, now) >= process_interval

        if need_process:
            sampled_at = self.clock()
            raw_samples = (
                sample_processes(
                    candidate_exes=candidate_exes_for(prefs),
                    cmdline_markers=candidate_markers_for(prefs),
                )
                if self.process_sampler is sample_processes
                else self.process_sampler()
            )
            if raw_samples is None:
                # Transient sampler error: keep cached process sessions and skip dead-PID pruning.
                with self._lock:
                    proc_sessions = list(self._last_proc_sessions)
                    self._last_process_at = now
                alive_pids = None
                alive_pids_sampled_at = None
            else:
                samples = list(raw_samples)
                proc_sessions, alive_pids = self._tracker.evaluate(samples, prefs, now)
                with self._lock:
                    self._last_process_at = now
                    self._last_proc_sessions = list(proc_sessions)
                    self._last_alive_pids = alive_pids
                    self._last_alive_pids_sampled_at = sampled_at
                alive_pids_sampled_at = sampled_at
        else:
            with self._lock:
                proc_sessions = list(self._last_proc_sessions)
                alive_pids = self._last_alive_pids
                alive_pids_sampled_at = self._last_alive_pids_sampled_at

        current_sig = _dir_signature(self.state_dir)
        hook_changed = current_sig != last_sig
        need_hook_read = (
            hook_changed
            or need_process
            or _elapsed_seconds_safe(last_hook_read_at, now) >= 2.0
        )
        if need_hook_read:
            hook_sessions = read_hook_sessions(
                self.state_dir,
                alive_pids,
                now,
                alive_pids_sampled_at=alive_pids_sampled_at,
            )
            with self._lock:
                self._last_dir_sig = current_sig
                self._last_hook_sessions = list(hook_sessions)
                self._last_hook_read_at = now
            hook_expired = False
        else:
            with self._lock:
                cached_hooks = list(self._last_hook_sessions)
            hook_sessions = _filter_live_hook_sessions(cached_hooks, now, alive_pids=alive_pids)
            hook_expired = len(hook_sessions) != len(cached_hooks)

        log_interval = (
            self.LOG_ACTIVE_SECONDS if previous.has_live_activity else self.LOG_IDLE_SECONDS
        )
        need_log = (
            self.log_watcher is not None
            and _elapsed_seconds_safe(last_log_at, now) >= log_interval
        )
        if need_log and self.log_watcher is not None:
            try:
                log_sessions = self.log_watcher.poll(prefs, now, alive_pids=alive_pids)
            except TypeError:
                log_sessions = self.log_watcher.poll(prefs, now)
            with self._lock:
                self._last_log_sessions = list(log_sessions)
                self._last_log_at = now
        elif self.log_watcher is not None:
            with self._lock:
                log_sessions = list(self._last_log_sessions)
        else:
            log_sessions = []

        if (
            not need_process
            and not need_hook_read
            and not need_log
            and not hook_expired
            and self._published_once
            and not any(s.phase == "completed" for s in previous.sessions)
        ):
            return previous

        merged = merge_agent_signals(
            hook_sessions,
            proc_sessions,
            prefs,
            previous,
            now,
            log_sessions=log_sessions,
        )

        with self._lock:
            if self._prefs_gen != prefs_gen or not self._prefs.enabled:
                return self._snapshot
            if self._published_once:
                events, next_cooldowns = evaluate_agent_notifications(
                    self._snapshot,
                    merged,
                    prefs,
                    self._cooldowns,
                    now,
                )
            else:
                events, next_cooldowns = [], dict(self._cooldowns)
            self._cooldowns = next_cooldowns
            changed = (
                not self._published_once
                or merged.structural_key() != self._snapshot.structural_key()
            )
            self._snapshot = merged
            self._snapshot_seq += 1
            publish_seq = self._snapshot_seq
            self._published_once = True

        if changed or events:
            self._publish(merged, events, publish_seq)
        return merged

    def _publish(
        self,
        snapshot: AgentActivitySnapshot,
        events: list[AgentNotificationEvent],
        seq: int,
    ) -> None:
        with self._publish_lock:
            with self._lock:
                if seq != self._snapshot_seq:
                    return
                on_snapshot = self.on_snapshot
                on_notify = self.on_notify
            if on_snapshot is not None:
                try:
                    on_snapshot(snapshot)
                except Exception:
                    logger.exception("Agent snapshot callback failed")
        if on_notify is not None and events:
            with self._lock:
                if seq != self._snapshot_seq or not self._prefs.enabled:
                    return
            for event in events:
                try:
                    on_notify(event)
                except Exception:
                    logger.exception("Agent notification callback failed")

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self.poll_once()
            except Exception:
                logger.exception("Unexpected agent monitor error")
            if self._stop.is_set():
                break
            with self._lock:
                enabled = self._prefs.enabled
                active = self._snapshot.has_live_activity
            wait_s = (
                (self.HOOK_TICK_SECONDS if active else self.HOOK_IDLE_TICK_SECONDS)
                if enabled
                else None
            )
            self._wake.wait(wait_s)
