"""Platform-agnostic declarative hookup state and background catalog fetcher."""
from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from ..providers import get_provider
from . import hermes_cli, openclaw_cli
from .claude_code import metered_proxy_anthropic_url, provider_for_base_url
from .codex_cli import codex_provider_for_base_url, metered_proxy_openai_url
from .controller_base import HookupCatalogMixin
from .hermes_cli import VALID_HERMES_REASONING_EFFORTS, HermesConfigError
from .hookup_targets import GenericHookupPrefs, get_hookup_target
from .model_catalog import fetch_model_ids, fetch_openai_model_ids, merge_model_options, resolve_catalog_endpoint
from .models import ConfigurationError, QueryError
from .openclaw_cli import OpenClawConfigError, OpenClawPaths
from .settings_rules import validate_generic_hookup_form as validate_generic_hookup_form

HOOKUP_TO_METERED_PROVIDER: dict[str, str] = {
    "volcengine": "volcengine_metered",
    "bailian": "bailian_metered",
    "xiaomi_mimo": "xiaomi_mimo",
}


def select_metered_proxy_account(routable: Sequence[Any], provider: str) -> Any | None:
    """Select the best routable metered account for a hookup provider, preferring enabled ones."""
    target_provider = HOOKUP_TO_METERED_PROVIDER.get(provider, provider)
    return next(
        (a for a in routable if a.config.provider == target_provider and a.config.enabled),
        next(
            (a for a in routable if a.config.provider == target_provider),
            next((a for a in routable if a.config.enabled), routable[0] if routable else None),
        ),
    )


def metered_proxy_url_for_target(target_id: str, port: int, account_id: str, api_mode: str = "") -> str:
    """Return loopback metered proxy URL matched to the target's active protocol."""
    if get_hookup_target(target_id).is_anthropic_mode(api_mode):
        return metered_proxy_anthropic_url(port, account_id)
    return metered_proxy_openai_url(port, account_id)


def _normalize_model_pair(model: str, custom: str, known: list[str]) -> tuple[str, str]:
    if custom:
        return ("", custom)
    if model and model in known:
        return (model, "")
    return ("", model) if model else ("", "")


class AgentHookupState(HookupCatalogMixin):
    """Shared declarative hookup state keyed by ``(target_id, provider)``."""

    def __init__(
        self,
        storage: Any,
        target_id: str = "hermes",
        *,
        fetch_model_ids_fn: Callable[..., tuple[str, ...]] | None = None,
        fetch_anthropic_model_ids_fn: Callable[..., tuple[str, ...]] | None = None,
    ) -> None:
        self.storage = storage
        self.target_id = target_id
        self.drafts: dict[tuple[str, str], GenericHookupPrefs] = {}
        self.key_drafts: dict[tuple[str, str], str] = {}
        self.pending_writes: dict[tuple[str, str], tuple[Any, Any]] = {}
        self.paths_override: dict[str, Any] = {}
        self._openai_fetch_fn = fetch_model_ids_fn or fetch_openai_model_ids
        self._anthropic_fetch_fn = fetch_anthropic_model_ids_fn or fetch_model_ids
        self._init_catalog(get_hookup_target(target_id).catalog_scope, self._openai_fetch_fn)

    def clear_secrets(self) -> None:
        self.key_drafts.clear()
        self.drafts.clear()
        self.pending_writes.clear()
        self._clear_catalog_runtime()

    def set_path_override(self, target_id: str, path_value: Any) -> None:
        if path_value is None:
            self.paths_override.pop(target_id, None)
        else:
            self.paths_override[target_id] = path_value

    def resolve_path(self, target_id: str | None = None) -> Path | OpenClawPaths:
        tid = target_id or self.target_id
        if tid in self.paths_override:
            return self.paths_override[tid]
        environ, home = dict(os.environ), Path.home()
        if tid == "hermes":
            return hermes_cli.resolve_hermes_config_path(environ, home)
        if tid == "openclaw":
            return openclaw_cli.resolve_openclaw_paths(environ, home)
        raise ConfigurationError(f"不支持通用路径解析的目标：{tid}")

    def display_path(self, target_id: str | None = None) -> Path:
        resolved = self.resolve_path(target_id)
        return resolved.config_path if isinstance(resolved, OpenClawPaths) else resolved

    def effective_options(self, provider: str, *, base_url: str = "", api_mode: str = "", target_id: str | None = None):
        scope = get_hookup_target(target_id or self.target_id).catalog_scope_for(api_mode)
        spec = get_provider(provider)
        static = spec.claude_models if scope == "anthropic" else spec.codex_models
        try:
            fetched = self.storage.load_model_catalog(provider, scope=scope, base_url=base_url)
        except QueryError:
            fetched = ()
        return merge_model_options(static, fetched) if fetched else static

    def _read_live_fields(self, target_id: str, provider: str) -> dict[str, str]:
        slug = get_hookup_target(target_id).managed_provider_id(provider)
        live = {"base_url": "", "model": "", "api_mode": "", "auth_style": "", "env_key": "", "effort": ""}
        try:
            resolved = self.resolve_path(target_id)
            if target_id == "hermes" and isinstance(resolved, Path):
                doc, _, _ = hermes_cli.read_hermes_document(resolved)
                raw_provs, raw_model, raw_agent = doc.get("providers"), doc.get("model"), doc.get("agent")
                entry = raw_provs.get(slug) if isinstance(raw_provs, dict) else None
                model_blk: dict[str, Any] = raw_model if isinstance(raw_model, dict) else {}
                agent_blk: dict[str, Any] = raw_agent if isinstance(raw_agent, dict) else {}
                if model_blk.get("provider") == slug:
                    live["model"] = str(model_blk.get("default") or "").strip()
                    live["effort"] = str(agent_blk.get("reasoning_effort") or "").strip()
                if isinstance(entry, dict):
                    live["base_url"] = str(entry.get("base_url") or "").strip()
                    live["api_mode"] = str(entry.get("api_mode") or "").strip()
                    if entry.get("key_env"):
                        live["auth_style"], live["env_key"] = "env_key", str(entry.get("key_env") or "").strip()
                    elif entry.get("api_key"):
                        live["auth_style"] = "api_key"
            elif target_id == "openclaw" and isinstance(resolved, OpenClawPaths):
                cfg, _, _, _ = openclaw_cli.read_openclaw_config(resolved)
                models_obj = cfg.get("models")
                provs = models_obj.get("providers") if isinstance(models_obj, dict) else {}
                entry = provs.get(slug) if isinstance(provs, dict) else None
                agents_obj = cfg.get("agents")
                defaults = agents_obj.get("defaults") if isinstance(agents_obj, dict) else {}
                model_obj = defaults.get("model") if isinstance(defaults, dict) else None
                primary = model_obj.get("primary") if isinstance(model_obj, dict) else ""
                if isinstance(primary, str) and primary.startswith(f"{slug}/"):
                    live["model"] = primary.split("/", 1)[1].strip()
                if isinstance(entry, dict):
                    live["base_url"] = str(entry.get("baseUrl") or "").strip()
                    live["api_mode"] = str(entry.get("api") or "").strip()
                    api_key_val = entry.get("apiKey")
                    if isinstance(api_key_val, dict) and api_key_val.get("source") == "env":
                        live["auth_style"], live["env_key"] = "env_key", str(api_key_val.get("id") or "").strip()
                    elif isinstance(api_key_val, str) and api_key_val:
                        live["auth_style"] = "api_key"
        except (HermesConfigError, OpenClawConfigError, QueryError):
            pass
        return live

    def seed(self, provider: str, *, target_id: str | None = None) -> dict[str, str]:
        tid = target_id or self.target_id
        target = get_hookup_target(tid)
        spec = get_provider(provider)
        try:
            prefs = self.storage.load_hookup_prefs(tid, provider)
        except (QueryError, AttributeError):
            prefs = GenericHookupPrefs()
        draft = self.drafts.get((tid, provider))
        live = self._read_live_fields(tid, provider)
        layers = []
        if draft is not None:
            layers.append((draft.model, draft.custom_model, draft.base_url, draft.api_mode, draft.auth_style, draft.env_key, draft.reasoning_effort))
        layers.append((live["model"], "", live["base_url"], live["api_mode"], live["auth_style"], live["env_key"], live["effort"]))
        layers.append((prefs.model, prefs.custom_model, prefs.base_url, prefs.api_mode, prefs.auth_style, prefs.env_key, prefs.reasoning_effort))

        model = custom = base_url = api_mode = auth_style = env_key = effort = ""
        valid_modes, valid_auth = {k for k, _ in target.api_modes}, {k for k, _ in target.auth_styles}
        for idx, (lm, lc, lb, la_mode, la_auth, le, lre) in enumerate(layers):
            if not model and not custom and (lm or lc):
                model, custom = lm, lc
            if not base_url and lb and (codex_provider_for_base_url(lb) or provider_for_base_url(lb)) in (None, provider):
                base_url = lb
            if not api_mode and la_mode in valid_modes:
                api_mode = la_mode
            if not auth_style and la_auth in valid_auth:
                auth_style = la_auth
            if not env_key and le:
                env_key = le
            if not effort and lre in VALID_HERMES_REASONING_EFFORTS:
                if idx > 0 and draft is not None and (draft.reasoning_effort or "") == "":
                    continue
                effort = lre
        api_mode = api_mode or target.default_api_mode
        opts = self.effective_options(provider, base_url=base_url, api_mode=api_mode, target_id=tid)
        model, custom = _normalize_model_pair(model, custom, [o.id for o in opts])
        if not model and not custom:
            model = spec.claude_default_model if target.is_anthropic_mode(api_mode) else spec.codex_default_model
        return {
            "model": model, "custom_model": custom, "base_url": base_url,
            "api_mode": api_mode, "auth_style": auth_style or target.default_auth_style,
            "env_key": env_key or spec.codex_env_key,
            "reasoning_effort": effort if target.supports_reasoning_effort else "",
        }

    def sync_catalog_scope(self, api_mode: str = "", *, target_id: str | None = None) -> str:
        scope = get_hookup_target(target_id or self.target_id).catalog_scope_for(api_mode)
        with self._catalog_lock:
            self._catalog_scope = scope
            self.fetch_model_ids_fn = self._anthropic_fetch_fn if scope == "anthropic" else self._openai_fetch_fn
        return scope

    def check_catalog_origin(self, provider: str, base_url: str, *, api_mode: str = "", target_id: str | None = None) -> tuple[str, bool]:
        scope = get_hookup_target(target_id or self.target_id).catalog_scope_for(api_mode)
        ep = resolve_catalog_endpoint(base_url, provider=provider, scope=scope)
        return ep.origin, ep.is_official
