"""Debounced settings persistence with bounded retry after write failures."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from .models import Settings

logger = logging.getLogger(__name__)

_RETRY_BASE_DELAY_SECONDS = 0.5
_RETRY_MAX_DELAY_SECONDS = 30.0
_RETRY_MAX_SHIFT = 6
_FAILURE_LOG_THROTTLE_SECONDS = 60.0


class DebouncedSettingsSaver:
    """Coalesce UI plan-view settings writes on a daemon timer without blocking Tk."""

    def __init__(self, delay_seconds: float = 0.15) -> None:
        self._delay = delay_seconds
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._retry_timer: threading.Timer | None = None
        self._has_pending = False
        self._failure_count = 0
        self._last_failure_log_at: float | None = None
        # Bumped on every schedule/cancel; an in-flight flush whose generation is
        # stale must not restore pending state or arm a retry timer.
        self._generation = 0

    def schedule(self, flush_fn: Callable[[], None]) -> None:
        with self._lock:
            self._generation += 1
            self._has_pending = True
            if self._timer is not None:
                self._timer.cancel()
            retry_timer = self._retry_timer
            self._retry_timer = None
            timer = threading.Timer(self._delay, flush_fn)
            timer.daemon = True
            self._timer = timer
            timer.start()
        if retry_timer is not None:
            retry_timer.cancel()

    def cancel(self) -> None:
        with self._lock:
            self._generation += 1
            timer = self._timer
            self._timer = None
            retry_timer = self._retry_timer
            self._retry_timer = None
            self._has_pending = False
            self._failure_count = 0
            self._last_failure_log_at = None
        if timer is not None:
            timer.cancel()
        if retry_timer is not None:
            retry_timer.cancel()

    def flush(
        self,
        config_lock: threading.Lock,
        state_lock: threading.RLock,
        get_settings: Callable[[], Settings],
        save_fn: Callable[[Settings], None],
    ) -> None:
        retry_timer_to_start: threading.Timer | None = None
        pending = False
        with config_lock:
            # Lock order is config_lock -> self._lock everywhere in this class.
            with self._lock:
                timer = self._timer
                self._timer = None
                retry_timer = self._retry_timer
                self._retry_timer = None
                pending = self._has_pending
                self._has_pending = False
                generation = self._generation
            if timer is not None:
                timer.cancel()
            if retry_timer is not None:
                retry_timer.cancel()
            if not pending:
                return
            with state_lock:
                latest = get_settings()
            try:
                save_fn(latest)
            except Exception:
                superseded = False
                with self._lock:
                    superseded = generation != self._generation
                    if not superseded:
                        self._failure_count += 1
                        # Restore pending so the retry timer has work to do.
                        self._has_pending = True
                        shift = min(self._failure_count - 1, _RETRY_MAX_SHIFT)
                        delay = min(
                            _RETRY_MAX_DELAY_SECONDS,
                            _RETRY_BASE_DELAY_SECONDS * (2 ** shift),
                        )
                        retry_timer = threading.Timer(
                            delay,
                            lambda: self.flush(config_lock, state_lock, get_settings, save_fn),
                        )
                        retry_timer.daemon = True
                        self._retry_timer = retry_timer
                        now_mono = time.monotonic()
                        should_log = (
                            self._last_failure_log_at is None
                            or now_mono - self._last_failure_log_at
                            >= _FAILURE_LOG_THROTTLE_SECONDS
                        )
                        if should_log:
                            self._last_failure_log_at = now_mono
                        failure_count = self._failure_count
                if superseded:
                    # A newer schedule/cancel landed while this flush was running;
                    # that operation owns persistence now, so do not re-arm anything.
                    logger.debug(
                        "Dropping superseded settings-save retry (generation %d)", generation
                    )
                elif should_log:
                    logger.exception(
                        "Failed to flush pending settings save; retry %d in %.1fs",
                        failure_count,
                        delay,
                    )
                else:
                    logger.debug(
                        "Failed to flush pending settings save (retry %d)", failure_count
                    )
                if not superseded:
                    retry_timer_to_start = retry_timer
            else:
                with self._lock:
                    self._failure_count = 0
                    self._last_failure_log_at = None
        # Start outside the locks so a retry firing cannot contend on config_lock here.
        if retry_timer_to_start is not None:
            retry_timer_to_start.start()
