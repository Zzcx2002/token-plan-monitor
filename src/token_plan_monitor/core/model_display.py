"""Space-style display formatting for model identifiers."""
from __future__ import annotations

import re

_VENDOR_PREFIXES: tuple[str, ...] = (
    "anthropic/",
    "openai/",
    "google/",
    "models/",
    "z-ai/",
    "moonshotai/",
    "moonshot/",
    "deepseek/",
    "qwen/",
    "minimax/",
    "volcengine/",
    "bytedance/",
    "xiaomi/",
    "zhipu/",
    "zhipuai/",
    "alibaba/",
    "alibabacloud/",
    "bailian/",
    "x-ai/",
)

_TAG_SUFFIX_RE = re.compile(r":[^:\s]+$")
_DATE_SUFFIX_LONG_RE = re.compile(r"-(?:20\d{6}|20\d{2}-\d{2}-\d{2})$")
_DATE_SUFFIX_SHORT_RE = re.compile(
    r"-(?:(?:\d{4}-)?2[4-9](?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))$"
)
_TOKEN_SPLIT_RE = re.compile(r"[-_\s]+")
_FUSED_BRAND_VERSION_RE = re.compile(
    r"^(qwen|llama|glm|gpt|claude|gemini|deepseek|kimi|minimax|mimo|doubao|grok)"
    r"(\d+(?:\.\d+)?[a-z]?)$",
    re.IGNORECASE,
)
_PREFIX_INT_RE = re.compile(r"^[vVkKmMrR]\d+$")
_INT_1_2_RE = re.compile(r"^\d{1,2}$")
_SINGLE_DIGIT_RE = re.compile(r"^\d$")
_SCALE_SUFFIX_RE = re.compile(r"^(\d+(?:\.\d+)?)([bmkt])$", re.IGNORECASE)
_LETTER_VERSION_RE = re.compile(r"^([vkrm])(\d+(?:\.\d+)?)$", re.IGNORECASE)

_SERIES_WORDS: frozenset[str] = frozenset({
    "opus",
    "sonnet",
    "haiku",
    "claude",
    "gpt",
    "gemini",
    "glm",
    "qwen",
    "llama",
    "seed",
    "mimo",
    "kimi",
})

_EXACT_TOKEN_CASING: dict[str, str] = {
    # Uppercase / acronyms
    "gpt": "GPT",
    "glm": "GLM",
    "chatglm": "ChatGLM",
    "api": "API",
    "cli": "CLI",
    "vl": "VL",
    "vlm": "VLM",
    "asr": "ASR",
    "tts": "TTS",
    "ocr": "OCR",
    "llm": "LLM",
    "fp8": "FP8",
    "bf16": "BF16",
    "oss": "OSS",
    "sql": "SQL",
    "it": "IT",
    # Mixed-case / title brands & qualifiers
    "deepseek": "DeepSeek",
    "minimax": "MiniMax",
    "mimo": "MiMo",
    "openai": "OpenAI",
    "xai": "xAI",
    "chatgpt": "ChatGPT",
    "qwq": "QwQ",
    "qvq": "QVQ",
    "opencode": "OpenCode",
    "moonshotai": "MoonshotAI",
    "doubao": "Doubao",
    "qwen": "Qwen",
    "claude": "Claude",
    "gemini": "Gemini",
    "kimi": "Kimi",
    "llama": "Llama",
    "mistral": "Mistral",
    "codestral": "Codestral",
    "grok": "Grok",
    "seed": "Seed",
    "ark": "Ark",
    "opus": "Opus",
    "sonnet": "Sonnet",
    "haiku": "Haiku",
    "codex": "Codex",
    "flash": "Flash",
    "pro": "Pro",
    "max": "Max",
    "plus": "Plus",
    "mini": "Mini",
    "nano": "Nano",
    "lite": "Lite",
    "turbo": "Turbo",
    "ultra": "Ultra",
    "preview": "Preview",
    "thinking": "Thinking",
    "coder": "Coder",
    "instruct": "Instruct",
    "chat": "Chat",
    "reasoner": "Reasoner",
    "vision": "Vision",
    "audio": "Audio",
    "realtime": "Realtime",
    "latest": "Latest",
    "auto": "Auto",
    "high": "High",
    "medium": "Medium",
    "low": "Low",
    "xhigh": "XHigh",
    "tiered": "Tiered",
    "carbon": "Carbon",
    "hydrogen": "Hydrogen",
    "neon": "Neon",
    "sol": "Sol",
    "astra": "Astra",
    "free": "Free",
    "code": "Code",
    "unknown": "Unknown",
    "all": "All",
    "antigravity": "Antigravity",
    # Special lowercase tokens
    "o1": "o1",
    "o3": "o3",
    "o4": "o4",
    "4o": "4o",
}


def _strip_vendor_prefixes(text: str) -> str:
    while True:
        lower = text.lower()
        for prefix in _VENDOR_PREFIXES:
            if lower.startswith(prefix):
                text = text[len(prefix) :]
                break
        else:
            return text


def _format_token(tok: str) -> str:
    lower = tok.lower()
    exact = _EXACT_TOKEN_CASING.get(lower)
    if exact is not None:
        return exact
    scale_match = _SCALE_SUFFIX_RE.fullmatch(tok)
    if scale_match is not None:
        return f"{scale_match.group(1)}{scale_match.group(2).upper()}"
    ver_match = _LETTER_VERSION_RE.fullmatch(tok)
    if ver_match is not None:
        return f"{ver_match.group(1).upper()}{ver_match.group(2)}"
    if tok.islower():
        return tok[0].upper() + tok[1:]
    return tok


def format_model_display_name(model: str) -> str:
    """Format a raw model identifier into a clean space-style display name."""
    raw = (model or "").strip()
    if not raw:
        return ""
    if not raw.isascii():
        return raw

    text = _strip_vendor_prefixes(raw)
    if not text:
        return raw

    no_tag = _TAG_SUFFIX_RE.sub("", text)
    if no_tag:
        text = no_tag

    for date_re in (_DATE_SUFFIX_LONG_RE, _DATE_SUFFIX_SHORT_RE):
        no_date = date_re.sub("", text)
        if no_date:
            text = no_date

    raw_tokens = [tok for tok in _TOKEN_SPLIT_RE.split(text) if tok]
    if not raw_tokens:
        return raw

    split_tokens: list[str] = []
    for tok in raw_tokens:
        fused = _FUSED_BRAND_VERSION_RE.fullmatch(tok)
        if fused is not None:
            split_tokens.append(fused.group(1))
            split_tokens.append(fused.group(2))
        else:
            split_tokens.append(tok)

    merged: list[str] = []
    i = 0
    while i < len(split_tokens):
        cur = split_tokens[i]
        can_merge = False
        if i + 1 < len(split_tokens) and _SINGLE_DIGIT_RE.fullmatch(split_tokens[i + 1]):
            if _PREFIX_INT_RE.fullmatch(cur):
                can_merge = True
            elif _INT_1_2_RE.fullmatch(cur) and i > 0 and split_tokens[i - 1].lower() in _SERIES_WORDS:
                can_merge = True
        if can_merge:
            merged.append(f"{cur}.{split_tokens[i + 1]}")
            i += 2
        else:
            merged.append(cur)
            i += 1

    return " ".join(_format_token(tok) for tok in merged)


def format_short_model_label(model: str, max_len: int = 18) -> str:
    """Format a model ID for compact capsules and legend chips."""
    raw = (model or "").strip() or "unknown"
    formatted = format_model_display_name(raw) or raw
    while formatted.startswith("Claude "):
        remainder = formatted[len("Claude ") :]
        if not remainder:
            break
        formatted = remainder
    if len(formatted) <= max_len:
        return formatted
    return formatted[: max(1, max_len - 1)] + "…"


def format_model_option_label(model_id: str, raw_label: str | None = None) -> str:
    """Format a settings dropdown option label while keeping the raw model ID visible."""
    mid = (model_id or "").strip()
    display = format_model_display_name(mid)
    if raw_label and " · " in raw_label:
        _, desc = raw_label.split(" · ", 1)
        if display and display != mid:
            return f"{display} ({mid}) · {desc}"
        return raw_label
    if display and display != mid:
        return f"{display} ({mid})"
    return (raw_label or "").strip() or mid
