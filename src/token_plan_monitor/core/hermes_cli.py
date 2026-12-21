"""Zero-PyYAML configuration writer for Hermes Agent (``config.yaml``).

Writes Rung-3 named custom providers under ``providers.<slug>`` and points
``model.provider`` / ``model.default`` at that slug, preserving comments,
unrelated sections, and never touching ``.env``.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlunsplit

from .atomic_io import atomic_write_bytes, backup_file, external_config_lock, guard_safe_config_path
from .claude_code import ANTHROPIC_PATH, MIMO_TOKEN_PLAN_HOSTS, parse_validated_base_url, provider_for_base_url
from .codex_cli import ENV_KEY_PATTERN, codex_provider_for_base_url, normalize_codex_base_url
from .errors import ConfigurationError
from .provider_constants import PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO

HERMES_MANAGED_PROVIDERS: dict[str, str] = {PROVIDER_VOLCENGINE: "tpm-volcengine", PROVIDER_BAILIAN: "tpm-bailian", PROVIDER_XIAOMI_MIMO: "tpm-mimo"}
HERMES_CUSTOM_PROVIDER_SLUG, HERMES_MANAGED_PREFIX = "tpm-custom", "tpm-"
VALID_HERMES_API_MODES: tuple[str, ...] = ("chat_completions", "codex_responses", "anthropic_messages")
VALID_HERMES_AUTH_STYLES: tuple[str, ...] = ("api_key", "env_key")
VALID_HERMES_REASONING_EFFORTS: tuple[str, ...] = ("", "low", "medium", "high")
_TOP_KEY_RE = re.compile(r"^([A-Za-z0-9_.-]+)\s*:(.*)$")
_CHILD_KEY_RE = re.compile(r"^([ \t]+)([A-Za-z0-9_.-]+)\s*:(.*)$")
_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_MODEL_STRIP_KEYS = frozenset(("base_url", "api_key", "api_mode"))


class HermesConfigError(ConfigurationError):
    """A Hermes Agent ``config.yaml`` could not be read or safely patched."""


@dataclass(frozen=True)
class HermesApplyRequest:
    provider: str
    slug: str
    provider_name: str
    base_url: str
    model: str
    api_mode: str = "chat_completions"
    auth_style: str = "api_key"
    api_key: str = field(repr=False, default="")
    env_key: str = ""
    reasoning_effort: str = ""
    rewritten_from: str | None = None
    base_url_verified: bool = True


@dataclass(frozen=True)
class HermesApplyResult:
    config_path: Path
    backup_path: Path | None
    slug: str
    model: str
    api_mode: str
    auth_style: str
    created: bool
    written_digest: str
    restored_default: bool = False


def hermes_provider_slug(provider: str) -> str:
    return HERMES_MANAGED_PROVIDERS.get(provider, HERMES_CUSTOM_PROVIDER_SLUG)


def resolve_hermes_config_path(environ: Mapping[str, str], home: Path, *, platform: str = sys.platform) -> Path:
    if raw := (environ.get("HERMES_HOME") or "").strip():
        return Path(raw).expanduser() / "config.yaml"
    if platform == "win32":
        local_app = (environ.get("LOCALAPPDATA") or "").strip()
        return (Path(local_app).expanduser() if local_app else home / "AppData" / "Local") / "hermes" / "config.yaml"
    return home / ".hermes" / "config.yaml"


def normalize_hermes_base_url(raw: str, provider: str, api_mode: str) -> tuple[str, str | None]:
    if api_mode != "anthropic_messages":
        return normalize_codex_base_url(raw, provider)
    trimmed, parsed = parse_validated_base_url(raw)
    recognized = provider_for_base_url(trimmed) or codex_provider_for_base_url(trimmed)
    if recognized is not None and recognized != provider:
        raise ConfigurationError("Base URL 与所选服务商不匹配")
    path, rewritten = parsed.path.rstrip("/"), None
    for suffix in ("/v1/messages", "/messages"):
        if path.endswith(suffix):
            path, rewritten = path[: -len(suffix)], raw.strip()
            break
    host = (parsed.hostname or "").lower()
    if provider == PROVIDER_XIAOMI_MIMO and (host in MIMO_TOKEN_PLAN_HOSTS or host == "api.xiaomimimo.com") and path in ("", "/v1"):
        path, rewritten = "/anthropic", raw.strip()
    elif provider == PROVIDER_BAILIAN and recognized == PROVIDER_BAILIAN and path in ("", "/compatible-mode/v1", "/v1"):
        path, rewritten = ANTHROPIC_PATH, raw.strip()
    elif provider == PROVIDER_VOLCENGINE and recognized == PROVIDER_VOLCENGINE and path in ("/api/plan/v3", "/api/coding/v3"):
        path, rewritten = path[:-3], raw.strip()
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", "")), rewritten


def _yaml_str(value: str) -> str:
    if any(ord(ch) < 32 or ord(ch) == 127 or ch in ("\u0085", "\u2028", "\u2029") for ch in value):
        raise HermesConfigError("配置值包含非法控制字符或换行符")
    return json.dumps(value, ensure_ascii=False)


def _strip_inline_comment(raw: str) -> str:
    t = raw.strip()
    if not t:
        return ""
    if t[0] in ('"', "'"):
        q, esc = t[0], False
        for i, ch in enumerate(t[1:], 1):
            if q == '"' and ch == "\\" and not esc:
                esc = True
            elif ch == q and not esc:
                if not (q == "'" and i + 1 < len(t) and t[i + 1] == "'"):
                    return t[: i + 1]
            else:
                esc = False
        return t
    for i, ch in enumerate(t):
        if ch == "#" and (i == 0 or t[i - 1].isspace()):
            return t[:i].rstrip()
    return t

def _parse_yaml_scalar(raw: str) -> str:
    s = _strip_inline_comment(raw)
    if not s or s in ("{}", "null", "~", "None"):
        return ""
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            dec = json.loads(s)
            return str(dec) if dec is not None else ""
        except json.JSONDecodeError:
            return s[1:-1]
    return s[1:-1].replace("''", "'") if len(s) >= 2 and s[0] == "'" and s[-1] == "'" else s

def _split_top_blocks(text: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    pre: list[str] = []
    blks: list[tuple[str, list[str]]] = []
    for ln in text.splitlines():
        if m := _TOP_KEY_RE.match(ln):
            blks.append((m.group(1), [ln]))
        elif blks:
            blks[-1][1].append(ln)
        else:
            pre.append(ln)
    return pre, blks

def _split_trivia(lines: list[str]) -> tuple[list[str], list[str]]:
    i = len(lines)
    while i > 1 and (not lines[i - 1].strip() or lines[i - 1].startswith("#")):
        i -= 1
    return lines[:i], lines[i:]


def _split_sub_trivia(lines: list[str]) -> tuple[list[str], list[str]]:
    i = len(lines)
    while i > 1 and (not lines[i - 1].strip() or lines[i - 1].lstrip().startswith("#")):
        i -= 1
    return lines[:i], lines[i:]


def _split_provider_subs(body: list[str]) -> tuple[str, list[tuple[str | None, list[str]]]]:
    hm = _TOP_KEY_RE.match(body[0])
    inline = _strip_inline_comment(hm.group(2)) if hm else ""
    if inline and inline not in ("{}", "null", "~", "None"):
        raise HermesConfigError("不支持单行流式 providers 映射，请先展开为多行 YAML 块后再写入")
    subs: list[tuple[str | None, list[str]]] = []
    indent, s_ind = "  ", None
    for ln in body[1:]:
        if (
            ln.strip()
            and not ln.lstrip().startswith("#")
            and (c := _CHILD_KEY_RE.match(ln))
            and (s_ind is None or len(c.group(1)) <= s_ind)
        ):
            s_ind, indent = len(c.group(1)), c.group(1)
            subs.append((c.group(2), [ln]))
        elif subs:
            subs[-1][1].append(ln)
        else:
            subs.append((None, [ln]))
    return indent, subs


def read_hermes_config(text: str) -> dict[str, Any]:
    """Built-in read-only YAML block parser for Hermes ``config.yaml``."""
    out: dict[str, Any] = {}
    for key, lines in _split_top_blocks(text)[1]:
        hm = _TOP_KEY_RE.match(lines[0])
        inline = _strip_inline_comment(hm.group(2)) if hm else ""
        body, _ = _split_trivia(lines)
        if key == "providers":
            provs: dict[str, dict[str, str]] = {}
            cur, s_ind = None, None
            for ln in body[1:]:
                if ln.strip() and not ln.lstrip().startswith("#") and (c := _CHILD_KEY_RE.match(ln)):
                    if s_ind is None or len(c.group(1)) <= s_ind:
                        s_ind, cur = len(c.group(1)), c.group(2)
                        provs[cur] = {}
                    elif cur is not None:
                        provs[cur][c.group(2)] = _parse_yaml_scalar(c.group(3))
            out["providers"] = provs
        elif key in ("model", "agent"):
            if key == "model" and inline and inline not in ("{}", "null", "~"):
                out[key] = {"default": _parse_yaml_scalar(inline)}
            else:
                mapping: dict[str, str] = {}
                child_indent: int | None = None
                for ln in body[1:]:
                    if ln.strip() and not ln.lstrip().startswith("#") and (c := _CHILD_KEY_RE.match(ln)):
                        if child_indent is None:
                            child_indent = len(c.group(1))
                        if len(c.group(1)) == child_indent:
                            mapping[c.group(2)] = _parse_yaml_scalar(c.group(3))
                out[key] = mapping
        else:
            out[key] = _parse_yaml_scalar(inline)
    return out

def _read_hermes_bytes(path: Path) -> tuple[dict[str, Any], str, bytes, str]:
    try:
        guard_safe_config_path(path)
    except OSError as exc:
        raise HermesConfigError("无法安全访问 Hermes 配置文件路径") from exc
    if not path.exists():
        return {}, "", b"", ""
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise HermesConfigError("无法读取 Hermes 配置文件或 UTF-8 解码失败") from exc
    return read_hermes_config(text), text, raw, hashlib.sha256(raw).hexdigest()

def read_hermes_document(path: Path) -> tuple[dict[str, Any], str, str]:
    doc, text, _raw, digest = _read_hermes_bytes(path)
    return doc, text, digest

def _validate_request(req: HermesApplyRequest) -> None:
    if not req.slug or not _SLUG_RE.fullmatch(req.slug) or req.slug == "custom":
        raise HermesConfigError(f"无效的 Hermes Provider 标识：{req.slug!r}")
    if req.api_mode not in VALID_HERMES_API_MODES or req.auth_style not in VALID_HERMES_AUTH_STYLES or req.reasoning_effort not in VALID_HERMES_REASONING_EFFORTS or not req.model.strip():
        raise HermesConfigError("Hermes 模型、api_mode、认证方式或 reasoning_effort 无效")
    parse_validated_base_url(req.base_url)
    if req.auth_style == "api_key":
        if not req.api_key.strip():
            raise HermesConfigError("API Key 不能为空")
    elif not req.env_key.strip() or ENV_KEY_PATTERN.fullmatch(req.env_key.strip()) is None:
        raise HermesConfigError("环境变量名格式无效")

def _render_provider_entry(req: HermesApplyRequest, indent: str = "  ") -> list[str]:
    ch = indent + "  "
    auth = f"{ch}api_key: {_yaml_str(req.api_key)}" if req.auth_style == "api_key" else f"{ch}key_env: {_yaml_str(req.env_key.strip())}"
    return [f"{indent}{req.slug}:", f"{ch}name: {_yaml_str(req.provider_name or req.slug)}", f"{ch}base_url: {_yaml_str(req.base_url)}", f"{ch}api_mode: {_yaml_str(req.api_mode)}", f"{ch}default_model: {_yaml_str(req.model)}", auth]

def _patch_providers_block(lines: list[str] | None, req: HermesApplyRequest) -> list[str]:
    if lines is None:
        return ["providers:", *_render_provider_entry(req)]
    body, trivia = _split_trivia(lines)
    indent, subs = _split_provider_subs(body)
    rendered, out, replaced = _render_provider_entry(req, indent), ["providers:"], False
    for slug, seg in subs:
        if slug == req.slug:
            _, seg_trivia = _split_sub_trivia(seg)
            if not replaced:
                out.extend(rendered)
                replaced = True
            out.extend(seg_trivia)
        else:
            out.extend(seg)
    return [*out, *(rendered if not replaced else ()), *trivia]

def _patch_mapping_block(key: str, lines: list[str] | None, updates: Mapping[str, str], *, remove_keys: frozenset[str] = frozenset()) -> list[str]:
    if lines is None:
        return [f"{key}:", *(f"  {k}: {_yaml_str(v)}" for k, v in updates.items())]
    body, trivia = _split_trivia(lines)
    hm = _TOP_KEY_RE.match(body[0])
    inline = _strip_inline_comment(hm.group(2)) if hm else ""
    indent, child_indent, out, seen = "  ", None, [f"{key}:"], set()
    if not inline or inline in ("{}", "null", "~"):
        for ln in body[1:]:
            if ln.strip() and not ln.lstrip().startswith("#") and (c := _CHILD_KEY_RE.match(ln)):
                if child_indent is None:
                    child_indent, indent = len(c.group(1)), c.group(1)
                if len(c.group(1)) == child_indent:
                    sk = c.group(2)
                    if sk in remove_keys:
                        continue
                    if sk in updates:
                        if sk not in seen:
                            out.append(f"{indent}{sk}: {_yaml_str(updates[sk])}")
                            seen.add(sk)
                        continue
            out.append(ln)
    return [*out, *(f"{indent}{k}: {_yaml_str(v)}" for k, v in updates.items() if k not in seen), *trivia]

def _upsert_top_block(blocks: list[tuple[str, list[str]]], key: str, new_lines: list[str]) -> None:
    for idx, (k, _) in enumerate(blocks):
        if k == key:
            blocks[idx] = (key, new_lines)
            return
    if blocks and blocks[-1][1] and blocks[-1][1][-1].strip():
        blocks[-1][1].append("")
    blocks.append((key, new_lines))


def plan_hermes_patch(current_text: str, request: HermesApplyRequest) -> tuple[str, tuple[str, ...]]:
    _validate_request(request)
    nl = "\r\n" if "\r\n" in current_text else "\n"
    preamble, blocks = _split_top_blocks(current_text)
    by_key = dict(blocks)
    _upsert_top_block(blocks, "providers", _patch_providers_block(by_key.get("providers"), request))
    _upsert_top_block(blocks, "model", _patch_mapping_block("model", by_key.get("model"), {"provider": request.slug, "default": request.model}, remove_keys=_MODEL_STRIP_KEYS))
    if request.reasoning_effort:
        _upsert_top_block(blocks, "agent", _patch_mapping_block("agent", by_key.get("agent"), {"reasoning_effort": request.reasoning_effort}))
    patched = nl.join([*preamble, *(ln for _, seg in blocks for ln in seg)]) + nl
    v = read_hermes_config(patched)
    vm, ve = (v.get("model") or {}), ((v.get("providers") or {}).get(request.slug) or {})
    if vm.get("provider") != request.slug or vm.get("default") != request.model or ve.get("base_url") != request.base_url or ve.get("api_mode") != request.api_mode:
        raise HermesConfigError("回读校验失败：生成的 Hermes 配置与预期不一致")
    changes = (
        f"model.provider = {request.slug}", f"model.default = {request.model}",
        f"providers.{request.slug}.base_url = {request.base_url}", f"providers.{request.slug}.api_mode = {request.api_mode}",
        f"providers.{request.slug}.api_key = 已设置（已隐藏）" if request.auth_style == "api_key" else f"providers.{request.slug}.key_env = {request.env_key.strip()}",
        *([f"agent.reasoning_effort = {request.reasoning_effort}"] if request.reasoning_effort else ()),
        "保留原有注释、无关区块与用户 .env 不变",
    )
    return patched, changes


def _write_locked_hermes(config_path: Path, expected_version: str | None, now: float | None, transform: Any) -> HermesApplyResult:
    now_ts = time.time() if now is None else now
    try:
        with external_config_lock(config_path):
            _doc, cur, raw, digest = _read_hermes_bytes(config_path)
            if expected_version is not None and expected_version != digest:
                raise HermesConfigError("Hermes 配置文件刚刚被其他程序修改，请重新确认后再操作")
            return transform(cur, raw, digest, now_ts)
    except HermesConfigError:
        raise
    except OSError as exc:
        raise HermesConfigError(f"无法锁定、备份或写入 Hermes 配置文件：{exc}") from exc


def apply_hermes_config(config_path: Path, request: HermesApplyRequest, *, expected_version: str | None = None, now: float | None = None) -> HermesApplyResult:
    def _do(cur: str, raw: bytes, digest: str, now_ts: float) -> HermesApplyResult:
        created = digest == ""
        encoded = plan_hermes_patch(cur, request)[0].encode("utf-8")
        backup = backup_file(config_path, now_ts, content=raw) if not created else None
        config_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(config_path, encoded, mode=0o600, fsync=True)
        return HermesApplyResult(config_path, backup, request.slug, request.model, request.api_mode, request.auth_style, created, hashlib.sha256(encoded).hexdigest())
    return _write_locked_hermes(config_path, expected_version, now, _do)


def restore_hermes_default(config_path: Path, *, expected_version: str | None = None, now: float | None = None) -> HermesApplyResult:
    def _do(cur: str, raw: bytes, digest: str, now_ts: float) -> HermesApplyResult:
        if digest == "":
            return HermesApplyResult(config_path, None, "", "", "", "", False, "", restored_default=True)
        nl = "\r\n" if "\r\n" in cur else "\n"
        preamble, blocks = _split_top_blocks(cur)
        for idx, (key, lines) in enumerate(blocks):
            body, trivia = _split_trivia(lines)
            if key == "providers":
                _indent, subs = _split_provider_subs(body)
                kept: list[str] = []
                for slug, seg in subs:
                    if slug is not None and slug.startswith(HERMES_MANAGED_PREFIX):
                        _, seg_trivia = _split_sub_trivia(seg)
                        kept.extend(seg_trivia)
                    else:
                        kept.extend(seg)
                blocks[idx] = ("providers", (["providers:", *kept] if any(_CHILD_KEY_RE.match(x) for x in kept) else ["providers: {}"]) + trivia)
            elif key == "model":
                hm = _TOP_KEY_RE.match(body[0])
                if (inline := _strip_inline_comment(hm.group(2)) if hm else "") and inline not in ("{}", "null", "~"):
                    continue
                child_indent, kept = None, []
                for ln in body[1:]:
                    if ln.strip() and not ln.lstrip().startswith("#") and (c := _CHILD_KEY_RE.match(ln)):
                        if child_indent is None:
                            child_indent = len(c.group(1))
                        if len(c.group(1)) == child_indent and c.group(2) == "provider" and _parse_yaml_scalar(c.group(3)).startswith(HERMES_MANAGED_PREFIX):
                            continue
                    kept.append(ln)
                blocks[idx] = ("model", (["model:", *kept] if any(_CHILD_KEY_RE.match(x) for x in kept) else ["model: {}"]) + trivia)
        encoded = (nl.join([*preamble, *(ln for _, seg in blocks for ln in seg)]) + nl).encode("utf-8")
        backup = backup_file(config_path, now_ts, content=raw)
        atomic_write_bytes(config_path, encoded, mode=0o600, fsync=True)
        return HermesApplyResult(config_path, backup, "", "", "", "", False, hashlib.sha256(encoded).hexdigest(), restored_default=True)
    return _write_locked_hermes(config_path, expected_version, now, _do)
