from __future__ import annotations

import json
import logging
import math
import os
import sys
import tempfile
import threading
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import keyring
from .paths import data_directory

from .agent_activity import AgentPreferences
from .appearance import AppearancePreferences
from .history import (
    HISTORY_MAX_ROWS,
    HistoryEntry,
    QuotaSource,
    parse_line,
    prune,
    should_append,
)
from .metered_models import (
    ACCOUNT_ID_PATTERN,
    METERED_MAX_EVENTS_PER_MONTH_FILE,
    METERED_RETENTION_DAYS,
    METERED_SCHEMA_VERSION,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    OfficialDailyBill,
)
from .metered_pricing import ModelPriceRule

from .models import (
    DEFAULT_PROVIDER,
    DEFAULT_REGION,
    validate_region,
    MODEL_ID_PATTERN,
    SCHEMA_VERSION,
    CacheError,
    ClaudeProviderPrefs,
    ConfigurationError,
    Credentials,
    Settings,
    UsageSnapshot,
    WidgetPreferences,
)
from .providers import get_provider

logger = logging.getLogger(__name__)

DEFAULT_DATA_DIR = data_directory()
KEYRING_SERVICE = "TokenPlanMonitor"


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
        from .macos.keychain import AtomicKeyring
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


class Storage:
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

    def save_snapshot(self, snapshot: UsageSnapshot, source: QuotaSource, *, commit=os.replace) -> None:
        with self._io_lock:
            self._write_json(self.snapshot_path(source), {
                "schema_version": SCHEMA_VERSION, "source": asdict(source), "snapshot": snapshot.to_dict(),
            }, commit=commit)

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
                    (item for item in reversed(entries) if item.account == entry.account),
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
                os.replace(temporary, path)
            except BaseException:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
        except OSError as exc:
            raise CacheError(f"无法写入用量历史：{path.name}") from exc

    def load_credentials(self, provider: str = DEFAULT_PROVIDER) -> Credentials | None:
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

    def save_credentials(
        self, credentials: Credentials, provider: str = DEFAULT_PROVIDER
    ) -> None:
        """Commit a macOS pair as one vault item, with read-only legacy fallback."""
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

    # ------------------------------------------------------------------
    # Pay-as-you-go (metered) preferences, pricing overrides, ledgers & secrets
    # ------------------------------------------------------------------

    def load_metered_preferences(self) -> MeteredPreferences:
        with self._io_lock:
            value = self._read_json(self.metered_path)
        if value is None:
            return MeteredPreferences()
        try:
            if value.get("schema_version") != METERED_SCHEMA_VERSION:
                raise ConfigurationError("按量配置版本不兼容")
            return MeteredPreferences.from_dict(value)
        except (ConfigurationError, KeyError, TypeError, ValueError) as exc:
            logger.warning("Could not load metered preferences (%s); using defaults", exc)
            return MeteredPreferences()

    def save_metered_preferences(self, preferences: MeteredPreferences) -> None:
        with self._io_lock:
            self._write_json(self.metered_path, preferences.to_dict())

    def load_pricing_overrides(self) -> tuple[ModelPriceRule, ...]:
        with self._io_lock:
            value = self._read_json(self.metered_pricing_path)
        if value is None or value.get("schema_version") != METERED_SCHEMA_VERSION:
            return ()
        raw_rules = value.get("rules")
        if not isinstance(raw_rules, list):
            return ()
        rules: list[ModelPriceRule] = []
        for item in raw_rules:
            try:
                rules.append(ModelPriceRule.from_dict(item))
            except (KeyError, TypeError, ValueError):
                continue
        return tuple(rules)

    def save_pricing_overrides(self, rules: tuple[ModelPriceRule, ...] | list[ModelPriceRule]) -> None:
        with self._io_lock:
            self._write_json(
                self.metered_pricing_path,
                {
                    "schema_version": METERED_SCHEMA_VERSION,
                    "rules": [rule.to_dict() for rule in rules],
                },
            )

    def _safe_account_id(self, account_id: str) -> str:
        clean = (account_id or "").strip()
        if ACCOUNT_ID_PATTERN.fullmatch(clean) is None:
            raise ConfigurationError("按量账号 ID 格式无效")
        return clean

    def _metered_events_dir(self) -> Path:
        return self.metered_dir / "events"

    def _metered_bills_dir(self) -> Path:
        return self.metered_dir / "bills"

    def append_metered_event(self, event: MeteredLedgerEvent) -> None:
        account_id = self._safe_account_id(event.account_id)
        month_tag = event.timestamp.astimezone(UTC).strftime("%Y-%m")
        path = self._metered_events_dir() / f"{account_id}.{month_tag}.jsonl"
        with self._io_lock:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(event.to_line() + "\n")
                    handle.flush()
            except OSError as exc:
                raise CacheError(f"无法写入按量计量事件：{path.name}") from exc
            count = self._metered_append_counts.get(path, 0) + 1
            self._metered_append_counts[path] = count
            need_prune = count >= 200
            if not need_prune:
                try:
                    need_prune = path.stat().st_size >= 4 * 1024 * 1024
                except OSError:
                    need_prune = False
            if need_prune:
                self._metered_append_counts[path] = 0
                self._prune_metered_events_if_needed(path, event.timestamp)

    def _prune_metered_events_if_needed(self, path: Path, now: datetime) -> None:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                lines = handle.readlines()
        except OSError:
            return
        if len(lines) <= METERED_MAX_EVENTS_PER_MONTH_FILE:
            return
        cutoff = now - timedelta(days=METERED_RETENTION_DAYS)
        kept: list[MeteredLedgerEvent] = []
        for line in lines:
            ev = MeteredLedgerEvent.from_line(line)
            if ev is not None and ev.timestamp >= cutoff:
                kept.append(ev)
        kept = kept[-METERED_MAX_EVENTS_PER_MONTH_FILE:]
        try:
            descriptor, tmp_name = tempfile.mkstemp(
                dir=path.parent, prefix=f"{path.name}.", suffix=".tmp"
            )
            tmp = Path(tmp_name)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                    for ev in kept:
                        handle.write(ev.to_line() + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, path)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
        except OSError:
            logger.warning("Could not rotate metered event log %s", path.name)

    def load_metered_events(
        self,
        account_id: str | None = None,
        *,
        since: datetime | None = None,
    ) -> list[MeteredLedgerEvent]:
        events_dir = self._metered_events_dir()
        with self._io_lock:
            if not events_dir.is_dir():
                return []
            if account_id is not None:
                safe_id = self._safe_account_id(account_id)
                paths = sorted(events_dir.glob(f"{safe_id}.*.jsonl"))
            else:
                paths = sorted(events_dir.glob("*.jsonl"))
            rows: list[MeteredLedgerEvent] = []
            for path in paths:
                try:
                    with path.open("r", encoding="utf-8", errors="replace") as handle:
                        for line in handle:
                            ev = MeteredLedgerEvent.from_line(line)
                            if ev is None:
                                continue
                            if since is not None and ev.timestamp < since:
                                continue
                            rows.append(ev)
                except OSError:
                    continue
        rows.sort(key=lambda e: e.timestamp)
        return rows

    def save_official_bills(
        self,
        account_id: str,
        bills: tuple[OfficialDailyBill, ...] | list[OfficialDailyBill],
        *,
        balance: MeteredBalance | None = None,
    ) -> None:
        safe_id = self._safe_account_id(account_id)
        path = self._metered_bills_dir() / f"{safe_id}.json"
        payload: dict[str, Any] = {
            "schema_version": METERED_SCHEMA_VERSION,
            "account_id": safe_id,
            "bills": [b.to_dict() for b in bills],
            "balance": balance.to_dict() if balance is not None else None,
        }
        with self._io_lock:
            self._write_json(path, payload)

    def load_official_bills(
        self, account_id: str
    ) -> tuple[list[OfficialDailyBill], MeteredBalance | None]:
        safe_id = self._safe_account_id(account_id)
        path = self._metered_bills_dir() / f"{safe_id}.json"
        with self._io_lock:
            value = self._read_json(path)
        if value is None or value.get("schema_version") != METERED_SCHEMA_VERSION:
            return [], None
        bills: list[OfficialDailyBill] = []
        for item in value.get("bills") or []:
            try:
                bills.append(OfficialDailyBill.from_dict(item))
            except (KeyError, TypeError, ValueError):
                continue
        balance: MeteredBalance | None = None
        raw_balance = value.get("balance")
        if isinstance(raw_balance, dict):
            try:
                balance = MeteredBalance.from_dict(raw_balance)
            except (KeyError, TypeError, ValueError):
                balance = None
        return bills, balance

    def load_metered_secret(self, account_id: str, kind: str) -> str | None:
        safe_id = self._safe_account_id(account_id)
        if kind not in ("api_key", "access_key_id", "secret_access_key"):
            raise ConfigurationError("未知的按量凭据类型")
        username = f"metered:{safe_id}:{kind}"
        try:
            value = self._keyring.get_password(KEYRING_SERVICE, username)
        except Exception as exc:
            raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
        return value.strip() if isinstance(value, str) and value.strip() else None

    def save_metered_secret(self, account_id: str, kind: str, value: str) -> None:
        safe_id = self._safe_account_id(account_id)
        if kind not in ("api_key", "access_key_id", "secret_access_key"):
            raise ConfigurationError("未知的按量凭据类型")
        secret = (value or "").strip()
        if not secret:
            raise ConfigurationError("按量凭据不能为空")
        username = f"metered:{safe_id}:{kind}"
        try:
            self._keyring.set_password(KEYRING_SERVICE, username, secret)
        except Exception as exc:
            raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc

    def delete_metered_secrets(self, account_id: str) -> None:
        safe_id = self._safe_account_id(account_id)
        deleter = getattr(self._keyring, "delete_password", None)
        if not callable(deleter):
            return
        for kind in ("api_key", "access_key_id", "secret_access_key"):
            username = f"metered:{safe_id}:{kind}"
            try:
                deleter(KEYRING_SERVICE, username)
            except Exception:
                # Missing entry is normal during cleanup.
                continue

    def delete_metered_account_data(self, account_id: str) -> None:
        safe_id = self._safe_account_id(account_id)
        with self._io_lock:
            bill_path = self._metered_bills_dir() / f"{safe_id}.json"
            try:
                bill_path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not delete official bill cache %s", bill_path.name)
            events_dir = self._metered_events_dir()
            if events_dir.is_dir():
                for path in events_dir.glob(f"{safe_id}.*.jsonl"):
                    self._metered_append_counts.pop(path, None)
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        logger.warning("Could not delete metered event log %s", path.name)

    def load_metered_proxy_token(self) -> str | None:
        username = "metered:__proxy__:token"
        try:
            value = self._keyring.get_password(KEYRING_SERVICE, username)
        except Exception as exc:
            raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
        return value.strip() if isinstance(value, str) and value.strip() else None

    def save_metered_proxy_token(self, token: str) -> None:
        secret = (token or "").strip()
        if not secret:
            raise ConfigurationError("本地代理令牌不能为空")
        username = "metered:__proxy__:token"
        try:
            self._keyring.set_password(KEYRING_SERVICE, username, secret)
        except Exception as exc:
            raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc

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
                    commit: Callable[[Path, Path], bool | None] = os.replace) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Unique temp name, same rationale as _write_history.
            descriptor, temporary_name = tempfile.mkstemp(
                dir=path.parent, prefix=f"{path.name}.", suffix=".tmp"
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                    json.dump(value, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                if commit(temporary, path) is False:
                    temporary.unlink()
            except BaseException:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
        except OSError as exc:
            raise CacheError(f"无法写入本地文件：{path.name}") from exc
