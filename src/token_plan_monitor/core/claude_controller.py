"""Platform-agnostic Claude Code hookup state, draft memory, and live catalog fetcher."""
from __future__ import annotations

import logging
import os
import queue
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..providers import get_provider
from . import claude_code
from .claude_code import ClaudeConfigError
from .controller_base import call_scoped_catalog
from .model_catalog import catalog_origin, fetch_model_ids, merge_model_options, official_catalog
from .models import ClaudeProviderPrefs, QueryError
from .settings_rules import resolve_claude_seed

logger = logging.getLogger(__name__)


class ClaudeHookupState:
    """Shared Claude Code draft state and background model-catalog coordinator."""

    def __init__(
        self,
        storage: Any,
        *,
        fetch_model_ids_fn: Callable[[str, str], tuple[str, ...]] = fetch_model_ids,
    ) -> None:
        self.storage = storage
        self.drafts: dict[str, ClaudeProviderPrefs] = {}
        self.key_drafts: dict[str, str] = {}
        self.pending_writes: dict[str, tuple[Any, Any]] = {}
        self.catalog_events: queue.SimpleQueue = queue.SimpleQueue()
        self.catalog_inflight: set[str] = set()
        self.catalog_status: dict[str, tuple[str, str]] = {}
        self.fetch_model_ids_fn = fetch_model_ids_fn
        self.paths_override: tuple[Path, Path] | None = None

    def clear_secrets(self) -> None:
        self.key_drafts.clear()
        self.drafts.clear()
        self.pending_writes.clear()

    def resolve_claude_paths(self) -> tuple[Path, Path]:
        if self.paths_override is not None:
            return self.paths_override
        environ, home = dict(os.environ), Path.home()
        return (
            claude_code.resolve_settings_path(environ, home),
            claude_code.resolve_onboarding_path(environ, home),
        )

    def effective_claude_options(self, provider: str):
        spec = get_provider(provider)
        try:
            fetched = call_scoped_catalog(self.storage.load_model_catalog, provider, scope="claude")
        except QueryError:
            fetched = ()
        if fetched:
            return merge_model_options(spec.claude_models, fetched)
        return spec.claude_models

    def claude_seed(self, provider: str) -> dict[str, str]:
        try:
            prefs = self.storage.load_claude_prefs(provider)
        except QueryError:
            prefs = ClaudeProviderPrefs()
        live_base_url = live_model = live_auto = live_subagent = ""
        try:
            document, _ = claude_code.read_document_at(self.resolve_claude_paths()[0])
        except (ClaudeConfigError, QueryError):
            document = None
        env = document.get("env") if isinstance(document, dict) else None
        if isinstance(env, dict):
            live_base_url = str(env.get(claude_code.ENV_BASE_URL) or "").strip()
            live_model = str(env.get(claude_code.ENV_MODEL) or "").strip()
            live_auto = str(env.get(claude_code.ENV_AUTO_MODE) or "").strip()
            live_subagent = str(env.get(claude_code.ENV_SUBAGENT) or "").strip()
        return resolve_claude_seed(
            get_provider(provider),
            self.drafts.get(provider),
            prefs,
            live_base_url,
            live_model,
            live_auto,
            model_options=self.effective_claude_options(provider),
            live_subagent_model=live_subagent,
            restore_optional_draft=True,
        )

    def catalog_status_for(self, provider: str) -> tuple[str, str]:
        if provider in self.catalog_status:
            return self.catalog_status[provider]
        try:
            fetched = call_scoped_catalog(self.storage.load_model_catalog, provider, scope="claude")
        except QueryError:
            fetched = ()
        if fetched:
            return (f"已缓存 {len(fetched)} 个在线模型", "neutral")
        return ("使用内置模型清单，可在线刷新", "neutral")

    def start_model_fetch(self, provider: str, base_url: str, key: str) -> None:
        if provider in self.catalog_inflight:
            return
        self.catalog_inflight.add(provider)
        threading.Thread(
            target=self._fetch_worker,
            args=(provider, base_url, key),
            name=f"model-catalog-{provider}",
            daemon=True,
        ).start()

    def _fetch_worker(self, provider: str, base_url: str, key: str) -> None:
        try:
            ids = self.fetch_model_ids_fn(base_url, key)
            self.catalog_events.put((provider, ids, None))
        except QueryError as exc:
            self.catalog_events.put((provider, None, exc.message))
        except Exception:
            logger.exception("Unexpected model catalogue fetch failure")
            self.catalog_events.put((provider, None, "模型列表获取失败"))

    def drain_catalog_events(self) -> list[tuple[str, tuple[str, ...] | None, str | None]]:
        """Drain completed catalog fetch results, saving valid results to storage."""
        results: list[tuple[str, tuple[str, ...] | None, str | None]] = []
        while True:
            try:
                provider, ids, error = self.catalog_events.get_nowait()
            except queue.Empty:
                break
            self.catalog_inflight.discard(provider)
            if error is None and ids is not None:
                try:
                    call_scoped_catalog(self.storage.save_model_catalog, provider, ids, scope="claude")
                except QueryError:
                    pass
            results.append((provider, ids, error))
        return results

    @staticmethod
    def check_catalog_origin(provider: str, base_url: str) -> tuple[str, bool]:
        origin = catalog_origin(base_url)
        return origin, official_catalog(provider, base_url, origin)
