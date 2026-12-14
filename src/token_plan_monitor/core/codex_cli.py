"""Write provider + model choices into the local Codex CLI configuration (config.toml).

Pure and path-explicit: never reads home/env internally, never touches
``~/.codex/auth.json`` (so ChatGPT OAuth sessions stay intact), preserves user
comments and unrelated sections like ``notify`` and ``[mcp_servers.*]``, and
verifies every patched document via ``tomllib.loads`` before atomic write.
"""
from __future__ import annotations

import hashlib
import re
import time
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .atomic_io import (
    atomic_write_bytes,
    backup_file,
    external_config_lock,
    guard_safe_config_path,
)
from .claude_code import url_transport_error
from .models import (
    PROVIDER_BAILIAN,
    PROVIDER_VOLCENGINE,
    PROVIDER_XIAOMI_MIMO,
    ConfigurationError,
)

ARK_CODEX_PLAN_URLS = {
    "agent_plan": "https://ark.cn-beijing.volces.com/api/plan/v3",
    "coding_plan": "https://ark.cn-beijing.volces.com/api/coding/v3",
}
BAILIAN_CODEX_PLAN_URLS = {
    "token_plan": "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
    "coding_plan": "https://coding.dashscope.aliyuncs.com/v1",
}
BAILIAN_CODEX_WIRE_APIS = {
    "token_plan": "responses",
    "coding_plan": "chat",
}
MIMO_CODEX_HOSTS = (
    "token-plan-cn.xiaomimimo.com",
    "token-plan-sgp.xiaomimimo.com",
    "token-plan-ams.xiaomimimo.com",
)
_MANAGED_PROVIDER_IDS = frozenset(("volcengine", "bailian", "mimo"))

VALID_WIRE_APIS = ("responses", "chat")
VALID_AUTH_STYLES = ("bearer", "env_key")
VALID_REASONING_EFFORTS = ("", "low", "medium", "high")
ENV_KEY_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")

_MANAGED_PROVIDER_KEYS = frozenset(
    ("name", "base_url", "wire_api", "requires_openai_auth", "experimental_bearer_token", "env_key")
)


class CodexConfigError(ConfigurationError):
    """A Codex CLI configuration file could not be read or safely rewritten."""


@dataclass(frozen=True)
class CodexApplyRequest:
    provider: str
    provider_id: str
    provider_name: str
    base_url: str
    model: str
    wire_api: str = "responses"
    auth_style: str = "bearer"
    api_key: str = field(repr=False, default="")
    env_key: str = ""
    reasoning_effort: str = ""
    rewritten_from: str | None = None
    base_url_verified: bool = True


@dataclass(frozen=True)
class CodexApplyResult:
    config_path: Path
    backup_path: Path | None
    provider_id: str
    model: str
    wire_api: str
    auth_style: str
    created: bool
    written_digest: str
    restored_default: bool = False


def resolve_codex_config_path(environ: Mapping[str, str], home: Path) -> Path:
    """Resolve ``$CODEX_HOME/config.toml`` or ``~/.codex/config.toml``."""
    raw = (environ.get("CODEX_HOME") or "").strip()
    root = Path(raw).expanduser() if raw else (home / ".codex")
    return root / "config.toml"


def metered_proxy_openai_url(port: int, account_id: str) -> str:
    """Return the local loopback OpenAI-compatible proxy URL for one metered account."""
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        raise ConfigurationError("本地代理端口无效")
    clean = (account_id or "").strip()
    if not clean:
        raise ConfigurationError("按量账号 ID 不能为空")
    return f"http://127.0.0.1:{port}/p/{clean}/v1"


def codex_provider_for_base_url(base_url: str) -> str | None:
    """Recognize official Codex-compatible hosts while allowing custom proxy URLs."""
    try:
        host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None
    if host.endswith(".volces.com") and (host.startswith("ark.") or host == "ark.cn-beijing.volces.com"):
        return PROVIDER_VOLCENGINE
    if host.endswith((".aliyuncs.com", ".qianwenaiapi.com")) and (
        host.startswith(("token-plan.", "dashscope.", "dashscope-", "coding.", "coding-"))
        or ".dashscope." in host
        or ".maas." in host
    ):
        return PROVIDER_BAILIAN
    if host in MIMO_CODEX_HOSTS or host == "api.xiaomimimo.com":
        return PROVIDER_XIAOMI_MIMO
    return None


def normalize_codex_base_url(raw: str, provider: str) -> tuple[str, str | None]:
    """Validate and normalize an OpenAI/Responses base URL for Codex CLI."""
    trimmed = (raw or "").strip().rstrip("/")
    if not trimmed:
        raise ConfigurationError("Base URL 不能为空")
    if any(ch.isspace() for ch in trimmed):
        raise ConfigurationError("Base URL 不能包含空格")
    try:
        parsed = urlsplit(trimmed)
        _ = parsed.port
    except ValueError as exc:
        raise ConfigurationError("Base URL 格式或端口无效") from exc

    transport_error = url_transport_error(parsed)
    if transport_error is not None:
        raise ConfigurationError(transport_error)
    if parsed.query or parsed.fragment or "?" in trimmed or "#" in trimmed:
        raise ConfigurationError("Base URL 不能包含查询参数或锚点")
    if not parsed.netloc:
        raise ConfigurationError("Base URL 缺少主机名")

    recognized = codex_provider_for_base_url(trimmed)
    if recognized is not None and recognized != provider:
        raise ConfigurationError("Base URL 与所选服务商不匹配")

    path = parsed.path.rstrip("/")
    rewritten_from: str | None = None
    if (
        parsed.hostname in ("127.0.0.1", "localhost")
        and path.startswith("/p/")
        and path.endswith("/v1")
    ):
        return trimmed, None

    for suffix in ("/responses", "/chat/completions"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            rewritten_from = raw.strip()
            break

    host = (parsed.hostname or "").lower()
    if provider == PROVIDER_XIAOMI_MIMO and (host in MIMO_CODEX_HOSTS or host == "api.xiaomimimo.com"):
        if path in ("", "/anthropic"):
            path = "/v1"
            rewritten_from = raw.strip()
    elif provider == PROVIDER_BAILIAN and recognized == PROVIDER_BAILIAN:
        if path in ("", "/apps/anthropic"):
            path = "/v1" if host.startswith("coding") else "/compatible-mode/v1"
            rewritten_from = raw.strip()

    normalized = urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))
    return normalized, rewritten_from


def _toml_quote(value: str) -> str:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise CodexConfigError("配置值包含非法控制字符")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _digest_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _read_codex_bytes(path: Path) -> tuple[dict[str, Any], str, bytes, str]:
    try:
        guard_safe_config_path(path)
    except OSError as exc:
        raise CodexConfigError("无法安全访问 Codex 配置文件路径") from exc
    if not path.exists():
        return {}, "", b"", ""
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        raise CodexConfigError("无法读取 Codex 配置文件") from exc
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CodexConfigError("Codex 配置文件不是有效的 UTF-8 文本") from exc
    try:
        parsed = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise CodexConfigError(f"Codex 配置文件 TOML 语法无效：{exc}") from exc
    if not isinstance(parsed, dict):
        raise CodexConfigError("Codex 配置文件顶层必须是 TOML 表")
    return parsed, text, raw_bytes, _digest_bytes(raw_bytes)


def read_codex_document_version(path: Path) -> tuple[dict[str, Any], str, str]:
    """Read and parse ``config.toml``, returning ``(doc, text, sha256_or_empty)``."""
    parsed, text, _raw, digest = _read_codex_bytes(path)
    return parsed, text, digest


def _advance_toml_scan_state(
    line: str,
    *,
    triple_quote: str | None,
    bracket_depth: int,
) -> tuple[str | None, int]:
    """Track multiline triple-quoted strings and bracket depth across TOML lines."""
    i = 0
    n = len(line)
    in_single: str | None = None
    while i < n:
        ch = line[i]
        if triple_quote is not None:
            if line.startswith(triple_quote, i):
                triple_quote = None
                i += 3
                continue
            if triple_quote == '"""' and ch == "\\":
                i += 2
                continue
            i += 1
            continue
        if in_single is not None:
            if in_single == '"' and ch == "\\":
                i += 2
                continue
            if ch == in_single:
                in_single = None
            i += 1
            continue
        if ch == "#":
            break
        if line.startswith('"""', i) or line.startswith("'''", i):
            triple_quote = line[i : i + 3]
            i += 3
            continue
        if ch in ('"', "'"):
            in_single = ch
            i += 1
            continue
        if ch in ("[", "{"):
            bracket_depth += 1
        elif ch in ("]", "}") and bracket_depth > 0:
            bracket_depth -= 1
        i += 1
    return triple_quote, bracket_depth


def _parse_table_header_path(line: str) -> tuple[str, ...] | None:
    stripped = line.lstrip()
    if not stripped.startswith("["):
        return None
    try:
        parsed = tomllib.loads(f"{stripped}\n")
    except tomllib.TOMLDecodeError:
        return None
    parts: list[str] = []
    cur: Any = parsed
    while isinstance(cur, dict) and len(cur) == 1:
        k, v = next(iter(cur.items()))
        parts.append(k)
        cur = v
    if isinstance(cur, list) and len(cur) == 1 and isinstance(cur[0], dict):
        # [[array.of.tables]]
        if not cur[0]:
            return tuple(parts)
    if isinstance(cur, dict) and not cur:
        return tuple(parts)
    return tuple(parts) if parts else None


def _parse_assignment_key(line: str) -> str | None:
    stripped = line.lstrip()
    if not stripped or stripped.startswith(("#", "[")):
        return None
    in_quote: str | None = None
    eq_idx = -1
    i = 0
    while i < len(stripped):
        ch = stripped[i]
        if in_quote is not None:
            if in_quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
        else:
            if ch in ('"', "'"):
                in_quote = ch
            elif ch == "=":
                eq_idx = i
                break
            elif ch == "#":
                return None
        i += 1
    if eq_idx <= 0:
        return None
    lhs = stripped[:eq_idx].strip()
    if not lhs:
        return None
    try:
        parsed = tomllib.loads(f"{lhs} = 0\n")
    except tomllib.TOMLDecodeError:
        return None
    if len(parsed) == 1:
        return next(iter(parsed))
    return None


def _split_toml_sections(text: str) -> tuple[list[str], list[tuple[tuple[str, ...] | None, list[str]]]]:
    lines = text.splitlines(keepends=False)
    root_lines: list[str] = []
    sections: list[tuple[tuple[str, ...] | None, list[str]]] = []
    current_path: tuple[str, ...] | None = None
    current_lines: list[str] = []
    in_root = True
    triple_quote: str | None = None
    bracket_depth = 0

    for line in lines:
        if triple_quote is None and bracket_depth == 0:
            header_path = _parse_table_header_path(line)
            if header_path is not None:
                if in_root:
                    root_lines = current_lines
                    in_root = False
                else:
                    sections.append((current_path, current_lines))
                current_path = header_path
                current_lines = [line]
                triple_quote, bracket_depth = _advance_toml_scan_state(
                    line, triple_quote=triple_quote, bracket_depth=bracket_depth
                )
                continue
        current_lines.append(line)
        triple_quote, bracket_depth = _advance_toml_scan_state(
            line, triple_quote=triple_quote, bracket_depth=bracket_depth
        )

    if in_root:
        root_lines = current_lines
    else:
        sections.append((current_path, current_lines))
    return root_lines, sections


def _filter_or_replace_keys(
    lines: list[str],
    *,
    updates: Mapping[str, str] = (),  # type: ignore[assignment]
    removals: frozenset[str] = frozenset(),
    append_missing: bool = False,
) -> list[str]:
    remaining = dict(updates)
    out: list[str] = []
    triple_quote: str | None = None
    bracket_depth = 0
    skip_continuation = False

    for line in lines:
        if skip_continuation:
            triple_quote, bracket_depth = _advance_toml_scan_state(
                line, triple_quote=triple_quote, bracket_depth=bracket_depth
            )
            if triple_quote is None and bracket_depth == 0:
                skip_continuation = False
            continue
        if triple_quote is None and bracket_depth == 0:
            key = _parse_assignment_key(line)
            if key is not None and (key in remaining or key in removals):
                if key in remaining:
                    out.append(f"{key} = {remaining.pop(key)}")
                tq, bd = _advance_toml_scan_state(line, triple_quote=None, bracket_depth=0)
                if tq is not None or bd > 0:
                    triple_quote, bracket_depth = tq, bd
                    skip_continuation = True
                continue
        out.append(line)
        triple_quote, bracket_depth = _advance_toml_scan_state(
            line, triple_quote=triple_quote, bracket_depth=bracket_depth
        )

    if append_missing and remaining:
        insert_at = len(out)
        while insert_at > 0 and not out[insert_at - 1].strip():
            insert_at -= 1
        added = [f"{key} = {val}" for key, val in remaining.items()]
        out = out[:insert_at] + added + out[insert_at:]
    return out


def _render_provider_section(
    provider_id: str,
    existing_lines: list[str] | None,
    request: CodexApplyRequest,
) -> list[str]:
    auth_key = "experimental_bearer_token" if request.auth_style == "bearer" else "env_key"
    auth_val = _toml_quote(request.api_key if request.auth_style == "bearer" else request.env_key)
    managed = [
        f"name = {_toml_quote(request.provider_name)}",
        f"base_url = {_toml_quote(request.base_url)}",
        f"wire_api = {_toml_quote(request.wire_api)}",
        "requires_openai_auth = false",
        f"{auth_key} = {auth_val}",
    ]
    if not existing_lines:
        return [f"[model_providers.{provider_id}]", *managed]

    preserved_tail = _filter_or_replace_keys(
        existing_lines[1:],
        updates={},
        removals=_MANAGED_PROVIDER_KEYS,
        append_missing=False,
    )
    while preserved_tail and not preserved_tail[0].strip():
        preserved_tail.pop(0)
    while preserved_tail and not preserved_tail[-1].strip():
        preserved_tail.pop()
    return [existing_lines[0], *managed, *preserved_tail]


def patch_codex_toml(original_text: str, request: CodexApplyRequest) -> str:
    """Apply ``request`` to ``original_text`` while preserving comments and unrelated tables."""
    if request.wire_api not in VALID_WIRE_APIS:
        raise CodexConfigError(f"不支持的 wire_api：{request.wire_api}")
    if request.auth_style not in VALID_AUTH_STYLES:
        raise CodexConfigError(f"不支持的认证方式：{request.auth_style}")
    if request.reasoning_effort not in VALID_REASONING_EFFORTS:
        raise CodexConfigError(f"不支持的推理强度：{request.reasoning_effort}")

    if original_text.strip():
        try:
            tomllib.loads(original_text)
        except tomllib.TOMLDecodeError as exc:
            raise CodexConfigError(f"Codex 配置文件 TOML 语法无效：{exc}") from exc

    root_lines, sections = _split_toml_sections(original_text)
    root_updates: dict[str, str] = {
        "model_provider": _toml_quote(request.provider_id),
        "model": _toml_quote(request.model),
    }
    root_removals: frozenset[str] = frozenset()
    if request.reasoning_effort:
        root_updates["model_reasoning_effort"] = _toml_quote(request.reasoning_effort)
    else:
        root_removals = frozenset(("model_reasoning_effort",))

    patched_root = _filter_or_replace_keys(
        root_lines,
        updates=root_updates,
        removals=root_removals,
        append_missing=True,
    )

    target_path = ("model_providers", request.provider_id)
    found = False
    patched_sections: list[list[str]] = []
    for sec_path, sec_lines in sections:
        if sec_path == target_path:
            found = True
            patched_sections.append(_render_provider_section(request.provider_id, sec_lines, request))
        else:
            patched_sections.append(sec_lines)
    if not found:
        patched_sections.append(_render_provider_section(request.provider_id, None, request))

    parts: list[str] = []
    root_block = "\n".join(patched_root).rstrip("\n")
    if root_block:
        parts.append(root_block)
    for sec in patched_sections:
        sec_block = "\n".join(sec).strip("\n")
        if sec_block:
            parts.append(sec_block)
    rendered = "\n\n".join(parts) + "\n"

    try:
        verified = tomllib.loads(rendered)
    except tomllib.TOMLDecodeError as exc:
        raise CodexConfigError(f"生成的 Codex TOML 校验失败：{exc}") from exc

    mp = (verified.get("model_providers") or {}).get(request.provider_id)
    expected_auth_key = "experimental_bearer_token" if request.auth_style == "bearer" else "env_key"
    expected_auth_val = request.api_key if request.auth_style == "bearer" else request.env_key
    if (
        verified.get("model_provider") != request.provider_id
        or verified.get("model") != request.model
        or not isinstance(mp, dict)
        or mp.get("base_url") != request.base_url
        or mp.get("wire_api") != request.wire_api
        or mp.get("requires_openai_auth") is not False
        or mp.get(expected_auth_key) != expected_auth_val
    ):
        raise CodexConfigError("生成的 Codex TOML 回环校验不一致")
    return rendered


def patch_restore_openai_default(original_text: str) -> str:
    """Remove top-level ``model_provider`` (and custom ``model``) while preserving all sections."""
    parsed: dict[str, Any] = {}
    if original_text.strip():
        try:
            parsed = tomllib.loads(original_text)
        except tomllib.TOMLDecodeError as exc:
            raise CodexConfigError(f"Codex 配置文件 TOML 语法无效：{exc}") from exc

    removals = {"model_provider"}
    if parsed.get("model_provider") in _MANAGED_PROVIDER_IDS:
        removals.add("model")

    root_lines, sections = _split_toml_sections(original_text)
    cleaned_root = _filter_or_replace_keys(
        root_lines,
        updates={},
        removals=frozenset(removals),
        append_missing=False,
    )

    parts: list[str] = []
    root_block = "\n".join(cleaned_root).rstrip("\n")
    if root_block:
        parts.append(root_block)
    for _sec_path, sec in sections:
        sec_block = "\n".join(sec).strip("\n")
        if sec_block:
            parts.append(sec_block)
    rendered = ("\n\n".join(parts) + "\n") if parts else ""
    try:
        verified = tomllib.loads(rendered)
    except tomllib.TOMLDecodeError as exc:
        raise CodexConfigError(f"恢复默认后的 TOML 校验失败：{exc}") from exc
    if "model_provider" in verified:
        raise CodexConfigError("未能移除顶层 model_provider 配置")
    return rendered


def describe_codex_changes(current_doc: Mapping[str, Any], request: CodexApplyRequest) -> tuple[str, ...]:
    """Return human-readable change lines (with secrets masked) for confirmation."""
    lines = [
        f"model_provider = {request.provider_id}"
        + (f"（原：{current_doc.get('model_provider')}）" if current_doc.get("model_provider") else ""),
        f"model = {request.model}",
        f"[model_providers.{request.provider_id}].base_url = {request.base_url}",
        f"[model_providers.{request.provider_id}].wire_api = {request.wire_api}",
        f"[model_providers.{request.provider_id}].requires_openai_auth = false",
    ]
    if request.auth_style == "bearer":
        lines.append(f"[model_providers.{request.provider_id}].experimental_bearer_token = 已设置（已隐藏）")
    else:
        lines.append(f"[model_providers.{request.provider_id}].env_key = {request.env_key}")
    if request.reasoning_effort:
        lines.append(f"model_reasoning_effort = {request.reasoning_effort}")
    lines.append("保留现有 notify / mcp_servers 与 ~/.codex/auth.json 登录态不变")
    return tuple(lines)


def apply_codex_request(
    config_path: Path,
    request: CodexApplyRequest,
    *,
    expected_version: str | None = None,
    now: float | None = None,
) -> CodexApplyResult:
    """Lock, verify version, patch, back up, and atomically write ``config.toml``."""
    now_ts = time.time() if now is None else now
    try:
        lock_cm = external_config_lock(config_path)
    except OSError as exc:
        raise CodexConfigError(f"无法安全锁定 Codex 配置文件：{exc}") from exc
    try:
        with lock_cm:
            _doc, current_text, raw_bytes, current_digest = _read_codex_bytes(config_path)
            if expected_version is not None and expected_version != current_digest:
                raise CodexConfigError("Codex 配置文件刚刚被其他程序修改，请重新确认后再写入")
            created = current_digest == ""
            patched = patch_codex_toml(current_text, request)
            encoded = patched.encode("utf-8")
            backup_path: Path | None = None
            if not created:
                try:
                    backup_path = backup_file(config_path, now_ts, content=raw_bytes)
                except OSError as exc:
                    raise CodexConfigError(f"无法备份 {config_path.name}") from exc
            try:
                config_path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_bytes(config_path, encoded, mode=0o600, fsync=True)
            except OSError as exc:
                raise CodexConfigError("写入 Codex 配置文件失败") from exc
            return CodexApplyResult(
                config_path=config_path,
                backup_path=backup_path,
                provider_id=request.provider_id,
                model=request.model,
                wire_api=request.wire_api,
                auth_style=request.auth_style,
                created=created,
                written_digest=_digest_bytes(encoded),
            )
    except OSError as exc:
        raise CodexConfigError(f"无法锁定或写入 Codex 配置文件：{exc}") from exc


def restore_codex_openai_default(
    config_path: Path,
    *,
    expected_version: str | None = None,
    now: float | None = None,
) -> CodexApplyResult:
    """Remove top-level ``model_provider`` override so Codex returns to OpenAI default."""
    now_ts = time.time() if now is None else now
    try:
        with external_config_lock(config_path):
            doc, current_text, raw_bytes, current_digest = _read_codex_bytes(config_path)
            if expected_version is not None and expected_version != current_digest:
                raise CodexConfigError("Codex 配置文件刚刚被其他程序修改，请重新确认后再操作")
            if current_digest == "":
                return CodexApplyResult(
                    config_path=config_path,
                    backup_path=None,
                    provider_id="openai",
                    model="",
                    wire_api="responses",
                    auth_style="openai",
                    created=False,
                    written_digest="",
                    restored_default=True,
                )
            patched = patch_restore_openai_default(current_text)
            encoded = patched.encode("utf-8")
            try:
                backup_path = backup_file(config_path, now_ts, content=raw_bytes)
            except OSError as exc:
                raise CodexConfigError(f"无法备份 {config_path.name}") from exc
            try:
                atomic_write_bytes(config_path, encoded, mode=0o600, fsync=True)
            except OSError as exc:
                raise CodexConfigError("恢复 Codex 默认配置失败") from exc
            return CodexApplyResult(
                config_path=config_path,
                backup_path=backup_path,
                provider_id="openai",
                model=str(doc.get("model") or ""),
                wire_api="responses",
                auth_style="openai",
                created=False,
                written_digest=_digest_bytes(encoded),
                restored_default=True,
            )
    except OSError as exc:
        raise CodexConfigError(f"无法锁定或恢复 Codex 配置文件：{exc}") from exc
