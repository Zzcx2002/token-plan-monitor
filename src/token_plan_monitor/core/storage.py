from __future__ import annotations

import json
import logging
import math
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

# D6 sanctioned seam: the ONLY core -> metered import edge, pinned by
# tests/test_architecture.py::test_core_to_metered_dependency_contract. The
# mixin composes metered storage behavior into Storage; every other metered
# need reaches core, never the reverse.
from ..metered.storage import MeteredStorageMixin
from ..providers import get_provider
from .agent_prefs import AgentPreferences, migrate_agent_preferences_dict
from .appearance import AppearancePreferences
from .atomic_io import atomic_replace, atomic_write_json, backup_corrupt_json
from .credential_vault import (
    CredentialVault,
    select_keyring_backend,
)
from .credential_vault import _UnavailableKeyring as _UnavailableKeyring
from .history import (
    HISTORY_MAX_ROWS as HISTORY_MAX_ROWS,
)
from .history import (
    QuotaSource,
)
from .models import (
    DEFAULT_PROVIDER,
    SCHEMA_VERSION,
    CacheError,
    ClaudeProviderPrefs,
    CodexProviderPrefs,
    ConfigurationError,
    Credentials,
    GenericHookupPrefs,
    Settings,
    UsageSnapshot,
    WidgetPreferences,
)
from .paths import data_directory
from .secrets_keys import KEYRING_SERVICE as KEYRING_SERVICE
from .storage_catalog import (
    _scope_storage_key,
    delete_catalog_entry,
    read_catalog_entry,
    write_catalog_entry,
)
from .storage_history import HistoryStorageMixin

logger = logging.getLogger(__name__)

DEFAULT_DATA_DIR: Path
_select_keyring_backend = select_keyring_backend


def __getattr__(name: str) -> Any:
    if name == "DEFAULT_DATA_DIR":
        return data_directory()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class Storage(HistoryStorageMixin, MeteredStorageMixin):
    def __init__(self, data_dir: Path | None = None, keyring_backend: Any = None):
        self.data_dir = data_dir if data_dir is not None else data_directory()
        self.config_path = self.data_dir / "config.json"
        self.widget_path = self.data_dir / "widget.json"
        self.geometry_path = self.data_dir / "window_geometry.json"
        self.appearance_path = self.data_dir / "appearance.json"
        self.claude_path = self.data_dir / "claude.json"
        self.codex_path = self.data_dir / "codex.json"
        self.hookup_prefs_path = self.data_dir / "hookup_prefs.json"
        self.models_path = self.data_dir / "models.json"
        self.agents_path = self.data_dir / "agents.json"
        self.metered_path = self.data_dir / "metered.json"
        self.metered_pricing_path = self.data_dir / "metered_pricing.json"
        self.metered_dir = self.data_dir / "metered"
        self._metered_append_counts: dict[Path, int] = {}
        self._metered_last_prune_size: dict[Path, int] = {}
        self._init_history_cache()
        self._io_lock = threading.RLock()
        self._domain_locks: dict[str, threading.RLock] = {
            "config": self._io_lock,
            "geometry": threading.RLock(),
            "snapshots": threading.RLock(),
            "history": threading.RLock(),
            "metered": threading.RLock(),
            "vault": threading.RLock(),
        }
        self._domain_locks_guard = threading.Lock()
        # Explicitly select the OS backend: never silently use a plaintext plugin.
        self._vault = CredentialVault(
            keyring_backend=keyring_backend,
            lock_getter=self._lock_for,
            backend_selector=lambda: _select_keyring_backend(),
        )

    @property
    def _keyring(self) -> Any:
        return self._vault._keyring

    @_keyring.setter
    def _keyring(self, value: Any) -> None:
        self._vault._keyring = value

    @property
    def credential_store_name(self) -> str:
        return self._vault.credential_store_name

    @credential_store_name.setter
    def credential_store_name(self, value: str) -> None:
        self._vault.credential_store_name = value

    def _lock_for(self, domain: str) -> threading.RLock:
        lock = self._domain_locks.get(domain)
        if lock is not None:
            return lock
        with self._domain_locks_guard:
            return self._domain_locks.setdefault(domain, threading.RLock())

    def load_window_size(self, name: str) -> tuple[float, float] | None:
        with self._lock_for("geometry"):
            value = (self._read_json(self.geometry_path) or {}).get(name)
        if not isinstance(value, list) or len(value) != 2:
            return None
        if any(type(n) not in (int, float) or not math.isfinite(n) or n <= 0 for n in value):
            return None
        return float(value[0]), float(value[1])

    def save_window_size(self, name: str, size: tuple[float, float]) -> None:
        with self._lock_for("geometry"):
            values = self._read_json(self.geometry_path, strict=True, recover_corrupt=True) or {}
            values[name] = list(size)
            self._write_json(self.geometry_path, values)

    def load_appearance(self) -> AppearancePreferences:
        with self._lock_for("config"):
            return AppearancePreferences.from_dict(self._read_json(self.appearance_path))

    def save_appearance(self, preferences: AppearancePreferences) -> None:
        with self._lock_for("config"):
            self._write_json(self.appearance_path, preferences.to_dict())

    def load_agent_preferences(self) -> AgentPreferences:
        with self._lock_for("config"):
            value = self._read_json(self.agents_path, recover_corrupt=True)
        if not value:
            return AgentPreferences()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("Incompatible agent preferences")
            raw_agents = value.get("agents")
            migrated, changed = migrate_agent_preferences_dict(raw_agents)
            prefs = AgentPreferences.from_dict(migrated if isinstance(raw_agents, dict) else raw_agents)
        except (AttributeError, TypeError, ValueError):
            return AgentPreferences()
        if changed:
            try:
                self.save_agent_preferences(prefs)
            except CacheError as exc:
                logger.debug("Could not persist migrated agent preferences: %s", exc)
        return prefs

    def save_agent_preferences(self, preferences: AgentPreferences) -> None:
        with self._lock_for("config"):
            self._write_json(
                self.agents_path,
                {"schema_version": SCHEMA_VERSION, "agents": preferences.to_dict()},
            )

    def load_settings(self) -> Settings:
        with self._lock_for("config"):
            value = self._read_json(self.config_path, recover_corrupt=True)
        if not value:
            return Settings()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                raise ConfigurationError("配置版本不兼容")
            return Settings.from_dict(value.get("settings"))
        except (ConfigurationError, KeyError, TypeError, ValueError) as exc:
            logger.warning("Could not load settings (%s); using defaults", exc)
            return Settings()

    def save_settings(self, settings: Settings) -> None:
        with self._lock_for("config"):
            self._write_json(
                self.config_path,
                {"schema_version": SCHEMA_VERSION, "settings": settings.to_dict()},
            )

    def load_widget_preferences(self) -> WidgetPreferences:
        with self._lock_for("config"):
            value = self._read_json(self.widget_path, recover_corrupt=True)
        if not value:
            return WidgetPreferences()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("Incompatible widget preferences")
            return WidgetPreferences.from_dict(value.get("widget"))
        except (TypeError, ValueError):
            return WidgetPreferences()

    def save_widget_preferences(self, preferences: WidgetPreferences) -> None:
        with self._lock_for("config"):
            self._write_json(
                self.widget_path,
                {"schema_version": SCHEMA_VERSION, "widget": preferences.to_dict()},
            )

    def snapshot_path(self, source: QuotaSource) -> Path:
        return self.data_dir / "snapshots" / source.provider / source.region / f"{source.account}.json"

    def load_snapshot(self, source: QuotaSource) -> UsageSnapshot | None:
        with self._lock_for("snapshots"):
            value = self._read_json(self.snapshot_path(source))
        if value is None:
            return None
        try:
            if value.get("schema_version") != SCHEMA_VERSION or value.get("source") != asdict(source):
                return None
            return UsageSnapshot.from_dict(value.get("snapshot"))
        except (KeyError, TypeError, ValueError):
            return None

    def save_snapshot(self, snapshot: UsageSnapshot, source: QuotaSource, *, commit=atomic_replace) -> None:
        snap_dict = snapshot.to_dict()
        with self._lock_for("snapshots"):
            self._write_json(
                self.snapshot_path(source),
                {
                    "schema_version": SCHEMA_VERSION,
                    "source": asdict(source),
                    "snapshot": snap_dict,
                    "snapshots": {snapshot.plan_type: snap_dict},
                },
                fsync=False,
                commit=commit,
            )

    def _decode_plan_snapshots(self, value: Any, source: QuotaSource) -> dict[str, UsageSnapshot]:
        if not isinstance(value, dict) or value.get("schema_version") != SCHEMA_VERSION or value.get("source") != asdict(source):
            return {}
        try:
            raw_map = value.get("snapshots")
            if isinstance(raw_map, dict) and raw_map:
                result: dict[str, UsageSnapshot] = {}
                for item in raw_map.values():
                    try:
                        snap = UsageSnapshot.from_dict(item)
                        result[snap.plan_type] = snap
                    except (KeyError, TypeError, ValueError):
                        continue
                if result:
                    return result
            legacy = value.get("snapshot")
            if legacy is not None:
                snap = UsageSnapshot.from_dict(legacy)
                return {snap.plan_type: snap}
        except (KeyError, TypeError, ValueError):
            pass
        return {}

    def load_plan_snapshots(self, source: QuotaSource) -> dict[str, UsageSnapshot]:
        with self._lock_for("snapshots"):
            return self._decode_plan_snapshots(self._read_json(self.snapshot_path(source)), source)

    def save_plan_snapshots(
        self,
        snapshots: Sequence[UsageSnapshot],
        source: QuotaSource,
        *,
        commit=atomic_replace,
        merge: bool = False,
    ) -> None:
        items = list(snapshots)
        if not items:
            return
        path = self.snapshot_path(source)
        with self._lock_for("snapshots"):
            merged = self._decode_plan_snapshots(self._read_json(path), source) if merge else {}
            for snap in items:
                merged[snap.plan_type] = snap
            primary = next(iter(merged.values()))
            self._write_json(
                path,
                {
                    "schema_version": SCHEMA_VERSION,
                    "source": asdict(source),
                    "snapshot": primary.to_dict(),
                    "snapshots": {plan: snap.to_dict() for plan, snap in merged.items()},
                },
                fsync=False,
                commit=commit,
            )

    def clear_snapshot(self, source: QuotaSource) -> None:
        with self._lock_for("snapshots"):
            try:
                self.snapshot_path(source).unlink(missing_ok=True)
            except OSError as exc:
                raise CacheError("无法清除旧用量缓存") from exc

    def load_credentials(
        self, provider: str = DEFAULT_PROVIDER, *, account_id: str | None = None
    ) -> Credentials | None:
        return self._vault.load_credentials(provider, account_id=account_id)

    def save_credentials(
        self,
        credentials: Credentials | None,
        provider: str = DEFAULT_PROVIDER,
        *,
        account_id: str | None = None,
    ) -> None:
        """Commit a macOS pair as one vault item, with read-only legacy fallback."""
        self._vault.save_credentials(credentials, provider, account_id=account_id)

    def delete_credentials(
        self,
        provider: str,
        *,
        account_id: str,
        include_legacy: bool = False,
        include_scoped: bool = True,
    ) -> None:
        self._vault.delete_credentials(
            provider,
            account_id=account_id,
            include_legacy=include_legacy,
            include_scoped=include_scoped,
        )

    def load_inference_key(
        self, provider: str = DEFAULT_PROVIDER, *, account_id: str | None = None
    ) -> str | None:
        """Read the vault entry holding the inference key, if any."""
        return self._vault.load_inference_key(provider, account_id=account_id)

    def save_inference_key(
        self,
        api_key: str,
        provider: str = DEFAULT_PROVIDER,
        *,
        account_id: str | None = None,
    ) -> None:
        self._vault.save_inference_key(api_key, provider, account_id=account_id)

    def load_claude_prefs(self, provider: str) -> ClaudeProviderPrefs:
        with self._lock_for("config"):
            value = self._read_json(self.claude_path)
        if value is None:
            return ClaudeProviderPrefs()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                return ClaudeProviderPrefs()
            providers = value.get("providers")
            if not isinstance(providers, dict):
                return ClaudeProviderPrefs()
            entry = providers.get(provider, {})
            return ClaudeProviderPrefs.from_dict(entry if entry is not None else {})
        except (KeyError, TypeError, ValueError):
            return ClaudeProviderPrefs()

    def save_claude_prefs(self, prefs: ClaudeProviderPrefs, provider: str) -> None:
        get_provider(provider)  # reject an unknown id before touching the file
        with self._lock_for("config"):
            stored = self._read_json(self.claude_path, strict=True, recover_corrupt=True) or {}
            existing = stored.get("providers")
            providers = dict(existing) if isinstance(existing, dict) else {}
            providers[provider] = prefs.to_dict()
            self._write_json(
                self.claude_path,
                {"schema_version": SCHEMA_VERSION, "providers": providers},
            )

    def load_codex_prefs(self, provider: str) -> CodexProviderPrefs:
        with self._lock_for("config"):
            value = self._read_json(self.codex_path)
        if value is None:
            return CodexProviderPrefs()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                return CodexProviderPrefs()
            providers = value.get("providers")
            if not isinstance(providers, dict):
                return CodexProviderPrefs()
            entry = providers.get(provider, {})
            return CodexProviderPrefs.from_dict(entry if entry is not None else {})
        except (KeyError, TypeError, ValueError):
            return CodexProviderPrefs()

    def save_codex_prefs(self, prefs: CodexProviderPrefs, provider: str) -> None:
        get_provider(provider)
        with self._lock_for("config"):
            stored = self._read_json(self.codex_path, strict=True, recover_corrupt=True) or {}
            existing = stored.get("providers")
            providers = dict(existing) if isinstance(existing, dict) else {}
            providers[provider] = prefs.to_dict()
            self._write_json(
                self.codex_path,
                {"schema_version": SCHEMA_VERSION, "providers": providers},
            )

    def load_hookup_prefs(self, target_id: str, provider: str) -> GenericHookupPrefs:
        with self._lock_for("config"):
            value = self._read_json(self.hookup_prefs_path)
        if value is None:
            return GenericHookupPrefs()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                return GenericHookupPrefs()
            targets = value.get("targets")
            target_map = targets.get(target_id) if isinstance(targets, dict) else None
            entry = target_map.get(provider, {}) if isinstance(target_map, dict) else {}
            return GenericHookupPrefs.from_dict(entry if entry is not None else {})
        except (KeyError, TypeError, ValueError):
            return GenericHookupPrefs()

    def save_hookup_prefs(self, prefs: GenericHookupPrefs, target_id: str, provider: str) -> None:
        get_provider(provider)
        with self._lock_for("config"):
            stored = self._read_json(self.hookup_prefs_path, strict=True, recover_corrupt=True) or {}
            existing_targets = stored.get("targets")
            targets = dict(existing_targets) if isinstance(existing_targets, dict) else {}
            existing_provs = targets.get(target_id)
            provs = dict(existing_provs) if isinstance(existing_provs, dict) else {}
            provs[provider] = prefs.to_dict()
            targets[target_id] = provs
            self._write_json(
                self.hookup_prefs_path,
                {"schema_version": SCHEMA_VERSION, "targets": targets},
            )

    def load_model_catalog_entry(
        self,
        provider: str,
        *,
        scope: str = "claude",
        base_url: str = "",
        max_age_seconds: float | None = None,
    ) -> tuple[tuple[str, ...], float | None]:
        """Cached ``(model_ids, fetched_at)`` for ``(scope, provider, base_url)``."""
        _scope_storage_key(scope)
        with self._lock_for("config"):
            value = self._read_json(self.models_path)
        if value is None:
            return (), None
        try:
            return read_catalog_entry(
                value, provider, scope=scope, base_url=base_url, max_age_seconds=max_age_seconds
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, ValueError) and str(exc).startswith("Unknown model catalog scope"):
                raise
            return (), None

    def load_model_catalog(
        self,
        provider: str,
        *,
        scope: str = "claude",
        base_url: str = "",
        max_age_seconds: float | None = None,
    ) -> tuple[str, ...]:
        """Cached live model ids for ``(scope, provider, base_url)``; empty when absent."""
        ids, _ = self.load_model_catalog_entry(
            provider, scope=scope, base_url=base_url, max_age_seconds=max_age_seconds
        )
        return ids

    def save_model_catalog(
        self,
        provider: str,
        ids: tuple[str, ...],
        *,
        scope: str = "claude",
        base_url: str = "",
    ) -> None:
        if scope not in ("claude", "anthropic", "codex", "openai"):
            raise ValueError(f"Unknown model catalog scope: {scope}")
        get_provider(provider)
        with self._lock_for("config"):
            stored = self._read_json(self.models_path, strict=True, recover_corrupt=True) or {}
            payload = write_catalog_entry(stored, provider, ids, scope=scope, base_url=base_url)
            self._write_json(self.models_path, payload)

    def clear_model_catalog(
        self,
        provider: str,
        *,
        scope: str = "claude",
        base_url: str = "",
    ) -> None:
        if scope not in ("claude", "anthropic", "codex", "openai"):
            raise ValueError(f"Unknown model catalog scope: {scope}")
        with self._lock_for("config"):
            stored = self._read_json(self.models_path, strict=True, recover_corrupt=True)
            payload = delete_catalog_entry(stored, provider, scope=scope, base_url=base_url)
            if payload is not None:
                self._write_json(self.models_path, payload)

    def _read_json(
        self, path: Path, *, strict: bool = False, recover_corrupt: bool = False
    ) -> dict[str, Any] | None:
        attempts = 5 if sys.platform == "win32" else 1
        for attempt in range(attempts):
            try:
                with path.open("r", encoding="utf-8") as handle:
                    value = json.load(handle)
                break
            except FileNotFoundError:
                return None
            except OSError as exc:
                is_sharing_lock = (
                    sys.platform == "win32"
                    and (isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32, 33, 1224))
                )
                if is_sharing_lock and attempt < attempts - 1:
                    time.sleep(0.015 * (attempt + 1))
                    continue
                if strict:
                    raise CacheError(f"无法读取本地文件：{path.name}") from exc
                logger.warning("Could not read %s (%s); treating as absent", path.name, exc)
                return None
            except (UnicodeError, json.JSONDecodeError) as exc:
                if recover_corrupt:
                    logger.warning("Corrupt JSON in %s (%s); backing up to .bak", path.name, exc)
                    backup_corrupt_json(path)
                    return {}
                if strict:
                    raise CacheError(f"本地文件格式损坏：{path.name}") from exc
                logger.warning("Could not read %s (%s); treating as absent", path.name, exc)
                return None
        if not isinstance(value, dict):
            if recover_corrupt:
                logger.warning("Unexpected JSON shape in %s; backing up to .bak", path.name)
                backup_corrupt_json(path)
                return {}
            if strict:
                raise CacheError(f"本地文件格式异常：{path.name}")
            logger.warning("Unexpected JSON shape in %s; treating as absent", path.name)
            return None
        return value

    def _write_json(self, path: Path, value: dict[str, Any], *,
                    fsync: bool = True,
                    commit: Callable[[Path, Path], bool | None] = atomic_replace) -> None:
        try:
            atomic_write_json(path, value, indent=2, fsync=fsync, commit=commit)
        except OSError as exc:
            raise CacheError(f"无法写入本地文件：{path.name}") from exc
