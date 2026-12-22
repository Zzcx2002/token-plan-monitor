"""OS credential vault backend selection and secret I/O."""
from __future__ import annotations

import json
import logging
import sys
import threading
from collections.abc import Callable
from typing import Any

import keyring

from ..providers import get_provider
from .models import (
    DEFAULT_PROVIDER,
    ConfigurationError,
    Credentials,
    is_keyless_auth_mode,
)
from .plan_profiles import default_account_id, validate_account_id
from .secrets_keys import KEYRING_SERVICE

logger = logging.getLogger(__name__)


class _UnavailableKeyring:
    """Fallback stub that refuses credential I/O instead of using plaintext."""

    def __init__(self, reason: str):
        self.reason = reason

    def get_password(self, service: str, username: str) -> None:
        raise RuntimeError(self.reason)

    def set_password(self, service: str, username: str, value: str) -> None:
        raise RuntimeError(self.reason)


def select_keyring_backend() -> tuple[Any, str]:
    """Explicitly select the OS credential vault; never silently fall back to plaintext."""
    if sys.platform == "darwin":
        try:
            from .macos_keychain import AtomicKeyring

            return AtomicKeyring(), "macOS 钥匙串"
        except Exception as exc:
            # Explicitly returns an unavailable-backend error object for caller handling.
            return _UnavailableKeyring(f"macOS 钥匙串不可用：{exc}"), "macOS 钥匙串"
    if sys.platform == "win32":
        try:
            from keyring.backends.Windows import WinVaultKeyring

            return WinVaultKeyring(), "Windows 凭据管理器"
        except Exception as exc:
            # Explicitly returns an unavailable-backend error object for caller handling.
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


class CredentialVault:
    """Thread-safe secret storage backed by the OS keyring."""

    def __init__(
        self,
        *,
        keyring_backend: Any = None,
        lock_getter: Callable[[str], Any] | None = None,
        backend_selector: Callable[[], tuple[Any, str]] = select_keyring_backend,
    ) -> None:
        self._lock_getter = lock_getter
        self._fallback_lock = threading.RLock()
        if keyring_backend is None:
            self._keyring, self.credential_store_name = backend_selector()
        else:
            self._keyring = keyring_backend
            self.credential_store_name = (
                "macOS 钥匙串"
                if sys.platform == "darwin"
                else "Windows 凭据管理器"
                if sys.platform == "win32"
                else "系统凭据库"
            )

    def _vault_lock(self) -> Any:
        return self._lock_getter("vault") if self._lock_getter is not None else self._fallback_lock

    @staticmethod
    def _safe_plan_account_id(account_id: str) -> str:
        try:
            return validate_account_id(account_id)
        except ValueError as exc:
            raise ConfigurationError(str(exc)) from exc

    @staticmethod
    def _credential_entries(provider: str) -> tuple[str, str]:
        spec = get_provider(provider)
        return spec.access_key_username, spec.secret_key_username

    def _load_scoped_credentials(self, safe_id: str) -> Credentials | None:
        with self._vault_lock():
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
        with self._vault_lock():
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
        with self._vault_lock():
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
        with self._vault_lock():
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
        with self._vault_lock():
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
        with self._vault_lock():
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

    def load_inference_key(
        self, provider: str = DEFAULT_PROVIDER, *, account_id: str | None = None
    ) -> str | None:
        """Read the vault entry holding the inference key, if any.

        When ``account_id`` is provided, reads ``plan_inference:{account_id}`` first
        and falls back read-only to the legacy ``{provider}_inference_api_key`` slot
        only for ``account_id is None`` or ``default_account_id(provider)``.
        """
        username = get_provider(provider).inference_key_username
        if not username:
            raise ConfigurationError(f"{provider} 不支持推理 API Key")
        safe_id = self._safe_plan_account_id(account_id) if account_id else None
        with self._vault_lock():
            try:
                if safe_id is not None:
                    scoped = self._keyring.get_password(KEYRING_SERVICE, f"plan_inference:{safe_id}")
                    if isinstance(scoped, str) and scoped.strip():
                        return scoped.strip()
                    if safe_id != default_account_id(provider):
                        return None
                value = self._keyring.get_password(KEYRING_SERVICE, username)
            except Exception as exc:
                raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
        return value.strip() if isinstance(value, str) and value.strip() else None

    def save_inference_key(
        self,
        api_key: str,
        provider: str = DEFAULT_PROVIDER,
        *,
        account_id: str | None = None,
    ) -> None:
        username = get_provider(provider).inference_key_username
        if not username:
            raise ConfigurationError(f"{provider} 不支持推理 API Key")
        secret = api_key.strip()
        if not secret:
            raise ConfigurationError("推理 API Key 不能为空")
        slot = f"plan_inference:{self._safe_plan_account_id(account_id)}" if account_id else username
        with self._vault_lock():
            try:
                self._keyring.set_password(KEYRING_SERVICE, slot, secret)
            except Exception as exc:
                raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc
