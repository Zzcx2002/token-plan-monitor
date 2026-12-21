"""Canonical official brand icon resolution and Pillow/PNG asset loading."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import Image

from .paths import resource_path
from .provider_constants import (
    PROVIDER_ANTIGRAVITY,
    PROVIDER_BAILIAN,
    PROVIDER_CODEX,
    PROVIDER_VOLCENGINE,
    PROVIDER_XIAOMI_MIMO,
)

BRAND_ICON_IDS: frozenset[str] = frozenset(
    {
        "volcengine",
        "bailian",
        "antigravity",
        "xiaomi_mimo",
        "codex",
        "deepseek",
        "claude_code",
        "cursor",
        "opencode",
        "gemini_cli",
        "claude",
        "openai",
        "gemini",
        "qwen",
        "doubao",
        "kimi",
        "glm",
        "minimax",
        "orca",
        "hermes",
        "trae",
        "qoder",
        "openclaw",
        "windsurf",
        "kiro",
    }
)

# Monochrome or dual-ink icons with dedicated light (#181A20) and dark (#F5F7FA) PNGs.
ADAPTIVE_BRAND_ICONS: frozenset[str] = frozenset(
    {"xiaomi_mimo", "cursor", "opencode", "openai", "kimi", "orca", "hermes", "windsurf"}
)

_PROVIDER_BRAND_MAP: dict[str, str] = {
    PROVIDER_VOLCENGINE: "volcengine",
    "volcengine_metered": "volcengine",
    PROVIDER_BAILIAN: "bailian",
    "bailian_metered": "bailian",
    PROVIDER_ANTIGRAVITY: "antigravity",
    PROVIDER_XIAOMI_MIMO: "xiaomi_mimo",
    "mimo": "xiaomi_mimo",
    PROVIDER_CODEX: "codex",
    "deepseek": "deepseek",
}

_AGENT_BRAND_MAP: dict[str, str] = {
    "claude_code": "claude_code",
    "codex": "codex",
    "antigravity": "antigravity",
    "mimo_code": "xiaomi_mimo",
    "cursor": "cursor",
    "opencode": "opencode",
    "gemini_cli": "gemini_cli",
    "hermes": "hermes",
    "trae": "trae",
    "qoder": "qoder",
    "openclaw": "openclaw",
    "windsurf": "windsurf",
    "kiro": "kiro",
    "qwen_code": "qwen",
}

_LOCAL_LOG_ACCOUNT_BRAND_MAP: dict[str, str] = {
    "local_claude_log": "claude_code",
    "local_codex_log": "codex",
    "local_antigravity_log": "antigravity",
    "local_mimocode_log": "xiaomi_mimo",
    "local_opencode_log": "opencode",
}

_BOUNDARY_CHARS = frozenset({"-", ".", "_", "/", ":"})

_MODEL_PREFIX_BRANDS: tuple[tuple[str, str], ...] = (
    ("claude", "claude"),
    ("sonnet", "claude"),
    ("opus", "claude"),
    ("haiku", "claude"),
    ("deepseek", "deepseek"),
    ("qwen", "qwen"),
    ("qwq", "qwen"),
    ("qvq", "qwen"),
    ("doubao", "doubao"),
    ("seed", "doubao"),
    ("ark-code", "volcengine"),
    ("mimo", "xiaomi_mimo"),
    ("xiaomi-mimo", "xiaomi_mimo"),
    ("kimi", "kimi"),
    ("moonshot", "kimi"),
    ("glm", "glm"),
    ("chatglm", "glm"),
    ("minimax", "minimax"),
    ("abab", "minimax"),
    ("gemini", "gemini"),
    ("gpt", "openai"),
    ("chatgpt", "openai"),
)

_VENDOR_PREFIX_BRANDS: dict[str, str] = {
    "anthropic": "claude",
    "openai": "openai",
    "google": "gemini",
    "deepseek": "deepseek",
    "qwen": "qwen",
    "alibaba": "qwen",
    "alibabacloud": "qwen",
    "bailian": "qwen",
    "volcengine": "doubao",
    "bytedance": "doubao",
    "xiaomi": "xiaomi_mimo",
    "moonshot": "kimi",
    "moonshotai": "kimi",
    "zhipu": "glm",
    "zhipuai": "glm",
    "z-ai": "glm",
    "minimax": "minimax",
}


def _starts_with_token(candidate: str, prefix: str, *, allow_digit: bool = True) -> bool:
    if candidate == prefix:
        return True
    if not candidate.startswith(prefix):
        return False
    nxt = candidate[len(prefix)]
    return nxt in _BOUNDARY_CHARS or (allow_digit and nxt.isdigit())


def provider_brand_icon(provider_id: str | None) -> str | None:
    """Return canonical brand icon ID for a plan or metered provider, or ``None``."""
    if not isinstance(provider_id, str):
        return None
    return _PROVIDER_BRAND_MAP.get(provider_id.strip().lower())


def metered_account_brand_icon(provider_id: str | None, account_id: str | None = None) -> str | None:
    """Return brand icon ID for a metered account, resolving local-log synthetic accounts."""
    if isinstance(account_id, str):
        local_icon = _LOCAL_LOG_ACCOUNT_BRAND_MAP.get(account_id.strip().lower())
        if local_icon is not None:
            return local_icon
    return provider_brand_icon(provider_id)


def agent_brand_icon(agent_id: str | None) -> str | None:
    """Return canonical brand icon ID for a built-in local AI agent, or ``None``."""
    if not isinstance(agent_id, str):
        return None
    return _AGENT_BRAND_MAP.get(agent_id.strip().lower())


def token_source_brand_icon(source_key: str | None) -> str | None:
    """Return brand icon ID for a token-stats source key (agents + orca)."""
    if not isinstance(source_key, str):
        return None
    key = source_key.strip().lower()
    if key == "orca":
        return "orca"
    return agent_brand_icon(key)


def model_brand_icon(model_id: str | None) -> str | None:
    """Return canonical brand icon ID for a model identifier, or ``None``."""
    if not isinstance(model_id, str):
        return None
    raw = model_id.strip().lower()
    if not raw or raw == "auto":
        return None

    vendor, _, leaf = raw.rpartition("/")
    candidates = (leaf, raw) if vendor else (raw,)
    for text in candidates:
        if "codex" in text:
            return "codex"
        for prefix, brand in _MODEL_PREFIX_BRANDS:
            if _starts_with_token(text, prefix):
                return brand
        for o_series in ("o1", "o3", "o4"):
            if _starts_with_token(text, o_series, allow_digit=False):
                return "openai"

    if vendor:
        top_vendor = vendor.split("/", 1)[0].strip()
        if top_vendor in _VENDOR_PREFIX_BRANDS:
            return _VENDOR_PREFIX_BRANDS[top_vendor]
    return None


def brand_icon_path(icon_id: str | None, *, dark: bool = False) -> Path | None:
    """Resolve the bundled 64x64 PNG path for ``icon_id`` (or ``None`` if unavailable)."""
    if not isinstance(icon_id, str) or icon_id not in BRAND_ICON_IDS:
        return None
    filename = f"{icon_id}_dark.png" if (dark and icon_id in ADAPTIVE_BRAND_ICONS) else f"{icon_id}.png"
    path = resource_path("assets", "brand_icons", filename)
    if path.is_file():
        return path
    if dark and icon_id in ADAPTIVE_BRAND_ICONS:
        fallback = resource_path("assets", "brand_icons", f"{icon_id}.png")
        if fallback.is_file():
            return fallback
    return None


@lru_cache(maxsize=64)
def load_brand_icon_png_bytes(icon_id: str, *, dark: bool = False) -> bytes | None:
    """Read and cache raw PNG bytes for ``icon_id``."""
    path = brand_icon_path(icon_id, dark=dark)
    if path is None:
        return None
    try:
        return path.read_bytes()
    except OSError:
        return None


def load_brand_icon_image(
    icon_id: str,
    size: int,
    *,
    dark: bool = False,
    background: str | None = None,
) -> Image.Image | None:
    """Load, resize with Lanczos, and optionally composite a read-only RGBA brand icon."""
    return _load_brand_icon_image_cached(icon_id, size, dark=dark, background=background)


@lru_cache(maxsize=512)
def _load_brand_icon_image_cached(
    icon_id: str,
    size: int,
    *,
    dark: bool = False,
    background: str | None = None,
) -> Image.Image | None:
    path = brand_icon_path(icon_id, dark=dark)
    if path is None:
        return None
    s = max(8, int(size))
    try:
        with Image.open(path) as opened:
            img = opened.convert("RGBA")
    except OSError:
        return None
    if img.size != (s, s):
        if s <= 16:
            resampling = Image.Resampling.BOX
        elif s < 32:
            resampling = Image.Resampling.HAMMING
        else:
            resampling = Image.Resampling.LANCZOS
        img = img.resize((s, s), resampling)
    if background is not None:
        backing = Image.new("RGBA", (s, s), background)
        backing.alpha_composite(img)
        return backing
    return img
