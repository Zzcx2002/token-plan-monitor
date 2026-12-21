"""Pure-JSON three-file configuration merger for OpenClaw.

Safely merges ``openclaw.json``, ``agents/<agent_id>/agent/auth-profiles.json``,
and (only when already present with the managed provider) ``models.json`` so
OpenClaw's ``models.mode = "merge"`` never shadows updated ``baseUrl``/``apiKey``
while leaving OAuth profiles and unrelated providers strictly untouched.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .atomic_io import atomic_write_bytes, backup_file, external_config_lock, guard_safe_config_path
from .claude_code import parse_validated_base_url
from .codex_cli import ENV_KEY_PATTERN
from .errors import ConfigurationError
from .hermes_cli import normalize_hermes_base_url
from .provider_constants import PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO

OPENCLAW_MANAGED_PROVIDERS: dict[str, str] = {
    PROVIDER_VOLCENGINE: "tpm-volcengine",
    PROVIDER_BAILIAN: "tpm-bailian",
    PROVIDER_XIAOMI_MIMO: "tpm-mimo",
}
OPENCLAW_CUSTOM_PROVIDER_ID = "tpm-custom"
OPENCLAW_MANAGED_PREFIX = "tpm-"
VALID_OPENCLAW_APIS: tuple[str, ...] = ("openai-completions", "openai-responses", "anthropic-messages")
VALID_OPENCLAW_AUTH_STYLES: tuple[str, ...] = ("api_key", "env_key")
_PROVIDER_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_AGENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class OpenClawConfigError(ConfigurationError):
    """An OpenClaw JSON configuration file could not be read or safely merged."""


@dataclass(frozen=True)
class OpenClawPaths:
    config_path: Path
    auth_profiles_path: Path
    models_path: Path
    state_dir: Path
    agent_id: str = "main"


@dataclass(frozen=True)
class OpenClawApplyRequest:
    provider: str
    provider_id: str
    provider_name: str
    base_url: str
    model: str
    api: str = "openai-completions"
    auth_style: str = "api_key"
    api_key: str = field(repr=False, default="")
    env_key: str = ""
    agent_id: str = "main"
    rewritten_from: str | None = None
    base_url_verified: bool = True


@dataclass(frozen=True)
class OpenClawApplyResult:
    paths: OpenClawPaths
    backup_paths: tuple[Path, ...]
    provider_id: str
    model: str
    api: str
    auth_style: str
    created: bool
    written_digest: str
    models_json_synced: bool = False
    restored_default: bool = False


def openclaw_provider_id(provider: str) -> str:
    return OPENCLAW_MANAGED_PROVIDERS.get(provider, OPENCLAW_CUSTOM_PROVIDER_ID)


def normalize_openclaw_base_url(raw: str, provider: str, api: str) -> tuple[str, str | None]:
    return normalize_hermes_base_url(raw, provider, "anthropic_messages" if api == "anthropic-messages" else "chat_completions")


def resolve_openclaw_paths(environ: Mapping[str, str], home: Path, *, agent_id: str = "main") -> OpenClawPaths:
    clean_agent = (agent_id or "main").strip() or "main"
    if not _AGENT_ID_RE.fullmatch(clean_agent):
        raise OpenClawConfigError(f"无效的 OpenClaw agent_id：{agent_id!r}")
    state_raw = (environ.get("OPENCLAW_STATE_DIR") or "").strip() or (environ.get("OPENCLAW_HOME") or "").strip()
    state_dir = Path(state_raw).expanduser() if state_raw else (home / ".openclaw")
    cfg_raw = (environ.get("OPENCLAW_CONFIG_PATH") or "").strip()
    config_path = Path(cfg_raw).expanduser() if cfg_raw else (state_dir / "openclaw.json")
    agent_dir = state_dir / "agents" / clean_agent / "agent"
    return OpenClawPaths(config_path, agent_dir / "auth-profiles.json", agent_dir / "models.json", state_dir, clean_agent)


def _read_json_file(path: Path, *, label: str) -> tuple[dict[str, Any] | None, bytes, str]:
    try:
        guard_safe_config_path(path)
    except OSError as exc:
        raise OpenClawConfigError(f"无法安全访问 OpenClaw {label} 路径") from exc
    if not path.exists():
        return None, b"", ""
    try:
        raw = path.read_bytes()
        parsed = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OpenClawConfigError(f"OpenClaw {label} JSON 语法损坏或不可读，已拒绝写入：{exc}") from exc
    if not isinstance(parsed, dict):
        raise OpenClawConfigError(f"OpenClaw {label} 顶层必须是 JSON 对象")
    return parsed, raw, hashlib.sha256(raw).hexdigest()


def read_openclaw_config(paths: OpenClawPaths) -> tuple[dict[str, Any], str, dict[str, Any] | None, dict[str, Any] | None]:
    cfg, _, digest = _read_json_file(paths.config_path, label="openclaw.json")
    auth, _, _ = _read_json_file(paths.auth_profiles_path, label="auth-profiles.json")
    models, _, _ = _read_json_file(paths.models_path, label="models.json")
    return (cfg if cfg is not None else {}), digest, auth, models


def _validate_request(req: OpenClawApplyRequest) -> None:
    if not req.provider_id or not _PROVIDER_ID_RE.fullmatch(req.provider_id):
        raise OpenClawConfigError(f"无效的 OpenClaw Provider ID：{req.provider_id!r}")
    if req.api not in VALID_OPENCLAW_APIS:
        raise OpenClawConfigError(f"不支持的 OpenClaw api 协议：{req.api}")
    if req.auth_style not in VALID_OPENCLAW_AUTH_STYLES:
        raise OpenClawConfigError(f"不支持的 OpenClaw 认证方式：{req.auth_style}")
    if not req.model.strip() or any(ord(c) < 32 or ord(c) == 127 for c in req.model):
        raise OpenClawConfigError("模型 ID 无效")
    parse_validated_base_url(req.base_url)
    if req.auth_style == "api_key":
        if not req.api_key.strip() or any(ord(c) < 32 or ord(c) == 127 for c in req.api_key):
            raise OpenClawConfigError("API Key 无效或包含控制字符")
    elif not req.env_key.strip() or ENV_KEY_PATTERN.fullmatch(req.env_key.strip()) is None:
        raise OpenClawConfigError("环境变量名格式无效")


def _ensure_dict(parent: dict[str, Any], key: str, label: str) -> dict[str, Any]:
    val = parent.setdefault(key, {})
    if not isinstance(val, dict):
        raise OpenClawConfigError(f"{label} 字段必须是 JSON 对象")
    return val


def _upsert_model_list(existing: Any, model_id: str) -> list[dict[str, Any]]:
    items, found = [], False
    if isinstance(existing, list):
        for entry in existing:
            if isinstance(entry, dict):
                cloned = copy.deepcopy(entry)
                if cloned.get("id") == model_id:
                    cloned.setdefault("name", model_id)
                    found = True
                items.append(cloned)
    if not found:
        items.append({"id": model_id, "name": model_id})
    return items


def plan_openclaw_patch(
    config_doc: Mapping[str, Any],
    auth_doc: Mapping[str, Any] | None,
    models_doc: Mapping[str, Any] | None,
    request: OpenClawApplyRequest,
) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None, tuple[str, ...]]:
    """Return patched ``(openclaw_doc, auth_doc_or_None, models_doc_or_None, change_lines)``."""
    _validate_request(request)
    pid, profile_key, model_ref = request.provider_id, f"{request.provider_id}:default", f"{request.provider_id}/{request.model}"
    cfg = copy.deepcopy(dict(config_doc))
    models_sec = _ensure_dict(cfg, "models", "openclaw.json models")
    if not isinstance(models_sec.get("mode"), str) or not models_sec["mode"].strip():
        models_sec["mode"] = "merge"
    prov_entry = _ensure_dict(_ensure_dict(models_sec, "providers", "models.providers"), pid, f"models.providers.{pid}")
    prov_entry["baseUrl"], prov_entry["api"], prov_entry["auth"] = request.base_url, request.api, "api-key"
    prov_entry["apiKey"] = request.api_key if request.auth_style == "api_key" else {"source": "env", "provider": "default", "id": request.env_key.strip()}
    prov_entry["models"] = _upsert_model_list(prov_entry.get("models"), request.model)

    defaults = _ensure_dict(_ensure_dict(cfg, "agents", "agents"), "defaults", "agents.defaults")
    if isinstance(defaults.get("model"), dict):
        defaults["model"]["primary"] = model_ref
    else:
        defaults["model"] = {"primary": model_ref}
    defaults_models = _ensure_dict(defaults, "models", "agents.defaults.models")
    if not isinstance(defaults_models.get(model_ref), dict):
        defaults_models[model_ref] = {}

    if request.auth_style == "api_key":
        _ensure_dict(_ensure_dict(cfg, "auth", "auth"), "profiles", "auth.profiles")[profile_key] = {"provider": pid, "mode": "api_key"}
    elif isinstance(cfg.get("auth"), dict) and isinstance(cfg["auth"].get("profiles"), dict):
        cfg["auth"]["profiles"].pop(profile_key, None)

    next_auth: dict[str, Any] | None = None
    if request.auth_style == "api_key":
        next_auth = copy.deepcopy(dict(auth_doc)) if auth_doc is not None else {"version": 1, "profiles": {}}
        next_auth.setdefault("version", 1)
        _ensure_dict(next_auth, "profiles", "auth-profiles.json profiles")[profile_key] = {"type": "api_key", "provider": pid, "key": request.api_key}
    elif auth_doc is not None and isinstance(auth_doc.get("profiles"), Mapping) and profile_key in auth_doc["profiles"]:
        next_auth = copy.deepcopy(dict(auth_doc))
        next_auth["profiles"].pop(profile_key, None)

    next_models: dict[str, Any] | None = None
    if models_doc is not None and isinstance(models_doc.get("providers"), Mapping) and pid in models_doc["providers"]:
        next_models = copy.deepcopy(dict(models_doc))
        me = _ensure_dict(next_models["providers"], pid, f"models.json providers.{pid}")
        me["baseUrl"], me["api"], me["models"] = request.base_url, request.api, _upsert_model_list(me.get("models"), request.model)
        if request.auth_style == "api_key":
            me["apiKey"] = request.api_key
        else:
            me.pop("apiKey", None)

    changes = [
        f"models.mode = {models_sec['mode']}（保留合并模式）",
        f"models.providers.{pid}.baseUrl = {request.base_url}",
        f"models.providers.{pid}.api = {request.api}",
        f"agents.defaults.model.primary = {model_ref}",
        f"认证：直写 API Key 并同步 auth-profiles.json[{profile_key}]（已隐藏）" if request.auth_style == "api_key" else f"认证：env SecretRef（{request.env_key.strip()}）",
    ]
    if next_models is not None:
        changes.append(f"同步更新已存在的 models.json[{pid}]，防止 merge 模式旧值遮蔽")
    changes.append("严禁修改 OAuth profile（如 openai-codex:default）及无关供应商")
    return cfg, next_auth, next_models, tuple(changes)


def _encode_json(doc: Mapping[str, Any]) -> bytes:
    return (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _commit_openclaw_writes(
    writes: list[tuple[Path, bytes | None, bytes]],
    now_ts: float,
    *,
    action_label: str,
) -> tuple[Path, ...]:
    for tp, _, _ in writes:
        guard_safe_config_path(tp)
    backups: list[Path] = []
    written: list[tuple[Path, bytes | None]] = []
    for tp, old_raw, new_raw in writes:
        try:
            if old_raw and (bp := backup_file(tp, now_ts, content=old_raw)) is not None:
                backups.append(bp)
            tp.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(tp, new_raw, mode=0o600, fsync=True)
            written.append((tp, old_raw))
        except OSError as exc:
            rollback_failed: list[str] = []
            for prev_path, prev_raw in reversed(written):
                try:
                    if prev_raw is None:
                        prev_path.unlink(missing_ok=True)
                    else:
                        atomic_write_bytes(prev_path, prev_raw, mode=0o600, fsync=True)
                except OSError as rb_exc:
                    rollback_failed.append(f"{prev_path.name}({rb_exc})")
            if not written:
                rb_msg = "此前无已落盘文件"
            elif rollback_failed:
                rb_msg = f"已尝试逆序回滚 {len(written)} 个文件，以下文件回滚失败：{', '.join(rollback_failed)}"
            else:
                rb_msg = f"已逆序回滚此前写入的 {len(written)} 个文件"
            bp_msg = f"；备份文件：{', '.join(str(p) for p in backups)}" if backups else ""
            raise OpenClawConfigError(f"{action_label}失败（{tp.name}）：{exc}；{rb_msg}{bp_msg}") from exc
    return tuple(backups)


def apply_openclaw_config(paths: OpenClawPaths, request: OpenClawApplyRequest, *, expected_version: str | None = None, now: float | None = None) -> OpenClawApplyResult:
    now_ts = time.time() if now is None else now
    try:
        with external_config_lock(paths.config_path):
            cfg, cfg_raw, digest = _read_json_file(paths.config_path, label="openclaw.json")
            if expected_version is not None and expected_version != digest:
                raise OpenClawConfigError("OpenClaw 配置文件刚刚被其他程序修改，请重新确认后再写入")
            auth, auth_raw, _ = _read_json_file(paths.auth_profiles_path, label="auth-profiles.json")
            models, models_raw, _ = _read_json_file(paths.models_path, label="models.json")
            next_cfg, next_auth, next_models, _ = plan_openclaw_patch(cfg or {}, auth, models, request)
            writes: list[tuple[Path, bytes | None, bytes]] = [
                (paths.config_path, cfg_raw if cfg is not None else None, _encode_json(next_cfg)),
            ]
            if next_auth is not None:
                writes.append((paths.auth_profiles_path, auth_raw if auth is not None else None, _encode_json(next_auth)))
            if next_models is not None:
                writes.append((paths.models_path, models_raw if models is not None else None, _encode_json(next_models)))
            backups = _commit_openclaw_writes(writes, now_ts, action_label="写入 OpenClaw 配置文件")
            return OpenClawApplyResult(
                paths, backups, request.provider_id, request.model, request.api, request.auth_style,
                cfg is None, hashlib.sha256(writes[0][2]).hexdigest(), models_json_synced=next_models is not None,
            )
    except OpenClawConfigError:
        raise
    except OSError as exc:
        raise OpenClawConfigError(f"写入 OpenClaw 配置文件失败：{exc}") from exc


def _is_managed_ref(ref: Any) -> bool:
    return isinstance(ref, str) and ref.startswith(OPENCLAW_MANAGED_PREFIX) and "/" in ref


def restore_openclaw_default(paths: OpenClawPaths, *, expected_version: str | None = None, now: float | None = None) -> OpenClawApplyResult:
    now_ts = time.time() if now is None else now
    try:
        with external_config_lock(paths.config_path):
            cfg, cfg_raw, digest = _read_json_file(paths.config_path, label="openclaw.json")
            if expected_version is not None and expected_version != digest:
                raise OpenClawConfigError("OpenClaw 配置文件刚刚被其他程序修改，请重新确认后再操作")
            auth, auth_raw, _ = _read_json_file(paths.auth_profiles_path, label="auth-profiles.json")
            models, models_raw, _ = _read_json_file(paths.models_path, label="models.json")
            writes: list[tuple[Path, bytes | None, bytes]] = []
            if cfg is not None:
                c = copy.deepcopy(cfg)
                if isinstance(c.get("models"), dict) and isinstance(c["models"].get("providers"), dict):
                    for k in [k for k in c["models"]["providers"] if k.startswith(OPENCLAW_MANAGED_PREFIX)]:
                        c["models"]["providers"].pop(k, None)
                if isinstance(c.get("auth"), dict) and isinstance(c["auth"].get("profiles"), dict):
                    for k in [k for k in c["auth"]["profiles"] if k.startswith(OPENCLAW_MANAGED_PREFIX)]:
                        c["auth"]["profiles"].pop(k, None)
                defaults = c.get("agents", {}).get("defaults") if isinstance(c.get("agents"), dict) else None
                if isinstance(defaults, dict):
                    if isinstance(defaults.get("models"), dict):
                        for k in [k for k in defaults["models"] if _is_managed_ref(k)]:
                            defaults["models"].pop(k, None)
                    mc = defaults.get("model")
                    if isinstance(mc, dict) and _is_managed_ref(mc.get("primary")):
                        raw_fbs = mc.get("fallbacks")
                        fbs: list[Any] = raw_fbs if isinstance(raw_fbs, list) else []
                        fb = next((f for f in fbs if isinstance(f, str) and not _is_managed_ref(f)), None)
                        if fb:
                            mc["primary"] = fb
                        else:
                            mc.pop("primary", None)
                if c != cfg:
                    writes.append((paths.config_path, cfg_raw, _encode_json(c)))
            for doc, raw, tp, key in ((auth, auth_raw, paths.auth_profiles_path, "profiles"), (models, models_raw, paths.models_path, "providers")):
                if doc is not None and isinstance(doc.get(key), dict):
                    managed = [k for k in doc[key] if k.startswith(OPENCLAW_MANAGED_PREFIX)]
                    if managed:
                        cloned = copy.deepcopy(doc)
                        for k in managed:
                            cloned[key].pop(k, None)
                        writes.append((tp, raw, _encode_json(cloned)))
            backups = _commit_openclaw_writes(writes, now_ts, action_label="恢复 OpenClaw 默认配置") if writes else ()
            out_digest = hashlib.sha256(writes[0][2]).hexdigest() if writes and writes[0][0] == paths.config_path else digest
            return OpenClawApplyResult(
                paths, backups, "", "", "", "", False, out_digest,
                models_json_synced=any(p == paths.models_path for p, _, _ in writes), restored_default=True,
            )
    except OpenClawConfigError:
        raise
    except OSError as exc:
        raise OpenClawConfigError(f"恢复 OpenClaw 默认配置失败：{exc}") from exc
