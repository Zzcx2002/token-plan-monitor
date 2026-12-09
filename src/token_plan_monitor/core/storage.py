from __future__ import annotations

import json
import logging
import math
import os
import sys
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import keyring

from ..agent.activity import AgentPreferences
from ..metered.storage import KEYRING_SERVICE, MeteredStorageMixin
from ..providers import get_provider
from .appearance import AppearancePreferences
from .atomic_io import atomic_replace, atomic_write_json
from .history import (
    HISTORY_MAX_ROWS,
    HistoryEntry,
    QuotaSource,
    parse_line,
    prune,
    should_append,
)
from .models import (
    DEFAULT_PROVIDER,
    DEFAULT_REGION,
    MODEL_ID_PATTERN,
    SCHEMA_VERSION,
    CacheError,
    ClaudeProviderPrefs,
    ConfigurationError,
    Credentials,
    Settings,
    UsageSnapshot,
    WidgetPreferences,
    validate_region,
)
from .paths import data_directory
from .plan_profiles import default_account_id, validate_account_id

logger = logging.getLogger(__name__)

DEFAULT_DATA_DIR = data_directory()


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
        from .macos_keychain import AtomicKeyring
        return AtomicKeyring(), "macOS 钥匙串"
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


class Storage(MeteredStorageMixin):
    def __init__(self, data_dir: Path | None = None, keyring_backend: Any = None):
        self.data_dir = data_dir or DEFAULT_DATA_DIR
        self.config_path = self.data_dir / "config.json"
        self.widget_path = self.data_dir / "widget.json"
        self.geometry_path = self.data_dir / "window_geometry.json"
        self.appearance_path = self.data_dir / "appearance.json"
        self.claude_path = self.data_dir / "claude.json"
        self.models_path = self.data_dir / "models.json"
        self.agents_path = self.data_dir / "agents.json"
        self.metered_path = self.data_dir / "metered.json"
        self.metered_pricing_path = self.data_dir / "metered_pricing.json"
        self.metered_dir = self.data_dir / "metered"
        self._metered_append_counts: dict[Path, int] = {}
        self._metered_last_prune_size: dict[Path, int] = {}
        self._io_lock = threading.RLock()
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

    def load_window_size(self, name: str) -> tuple[float, float] | None:
        with self._io_lock:
            value = (self._read_json(self.geometry_path) or {}).get(name)
        if not isinstance(value, list) or len(value) != 2:
            return None
        if any(type(n) not in (int, float) or not math.isfinite(n) or n <= 0 for n in value):
            return None
        return float(value[0]), float(value[1])

    def save_window_size(self, name: str, size: tuple[float, float]) -> None:
        with self._io_lock:
            values = self._read_json(self.geometry_path) or {}
            values[name] = list(size)
            self._write_json(self.geometry_path, values)

    def load_appearance(self) -> AppearancePreferences:
        with self._io_lock:
            return AppearancePreferences.from_dict(self._read_json(self.appearance_path))

    def save_appearance(self, preferences: AppearancePreferences) -> None:
        with self._io_lock:
            self._write_json(self.appearance_path, preferences.to_dict())

    def load_agent_preferences(self) -> AgentPreferences:
        with self._io_lock:
            value = self._read_json(self.agents_path)
        if value is None:
            return AgentPreferences()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("Incompatible agent preferences")
            return AgentPreferences.from_dict(value.get("agents"))
        except (AttributeError, TypeError, ValueError):
            return AgentPreferences()

    def save_agent_preferences(self, preferences: AgentPreferences) -> None:
        with self._io_lock:
            self._write_json(
                self.agents_path,
                {"schema_version": SCHEMA_VERSION, "agents": preferences.to_dict()},
            )

    def load_settings(self) -> Settings:
        with self._io_lock:
            value = self._read_json(self.config_path)
        if value is None:
            return Settings()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                raise ConfigurationError("配置版本不兼容")
            return Settings.from_dict(value.get("settings"))
        except (ConfigurationError, KeyError, TypeError, ValueError) as exc:
            logger.warning("Could not load settings (%s); using defaults", exc)
            return Settings()

    def save_settings(self, settings: Settings) -> None:
        with self._io_lock:
            self._write_json(
                self.config_path,
                {"schema_version": SCHEMA_VERSION, "settings": settings.to_dict()},
            )

    def load_widget_preferences(self) -> WidgetPreferences:
        with self._io_lock:
            value = self._read_json(self.widget_path)
        if value is None:
            return WidgetPreferences()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("Incompatible widget preferences")
            return WidgetPreferences.from_dict(value.get("widget"))
        except (TypeError, ValueError):
            return WidgetPreferences()

    def save_widget_preferences(self, preferences: WidgetPreferences) -> None:
        with self._io_lock:
            self._write_json(
                self.widget_path,
                {"schema_version": SCHEMA_VERSION, "widget": preferences.to_dict()},
            )

    def snapshot_path(self, source: QuotaSource) -> Path:
        return self.data_dir / "snapshots" / source.provider / source.region / f"{source.account}.json"

    def load_snapshot(self, source: QuotaSource) -> UsageSnapshot | None:
        with self._io_lock:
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
        with self._io_lock:
            self._write_json(self.snapshot_path(source), {
                "schema_version": SCHEMA_VERSION, "source": asdict(source), "snapshot": snapshot.to_dict(),
            }, commit=commit)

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
        with self._io_lock:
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
        with self._io_lock:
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
                commit=commit,
            )

    def clear_snapshot(self, source: QuotaSource) -> None:
        with self._io_lock:
            try:
                self.snapshot_path(source).unlink(missing_ok=True)
            except OSError as exc:
                raise CacheError("无法清除旧用量缓存") from exc

    def history_path(self, provider: str, region: str = DEFAULT_REGION) -> Path:
        get_provider(provider)
        region = validate_region(provider, region)
        return self.data_dir / "history" / f"{provider}.{region}.jsonl"

    def _legacy_rows(self, source: QuotaSource) -> list[HistoryEntry]:
        path = self.data_dir / "history" / f"{source.provider}.jsonl"
        try:
            return prune(self._read_history(path, source.account), datetime.now(UTC))
        except OSError as exc:
            raise CacheError("无法读取旧版用量历史") from exc

    def _assignment_path(self, source: QuotaSource) -> Path:
        return self.data_dir / "history" / "assignments" / source.provider / f"{source.account}.json"

    def unassigned_history_count(self, source: QuotaSource) -> int:
        with self._io_lock:
            if self._read_json(self._assignment_path(source)):
                return 0
            return len(self._legacy_rows(source))

    def assign_legacy_history(self, source: QuotaSource, region: str) -> None:
        region = validate_region(source.provider, region)
        with self._io_lock:
            path = self._assignment_path(source)
            saved = self._read_json(path)
            if saved is not None:
                if saved.get("region") != region:
                    raise ConfigurationError("这批旧记录已归入其他地域")
                return
            if self._legacy_rows(source):
                self._write_json(path, {"region": region})

    def _include_legacy(self, entries, source):
        assignment = self._read_json(self._assignment_path(source)) or {}
        if assignment.get("region") != source.region:
            return entries
        combined = dict.fromkeys((*self._legacy_rows(source), *entries))
        return sorted(combined, key=lambda row: row.queried_at)

    def append_history(self, entry: HistoryEntry, provider: str, *, region: str = DEFAULT_REGION) -> list[HistoryEntry]:
        """Append one observation and return the retained rows (all accounts).

        Dedupes unchanged values and enforces BOTH retention caps on every
        call -- the 90-day age cap must not wait for the 10k row cap to
        trigger, or low-frequency history keeps stale rows forever. The single
        read serves dedup AND the returned list, so the monitor never parses
        the file twice per refresh. History is an observation log, not the
        UI's source of truth: callers treat CacheError here as a warning,
        never as a refresh failure. Switching provider or account never
        clears it.
        """
        path = self.history_path(provider, region)
        with self._io_lock:
            try:
                entries = self._read_history(path)
                last = next(
                    (
                        item
                        for item in reversed(entries)
                        if item.account == entry.account and item.plan_type == entry.plan_type
                    ),
                    None,
                )
                if should_append(last, entry):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("a+b") as handle:
                        handle.seek(0, os.SEEK_END)
                        if handle.tell() > 0:
                            handle.seek(-1, os.SEEK_END)
                            if handle.read(1) != b"\n":
                                # A previous append died mid-row: terminate the torn
                                # line so the new row never glues onto it.
                                handle.write(b"\n")
                        handle.write((entry.to_line() + "\n").encode("utf-8"))
                        handle.flush()
                        os.fsync(handle.fileno())
                    entries.append(entry)
                # Pass the cap explicitly: prune's default binds at definition
                # time in history.py and would ignore this module's value.
                kept = prune(entries, entry.queried_at, max_rows=HISTORY_MAX_ROWS)
                if len(kept) != len(entries):
                    self._write_history(path, kept)
                return self._include_legacy(kept, QuotaSource(provider, region, entry.account))
            except OSError as exc:
                raise CacheError(f"无法写入用量历史：{path.name}") from exc

    def load_history(
        self, provider: str, account: str | None = None, limit: int = 2000, *, region: str = DEFAULT_REGION
    ) -> list[HistoryEntry]:
        """Newest observations for a provider, optionally one account only.

        Malformed rows are skipped, never fatal: a torn tail from a crash must
        not hide the healthy rows before it.
        """
        path = self.history_path(provider, region)
        with self._io_lock:
            try:
                entries = self._read_history(path, account)
            except OSError as exc:
                raise CacheError(f"无法读取用量历史：{path.name}") from exc
            if account:
                entries = self._include_legacy(entries, QuotaSource(provider, region, account))
            return entries[-limit:] if limit > 0 else []

    def _read_history(self, path: Path, account: str | None = None) -> list[HistoryEntry]:
        try:
            # errors="replace": invalid UTF-8 bytes become replacement chars
            # and parse_line skips that row, instead of poisoning the read.
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                lines = handle.readlines()
        except FileNotFoundError:
            if path.parent.exists() and not path.parent.is_dir():
                # A path component is a regular file. POSIX raises
                # NotADirectoryError here; Windows maps the same fault to
                # FileNotFoundError, so re-raise to keep the CacheError
                # contract identical across platforms.
                raise
            return []
        entries = []
        for line in lines:
            entry = parse_line(line)
            if entry is not None and (account is None or entry.account == account):
                entries.append(entry)
        return entries

    def _write_history(self, path: Path, entries: list[HistoryEntry]) -> None:
        # Unique temp name: a fixed ".tmp" would let concurrent writers (or a
        # crash leftover) clobber or block the rotation rewrite.
        try:
            descriptor, temporary_name = tempfile.mkstemp(
                dir=path.parent, prefix=f"{path.name}.", suffix=".tmp"
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                    for entry in entries:
                        handle.write(entry.to_line() + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                atomic_replace(temporary, path)
            except BaseException:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
        except OSError as exc:
            raise CacheError(f"无法写入用量历史：{path.name}") from exc

    @staticmethod
    def _safe_plan_account_id(account_id: str) -> str:
        try:
            return validate_account_id(account_id)
        except ValueError as exc:
            raise ConfigurationError(str(exc)) from exc

    def _load_scoped_credentials(self, safe_id: str) -> Credentials | None:
        try:
            if sys.platform == "darwin":
                pair = self._keyring.get_password(KEYRING_SERVICE, f"plan:{safe_id}:credentials")
                if pair is None:
                    return None
                record = json.loads(pair)
                return Credentials(record["ak"], record["sk"])
            ak = self._keyring.get_password(KEYRING_SERVICE, f"plan:{safe_id}:ak")
            sk = self._keyring.get_password(KEYRING_SERVICE, f"plan:{safe_id}:sk")
        except Exception as exc:
            raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
        if not ak or not sk:
            return None
        return Credentials(access_key_id=ak, secret_access_key=sk)

    def _save_scoped_credentials(self, credentials: Credentials, safe_id: str) -> None:
        try:
            if sys.platform == "darwin":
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
        try:
            if sys.platform == "darwin":
                pair = self._keyring.get_password(KEYRING_SERVICE, f"{provider}_credentials")
                if pair is not None:
                    record = json.loads(pair)
                    return Credentials(record["ak"], record["sk"])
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
        if get_provider(provider).auth_mode == "local_ls":
            return None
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
        if get_provider(provider).auth_mode == "local_ls" or credentials is None:
            return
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
        deleter = getattr(self._keyring, "delete_password", None)
        if not callable(deleter):
            return
        usernames: list[str] = (
            [f"plan:{safe_id}:credentials", f"plan:{safe_id}:ak", f"plan:{safe_id}:sk"]
            if include_scoped
            else []
        )
        if include_legacy and safe_id == default_account_id(provider):
            ak_name, sk_name = self._credential_entries(provider)
            if ak_name or sk_name:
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
        try:
            value = self._keyring.get_password(KEYRING_SERVICE, username)
        except Exception as exc:
            raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
        return value.strip() if isinstance(value, str) and value.strip() else None

    def save_inference_key(self, api_key: str, provider: str = DEFAULT_PROVIDER) -> None:
        username = get_provider(provider).inference_key_username
        secret = api_key.strip()
        if not secret:
            raise ConfigurationError("推理 API Key 不能为空")
        try:
            self._keyring.set_password(KEYRING_SERVICE, username, secret)
        except Exception as exc:
            raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc

    def load_claude_prefs(self, provider: str) -> ClaudeProviderPrefs:
        with self._io_lock:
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
        with self._io_lock:
            stored = self._read_json(self.claude_path) or {}
            existing = stored.get("providers")
            providers = dict(existing) if isinstance(existing, dict) else {}
            providers[provider] = prefs.to_dict()
            self._write_json(
                self.claude_path,
                {"schema_version": SCHEMA_VERSION, "providers": providers},
            )

    def load_model_catalog(self, provider: str) -> tuple[str, ...]:
        """Cached live model ids for a provider; empty when absent or corrupt.

        Non-secret by construction (model ids only), so unlike the inference key
        this lives in a plain JSON file. A malformed cache is ignored, never
        repaired by writing: the caller refetches and overwrites it.
        """
        with self._io_lock:
            value = self._read_json(self.models_path)
        if value is None:
            return ()
        try:
            if value.get("schema_version") != SCHEMA_VERSION:
                return ()
            providers = value.get("providers")
            if not isinstance(providers, dict):
                return ()
            entry = providers.get(provider)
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

    def save_model_catalog(self, provider: str, ids: tuple[str, ...]) -> None:
        get_provider(provider)  # reject an unknown id before touching the file
        with self._io_lock:
            stored = self._read_json(self.models_path) or {}
            existing = stored.get("providers")
            providers = dict(existing) if isinstance(existing, dict) else {}
            providers[provider] = {"ids": list(ids)}
            self._write_json(
                self.models_path,
                {"schema_version": SCHEMA_VERSION, "providers": providers},
            )

    def _read_json(self, path: Path) -> dict[str, Any] | None:
        try:
            with path.open("r", encoding="utf-8") as handle:
                value = json.load(handle)
        except FileNotFoundError:
            # A missing file is a normal first run, not a fault.
            return None
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            # Corrupt is different from missing: say so, instead of silently
            # resetting whatever this file backs.
            logger.warning("Could not read %s (%s); treating as absent", path.name, exc)
            return None
        if not isinstance(value, dict):
            logger.warning("Unexpected JSON shape in %s; treating as absent", path.name)
            return None
        return value

    def _write_json(self, path: Path, value: dict[str, Any], *,
                    commit: Callable[[Path, Path], bool | None] = atomic_replace) -> None:
        try:
            atomic_write_json(path, value, indent=2, fsync=True, commit=commit)
        except OSError as exc:
            raise CacheError(f"无法写入本地文件：{path.name}") from exc
