"""Platform-agnostic Codex CLI hookup state, draft memory, and live catalog fetcher."""
from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..providers import get_provider
from . import codex_cli
from .codex_cli import CodexConfigError
from .controller_base import HookupCatalogMixin, call_scoped_catalog
from .model_catalog import merge_model_options, resolve_catalog_endpoint
from .models import QueryError
from .settings_rules import resolve_codex_seed

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CodexProviderPrefs:
    """Per-provider Codex CLI hookup choices (non-secret; keys live in OS vault)."""

    model: str = ""
    custom_model: str = ""
    base_url: str = ""
    wire_api: str = ""
    auth_style: str = "bearer"
    env_key: str = ""
    reasoning_effort: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "custom_model": self.custom_model,
            "base_url": self.base_url,
            "wire_api": self.wire_api,
            "auth_style": self.auth_style,
            "env_key": self.env_key,
            "reasoning_effort": self.reasoning_effort,
        }

    @classmethod
    def from_dict(cls, value: Any) -> CodexProviderPrefs:
        if not isinstance(value, dict):
            raise ValueError("Codex preferences must be an object")
        strings: dict[str, str] = {}
        for key in (
            "model",
            "custom_model",
            "base_url",
            "wire_api",
            "auth_style",
            "env_key",
            "reasoning_effort",
        ):
            default = "bearer" if key == "auth_style" else ""
            item = value.get(key, default)
            if not isinstance(item, str) or len(item) > 500:
                raise ValueError(f"Codex preference {key} must be a short string")
            strings[key] = item
        if strings["wire_api"] not in ("", "responses", "chat"):
            strings["wire_api"] = ""
        if strings["auth_style"] not in ("bearer", "env_key"):
            strings["auth_style"] = "bearer"
        if strings["reasoning_effort"] not in ("", "low", "medium", "high"):
            strings["reasoning_effort"] = ""
        return cls(**strings)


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
