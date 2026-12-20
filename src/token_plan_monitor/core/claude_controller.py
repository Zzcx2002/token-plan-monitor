"""Platform-agnostic Claude Code hookup state, draft memory, and live catalog fetcher."""
from __future__ import annotations

import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..providers import get_provider
from . import claude_code
from .claude_code import ClaudeConfigError
from .controller_base import HookupCatalogMixin, call_scoped_catalog
from .model_catalog import fetch_model_ids, merge_model_options, resolve_catalog_endpoint
from .models import ClaudeProviderPrefs, QueryError
from .settings_rules import resolve_claude_seed

logger = logging.getLogger(__name__)


class ClaudeHookupState(HookupCatalogMixin):
    """Shared Claude Code draft state and background model-catalog coordinator."""

    def __init__(
        self,
        storage: Any,
        *,
        fetch_model_ids_fn: Callable[..., tuple[str, ...]] = fetch_model_ids,
    ) -> None:
        self.storage = storage
        self.drafts: dict[str, ClaudeProviderPrefs] = {}
        self.key_drafts: dict[str, str] = {}
        self.pending_writes: dict[str, tuple[Any, Any]] = {}
        self._init_catalog("claude", fetch_model_ids_fn)
        self.paths_override: tuple[Path, Path] | None = None

    def clear_secrets(self) -> None:
        self.key_drafts.clear()
        self.drafts.clear()
        self.pending_writes.clear()
        self._clear_catalog_runtime()

    def resolve_claude_paths(self) -> tuple[Path, Path]:
        if self.paths_override is not None:
            return self.paths_override
        environ, home = dict(os.environ), Path.home()
        return (
            claude_code.resolve_settings_path(environ, home),
            claude_code.resolve_onboarding_path(environ, home),
        )

    def effective_claude_options(self, provider: str, base_url: str = ""):
        spec = get_provider(provider)
        try:
            fetched = call_scoped_catalog(
                self.storage.load_model_catalog, provider, scope="claude", base_url=base_url
            )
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
        draft = self.drafts.get(provider)
        seed_base_url = (draft.base_url if draft else "") or live_base_url or (prefs.base_url if prefs else "")
        return resolve_claude_seed(
            get_provider(provider),
            draft,
            prefs,
            live_base_url,
            live_model,
            live_auto,
            model_options=self.effective_claude_options(provider, base_url=seed_base_url),
            live_subagent_model=live_subagent,
            restore_optional_draft=True,
        )

    @staticmethod
    def check_catalog_origin(provider: str, base_url: str) -> tuple[str, bool]:
        ep = resolve_catalog_endpoint(base_url, provider=provider, scope="claude")
        return ep.origin, ep.is_official
