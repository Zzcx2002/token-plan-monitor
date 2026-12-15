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

import keyring

from ..agent.activity import AgentPreferences

# D6 sanctioned seam: the ONLY core -> metered import edge, pinned by
# tests/test_architecture.py::test_core_to_metered_dependency_contract. The
# mixin composes metered storage behavior into Storage; every other metered
# need reaches core, never the reverse.
from ..metered.storage import MeteredStorageMixin
from ..providers import get_provider
from .appearance import AppearancePreferences
from .atomic_io import atomic_replace, atomic_write_json, backup_corrupt_json
from .codex_controller import CodexProviderPrefs
from .history import (
    HISTORY_MAX_ROWS as HISTORY_MAX_ROWS,
)
from .history import (
    QuotaSource,
)
from .models import (
    DEFAULT_PROVIDER,
    MODEL_ID_PATTERN,
    SCHEMA_VERSION,
    CacheError,
    ClaudeProviderPrefs,
    ConfigurationError,
    Credentials,
    Settings,
    UsageSnapshot,
    WidgetPreferences,
    is_keyless_auth_mode,
)
from .paths import data_directory
from .plan_profiles import default_account_id, validate_account_id
from .secrets_keys import KEYRING_SERVICE
from .storage_history import HistoryStorageMixin

logger = logging.getLogger(__name__)

DEFAULT_DATA_DIR: Path


def __getattr__(name: str) -> Any:
    if name == "DEFAULT_DATA_DIR":
        return data_directory()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class _UnavailableKeyring:
    """Fallback stub that refuses credential I/O instead of using plaintext."""

    def __init__(self, reason: str):
        self.reason = reason

    def get_password(self, service: str, username: str) -> None:
        raise RuntimeError(self.reason)

    def set_password(self, service: str, username: str, value: str) -> None:
        raise RuntimeError(self.reason)


def _select_keyring_backend() -> tuple[Any, str]:
    if sys.platform == "darwin":
        try:
            from .macos_keychain import AtomicKeyring
            return AtomicKeyring(), "macOS 钥匙串"
        except Exception as exc:
            return _UnavailableKeyring(f"macOS 钥匙串不可用：{exc}"), "macOS 钥匙串"
    if sys.platform == "win32":
        try:
            from keyring.backends.Windows import WinVaultKeyring
            return WinVaultKeyring(), "Windows 凭据管理器"
        except Exception as exc:
            return _UnavailableKeyring(f"Windows 凭据管理器不可用：{exc}"), "Windows 凭据管理器"
    backend = keyring.get_keyring()
    cls_name = type(backend).__name__.lower()
    mod_name = type(backend).__module__.lower()
    if (
        "plaintext" in cls_name
        or "null" in cls_name
        or "fail" in cls_name
        or "keyrings.alt" in mod_name
    ):
        return _UnavailableKeyring("当前系统未配置安全的系统凭据库"), "系统凭据库"
    return backend, "系统凭据库"


class Storage(HistoryStorageMixin, MeteredStorageMixin):
    def __init__(self, data_dir: Path | None = None, keyring_backend: Any = None):
        self.data_dir = data_dir if data_dir is not None else data_directory()
        self.config_path = self.data_dir / "config.json"
        self.widget_path = self.data_dir / "widget.json"
        self.geometry_path = self.data_dir / "window_geometry.json"
        self.appearance_path = self.data_dir / "appearance.json"
        self.claude_path = self.data_dir / "claude.json"
        self.codex_path = self.data_dir / "codex.json"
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
        if keyring_backend is None:
            self._keyring, self.credential_store_name = _select_keyring_backend()
        else:
            self._keyring = keyring_backend
            self.credential_store_name = (
                "macOS 钥匙串" if sys.platform == "darwin"
                else "Windows 凭据管理器" if sys.platform == "win32"
                else "系统凭据库"
            )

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
            return AgentPreferences.from_dict(value.get("agents"))
        except (AttributeError, TypeError, ValueError):
            return AgentPreferences()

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

    @staticmethod
    def _safe_plan_account_id(account_id: str) -> str:
        try:
            return validate_account_id(account_id)
        except ValueError as exc:
            raise ConfigurationError(str(exc)) from exc

    def _load_scoped_credentials(self, safe_id: str) -> Credentials | None:
        with self._lock_for("vault"):
            if sys.platform in ("darwin", "win32"):
                try:
                    pair = self._keyring.get_password(KEYRING_SERVICE, f"plan:{safe_id}:credentials")
                except Exception as exc:
                    raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
                if pair is not None:
                    try:
                        record = json.loads(pair)
                        ak = record["ak"]
                        sk = record["sk"]
                    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                        raise ConfigurationError(f"{self.credential_store_name}中的凭据格式已损坏") from exc
                    if not ak or not sk:
                        return None
                    return Credentials(ak, sk)
                if sys.platform == "darwin":
                    return None
            try:
                ak = self._keyring.get_password(KEYRING_SERVICE, f"plan:{safe_id}:ak")
                sk = self._keyring.get_password(KEYRING_SERVICE, f"plan:{safe_id}:sk")
            except Exception as exc:
                raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
        if not ak or not sk:
            return None
        return Credentials(access_key_id=ak, secret_access_key=sk)

    def _save_scoped_credentials(self, credentials: Credentials, safe_id: str) -> None:
        with self._lock_for("vault"):
            try:
                if sys.platform in ("darwin", "win32"):
                    pair = json.dumps({"ak": credentials.access_key_id, "sk": credentials.secret_access_key})
                    self._keyring.set_password(KEYRING_SERVICE, f"plan:{safe_id}:credentials", pair)
                    return
                self._keyring.set_password(
                    KEYRING_SERVICE, f"plan:{safe_id}:sk", credentials.secret_access_key
                )
                self._keyring.set_password(
                    KEYRING_SERVICE, f"plan:{safe_id}:ak", credentials.access_key_id
                )
            except Exception as exc:
                raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc

    def _load_legacy_credentials(self, provider: str) -> Credentials | None:
        ak_name, sk_name = self._credential_entries(provider)
        with self._lock_for("vault"):
            if sys.platform == "darwin":
                try:
                    pair = self._keyring.get_password(KEYRING_SERVICE, f"{provider}_credentials")
                except Exception as exc:
                    raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
                if pair is not None:
                    try:
                        record = json.loads(pair)
                        ak = record["ak"]
                        sk = record["sk"]
                    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                        raise ConfigurationError(f"{self.credential_store_name}中的凭据格式已损坏") from exc
                    if not ak or not sk:
                        return None
                    return Credentials(ak, sk)
            try:
                ak = self._keyring.get_password(KEYRING_SERVICE, ak_name)
                sk = self._keyring.get_password(KEYRING_SERVICE, sk_name)
            except Exception as exc:
                raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
        if not ak or not sk:
            return None
        return Credentials(access_key_id=ak, secret_access_key=sk)

    def _save_legacy_credentials(self, credentials: Credentials, provider: str) -> None:
        ak_name, sk_name = self._credential_entries(provider)
        try:
            if sys.platform == "darwin":
                pair = json.dumps({"ak": credentials.access_key_id, "sk": credentials.secret_access_key})
                self._keyring.set_password(KEYRING_SERVICE, f"{provider}_credentials", pair)
                return
            # Secret first: a partial write then leaves the pair unusable rather
            # than pairing a new AccessKey ID with a stale secret.
            self._keyring.set_password(
                KEYRING_SERVICE, sk_name, credentials.secret_access_key
            )
            self._keyring.set_password(KEYRING_SERVICE, ak_name, credentials.access_key_id)
        except Exception as exc:
            raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc

    def load_credentials(
        self, provider: str = DEFAULT_PROVIDER, *, account_id: str | None = None
    ) -> Credentials | None:
        if is_keyless_auth_mode(get_provider(provider).auth_mode):
            return None
        with self._lock_for("vault"):
            if account_id is not None:
                safe_id = self._safe_plan_account_id(account_id)
                scoped = self._load_scoped_credentials(safe_id)
                if scoped is not None:
                    return scoped
                if safe_id != default_account_id(provider):
                    return None
            return self._load_legacy_credentials(provider)

    def save_credentials(
        self,
        credentials: Credentials | None,
        provider: str = DEFAULT_PROVIDER,
        *,
        account_id: str | None = None,
    ) -> None:
        """Commit a macOS pair as one vault item, with read-only legacy fallback."""
        if is_keyless_auth_mode(get_provider(provider).auth_mode) or credentials is None:
            return
        with self._lock_for("vault"):
            if account_id is not None:
                safe_id = self._safe_plan_account_id(account_id)
                self._save_scoped_credentials(credentials, safe_id)
                if safe_id == default_account_id(provider):
                    self._save_legacy_credentials(credentials, provider)
                return
            self._save_legacy_credentials(credentials, provider)
            default_id = default_account_id(provider)
            try:
                has_scoped = self._load_scoped_credentials(default_id) is not None
            except ConfigurationError:
                has_scoped = False
            if has_scoped:
                self._save_scoped_credentials(credentials, default_id)

    def delete_credentials(
        self,
        provider: str,
        *,
        account_id: str,
        include_legacy: bool = False,
        include_scoped: bool = True,
    ) -> None:
        get_provider(provider)
        safe_id = self._safe_plan_account_id(account_id)
        with self._lock_for("vault"):
            deleter = getattr(self._keyring, "delete_password", None)
            if not callable(deleter):
                return
            usernames: list[str] = []
            if include_scoped:
                if sys.platform in ("darwin", "win32"):
                    usernames.append(f"plan:{safe_id}:credentials")
                if sys.platform != "darwin":
                    usernames.extend((f"plan:{safe_id}:ak", f"plan:{safe_id}:sk"))
            if include_legacy and safe_id == default_account_id(provider):
                ak_name, sk_name = self._credential_entries(provider)
                if sys.platform == "darwin" and (ak_name or sk_name):
                    usernames.append(f"{provider}_credentials")
                if ak_name:
                    usernames.append(ak_name)
                if sk_name:
                    usernames.append(sk_name)
            delete_err = getattr(getattr(keyring, "errors", None), "PasswordDeleteError", None)
            for username in usernames:
                try:
                    deleter(KEYRING_SERVICE, username)
                except Exception as exc:
                    if (delete_err is not None and isinstance(exc, delete_err)) or type(exc).__name__ == "PasswordDeleteError":
                        continue
                    logger.warning("Failed to delete credential entry %s (%s)", username, type(exc).__name__)

    @staticmethod
    def _credential_entries(provider: str) -> tuple[str, str]:
        spec = get_provider(provider)
        return spec.access_key_username, spec.secret_key_username

    def load_inference_key(self, provider: str = DEFAULT_PROVIDER) -> str | None:
        """Read the vault entry holding the inference key, if any.

        Kept separate from `load_credentials`: control-plane AK/SK cannot call
        the model API, and an inference key must never be sent to the OpenAPI.
        """
        username = get_provider(provider).inference_key_username
        if not username:
            raise ConfigurationError(f"{provider} 不支持推理 API Key")
        with self._lock_for("vault"):
            try:
                value = self._keyring.get_password(KEYRING_SERVICE, username)
            except Exception as exc:
                raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
        return value.strip() if isinstance(value, str) and value.strip() else None

    def save_inference_key(self, api_key: str, provider: str = DEFAULT_PROVIDER) -> None:
        username = get_provider(provider).inference_key_username
        if not username:
            raise ConfigurationError(f"{provider} 不支持推理 API Key")
        secret = api_key.strip()
        if not secret:
            raise ConfigurationError("推理 API Key 不能为空")
        with self._lock_for("vault"):
            try:
                self._keyring.set_password(KEYRING_SERVICE, username, secret)
            except Exception as exc:
                raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc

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

    def load_model_catalog(self, provider: str, *, scope: str = "claude") -> tuple[str, ...]:
        """Cached live model ids for a provider; empty when absent or corrupt.

        Non-secret by construction (model ids only), so unlike the inference key
        this lives in a plain JSON file. A malformed cache is ignored, never
        repaired by writing: the caller refetches and overwrites it.
        """
        if scope not in ("claude", "codex"):
            raise ValueError(f"Unknown model catalog scope: {scope}")
        key = "codex_providers" if scope == "codex" else "providers"
        with self._lock_for("config"):
            value = self._read_json(self.models_path)
        if value is None:
            return ()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                return ()
            providers = value.get(key)
            entry = providers.get(provider) if isinstance(providers, dict) else None
            if not isinstance(entry, dict) and scope == "codex":
                fallback = value.get("providers")
                if isinstance(fallback, dict):
                    entry = fallback.get(provider)
            if not isinstance(entry, dict):
                return ()
            ids = entry.get("ids")
            if not isinstance(ids, list):
                return ()
        except (KeyError, TypeError, ValueError):
            return ()
        clean = []
        for model_id in ids:
            if (isinstance(model_id, str) and model_id
                    and MODEL_ID_PATTERN.fullmatch(model_id) is not None
                    and model_id not in clean):
                clean.append(model_id)
        return tuple(clean)

    def save_model_catalog(self, provider: str, ids: tuple[str, ...], *, scope: str = "claude") -> None:
        if scope not in ("claude", "codex"):
            raise ValueError(f"Unknown model catalog scope: {scope}")
        get_provider(provider)  # reject an unknown id before touching the file
        key = "codex_providers" if scope == "codex" else "providers"
        with self._lock_for("config"):
            stored = self._read_json(self.models_path, strict=True, recover_corrupt=True) or {}
            existing = stored.get(key)
            providers = dict(existing) if isinstance(existing, dict) else {}
            providers[provider] = {"ids": list(ids)}
            payload: dict[str, Any] = {
                k: v for k, v in stored.items() if k in ("providers", "codex_providers")
            }
            payload["schema_version"] = SCHEMA_VERSION
            payload[key] = providers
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
