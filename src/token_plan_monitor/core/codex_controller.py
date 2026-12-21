"""Platform-agnostic Codex CLI hookup state, draft memory, and live catalog fetcher."""
from __future__ import annotations

import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..providers import get_provider
from . import codex_cli
from .codex_cli import CodexConfigError
from .controller_base import HookupCatalogMixin, call_scoped_catalog
from .model_catalog import merge_model_options, resolve_catalog_endpoint
from .models import CodexProviderPrefs as CodexProviderPrefs
from .models import QueryError
from .settings_rules import resolve_codex_seed

logger = logging.getLogger(__name__)


class CodexHookupState(HookupCatalogMixin):
    """Shared Codex CLI draft state and background model-catalog coordinator."""

    def __init__(
        self,
        storage: Any,
        *,
        fetch_model_ids_fn: Callable[..., tuple[str, ...]] | None = None,
    ) -> None:
        from .model_catalog import fetch_openai_model_ids

        self.storage = storage
        self.drafts: dict[str, CodexProviderPrefs] = {}
        self.key_drafts: dict[str, str] = {}
        self.pending_writes: dict[str, tuple[Any, Any]] = {}
        self._init_catalog("codex", fetch_model_ids_fn or fetch_openai_model_ids)
        self.path_override: Path | None = None

    def clear_secrets(self) -> None:
        self.key_drafts.clear()
        self.drafts.clear()
        self.pending_writes.clear()
        self._clear_catalog_runtime()

    def resolve_codex_path(self) -> Path:
        if self.path_override is not None:
            return self.path_override
        return codex_cli.resolve_codex_config_path(dict(os.environ), Path.home())

    def effective_codex_options(self, provider: str, base_url: str = ""):
        spec = get_provider(provider)
        try:
            fetched = call_scoped_catalog(
                self.storage.load_model_catalog, provider, scope="codex", base_url=base_url
            )
        except QueryError:
            fetched = ()
        if fetched:
            return merge_model_options(spec.codex_models, fetched)
        return spec.codex_models

    def codex_seed(self, provider: str) -> dict[str, str]:
        try:
            prefs = self.storage.load_codex_prefs(provider)
        except QueryError:
            prefs = CodexProviderPrefs()
        live_base_url = live_model = live_wire_api = live_auth_style = live_env_key = live_effort = ""
        spec = get_provider(provider)
        try:
            doc, _, _ = codex_cli.read_codex_document_version(self.resolve_codex_path())
        except (CodexConfigError, QueryError):
            doc = None
        if isinstance(doc, dict):
            providers_tbl = doc.get("model_providers")
            entry = providers_tbl.get(spec.codex_provider_id) if isinstance(providers_tbl, dict) else None
            if doc.get("model_provider") == spec.codex_provider_id:
                live_model = str(doc.get("model") or "").strip()
                live_effort = str(doc.get("model_reasoning_effort") or "").strip()
            if isinstance(entry, dict):
                live_base_url = str(entry.get("base_url") or "").strip()
                live_wire_api = str(entry.get("wire_api") or "").strip()
                if entry.get("env_key"):
                    live_auth_style = "env_key"
                    live_env_key = str(entry.get("env_key") or "").strip()
                elif entry.get("experimental_bearer_token"):
                    live_auth_style = "bearer"
        draft = self.drafts.get(provider)
        seed_base_url = (draft.base_url if draft else "") or live_base_url or (prefs.base_url if prefs else "")
        return resolve_codex_seed(
            spec,
            draft,
            prefs,
            live_base_url=live_base_url,
            live_model=live_model,
            live_wire_api=live_wire_api,
            live_auth_style=live_auth_style,
            live_env_key=live_env_key,
            live_reasoning_effort=live_effort,
            model_options=self.effective_codex_options(provider, base_url=seed_base_url),
        )

    @staticmethod
    def check_catalog_origin(provider: str, base_url: str) -> tuple[str, bool]:
        ep = resolve_catalog_endpoint(base_url, provider=provider, scope="codex")
        return ep.origin, ep.is_official
