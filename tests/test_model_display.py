"""Unit tests for space-style model display formatting and integration points."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from token_plan_monitor.core.model_display import (
    format_model_display_name,
    format_model_option_label,
    format_short_model_label,
)
from token_plan_monitor.metered.clients.bailian_metered import _normalize_bailian_model
from token_plan_monitor.metered.log_reader import CLAUDE_LOG_ACCOUNT_ID
from token_plan_monitor.metered.models import (
    MeteredLedgerEvent,
    MeteredViewState,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.token_presentation import (
    ModelShareSegmentSpec,
    TokenModelCardModel,
    build_token_sparkline_geometry,
    build_token_stats_view_model,
    format_token_stats_clipboard,
    format_token_stats_csv,
)
from token_plan_monitor.metered.token_stats import (
    ModelTokenStats,
    TokenDimensionCounts,
    build_token_stats,
)
from token_plan_monitor.providers.volcengine import VolcengineClient


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Claude & minor version joins + date suffixes
        ("claude-sonnet-4-6", "Claude Sonnet 4.6"),
        ("claude-sonnet-4-6-20260514", "Claude Sonnet 4.6"),
        ("claude-opus-5-5-high", "Claude Opus 5.5 High"),
        ("claude-3-5-sonnet-20241022", "Claude 3.5 Sonnet"),
        ("anthropic/claude-opus-4-6", "Claude Opus 4.6"),
        ("ANTHROPIC/claude-haiku-4-5-20251001", "Claude Haiku 4.5"),
        # Vendor prefix looping & tags
        ("volcengine/deepseek/deepseek-r1:free", "DeepSeek R1"),
        ("models/google/gemini-2.5-pro:latest", "Gemini 2.5 Pro"),
        ("openai/gpt-4o-2024-08-06", "GPT 4o"),
        ("x-ai/grok-3:beta", "Grok 3"),
        ("z-ai/glm-4-7-1214-261214", "GLM 4.7"),
        ("moonshotai/kimi-k2-8-preview", "Kimi K2.8 Preview"),
        ("moonshot/kimi-k3-1-pro", "Kimi K3.1 Pro"),
        ("bytedance/doubao-seed-1-6-251015", "Doubao Seed 1.6"),
        ("xiaomi/mimo-v2-pro-261017", "MiMo V2 Pro"),
        ("alibaba/qwen3.8-max", "Qwen 3.8 Max"),
        ("alibabacloud/qwen-vl-max", "Qwen VL Max"),
        ("bailian/qwq-32b", "QwQ 32B"),
        ("zhipu/chatglm-6b", "ChatGLM 6B"),
        ("zhipuai/glm5", "GLM 5"),
        ("minimax/minimax-m2.5-261024", "MiniMax M2.5"),
        ("qwen/qvq-72b-preview", "QVQ 72B Preview"),
        # Fused brand+version
        ("gpt4o-mini", "GPT 4o Mini"),
        ("llama3.1-70b-instruct", "Llama 3.1 70B Instruct"),
        ("deepseek-v4-1-flash", "DeepSeek V4.1 Flash"),
        ("gpt-5.3-codex", "GPT 5.3 Codex"),
        # Special tokens & acronyms
        ("o3-mini", "o3 Mini"),
        ("o4-mini-high", "o4 Mini High"),
        ("o1-pro", "o1 Pro"),
        ("xai-grok-3", "xAI Grok 3"),
        ("opencode-cli-vlm-asr-tts-ocr-llm-fp8-bf16-oss-sql-it-api",
         "OpenCode CLI VLM ASR TTS OCR LLM FP8 BF16 OSS SQL IT API"),
        ("moonshotai-hydrogen-carbon-neon-sol-astra-xhigh-tiered",
         "MoonshotAI Hydrogen Carbon Neon Sol Astra XHigh Tiered"),
        ("qwen3-32k-1m-4t", "Qwen 3 32K 1M 4T"),
        # Unknown tokens & mixed-case preservation
        ("custom-FooBar-model", "Custom FooBar Model"),
        ("FooBar", "FooBar"),
        # Non-ASCII verbatim
        ("百炼按量", "百炼按量"),
        ("方舟按量", "方舟按量"),
        ("其他", "其他"),
        # Empty / whitespace
        ("", ""),
        ("   ", ""),
    ],
)
def test_format_model_display_name(raw: str, expected: str) -> None:
    assert format_model_display_name(raw) == expected
    if expected:
        assert format_model_display_name(expected) == expected


@pytest.mark.parametrize(
    ("raw", "max_len", "expected"),
    [
        ("anthropic/claude-opus-4-6", 18, "Opus 4.6"),
        ("claude-sonnet-4-6-20260514", 18, "Sonnet 4.6"),
        ("claude-3-5-sonnet-20241022", 18, "3.5 Sonnet"),
        ("claude", 18, "Claude"),
        ("gpt-5.3-codex", 18, "GPT 5.3 Codex"),
        ("gpt-5.3-codex", 12, "GPT 5.3 Cod…"),
        ("deepseek-v4.1-flash", 18, "DeepSeek V4.1 Fla…"),
        ("", 18, "Unknown"),
        ("百炼按量", 18, "百炼按量"),
    ],
)
def test_format_short_model_label(raw: str, max_len: int, expected: str) -> None:
    assert format_short_model_label(raw, max_len=max_len) == expected


def test_format_model_option_label() -> None:
    assert (
        format_model_option_label("qwen3.8-max", "qwen3.8-max · 推理/视觉理解")
        == "Qwen 3.8 Max (qwen3.8-max) · 推理/视觉理解"
    )
    assert format_model_option_label("auto", "auto · 按请求自动匹配") == "Auto (auto) · 按请求自动匹配"
    assert format_model_option_label("FooBar", "FooBar · 自定义") == "FooBar · 自定义"
    assert format_model_option_label("claude-sonnet-4-6") == "Claude Sonnet 4.6 (claude-sonnet-4-6)"
    assert format_model_option_label("FooBar") == "FooBar"
    assert format_model_option_label("百炼按量") == "百炼按量"


def test_dataclass_display_name_fallbacks_and_deterministic_aggregation() -> None:
    stat = ModelTokenStats(
        model="claude-sonnet-4-6",
        model_key="claude-sonnet-4-6",
        short_label="Sonnet 4.6",
        sources=("claude_code",),
        usage=TokenDimensionCounts(input_tokens=10),
        share_of_total=1.0,
        last_event_at=None,
        is_active=False,
        recent_delta_tokens=0,
    )
    assert stat.model == "claude-sonnet-4-6"
    assert stat.display_name == "Claude Sonnet 4.6"

    seg = ModelShareSegmentSpec(
        model_key="gpt-5.3-codex",
        model="gpt-5.3-codex",
        short_label="GPT 5.3 Codex",
        total_tokens=100,
        ratio=1.0,
        win_color_key="metered_official",
        mac_color_key="cost_official",
        is_focused=False,
    )
    assert seg.model == "gpt-5.3-codex"
    assert seg.display_name == "GPT 5.3 Codex"

    card = TokenModelCardModel(
        model="deepseek-r1",
        model_key="deepseek-r1",
        short_label="DeepSeek R1",
        sources_text="本地代理",
        total_tokens=100,
        total_text="100",
        share_text="占比 100.0%",
        input_text="100",
        output_text="0",
        reasoning_note="",
        cache_read_text="0",
        cache_hit_text="命中 0.0%",
        cache_write_text="0",
        requests_text="1 次",
        is_active=False,
        is_focused=False,
        delta_text="",
        segments=(),
    )
    assert card.model == "deepseek-r1"
    assert card.display_name == "DeepSeek R1"

    # Aggregation tie-breaking is deterministic regardless of event order
    now = datetime.now(UTC).replace(microsecond=0)
    ev_lower = MeteredLedgerEvent(
        event_id="e1",
        timestamp=now - timedelta(seconds=5),
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider="openai_compatible",
        model="claude-sonnet-4-6",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50, requests=1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=Decimal("0"),
        currency="USD",
        source="local_log",
    )
    ev_upper = MeteredLedgerEvent(
        event_id="e2",
        timestamp=now - timedelta(seconds=2),
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider="openai_compatible",
        model="Claude-Sonnet-4-6",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50, requests=1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=Decimal("0"),
        currency="USD",
        source="local_log",
    )
    s1 = build_token_stats(MeteredViewState(events=(ev_lower, ev_upper), log_reader_active=True, updated_at=now), range_key="today", now=now)
    s2 = build_token_stats(MeteredViewState(events=(ev_upper, ev_lower), log_reader_active=True, updated_at=now), range_key="today", now=now)
    assert s1.models[0].model == s2.models[0].model == "Claude-Sonnet-4-6"
    assert s1.models[0].display_name == "Claude Sonnet 4.6"

    # Presentation view model uses display_name while exports preserve raw model ID
    vm = build_token_stats_view_model(s1)
    assert ("claude-sonnet-4-6", "Claude Sonnet 4.6") in vm.available_model_options
    assert vm.models[0].model == "Claude-Sonnet-4-6"
    assert vm.models[0].display_name == "Claude Sonnet 4.6"
    assert "Claude-Sonnet-4-6" in format_token_stats_clipboard(s1)
    assert "Claude-Sonnet-4-6" in format_token_stats_csv(s1)

    unmatched = build_token_stats(
        MeteredViewState(events=(ev_lower,), log_reader_active=True, updated_at=now),
        range_key="today",
        model_filter="openai/gpt-5.3-codex",
        now=now,
    )
    vm_unmatched = build_token_stats_view_model(unmatched)
    assert vm_unmatched.focused_model_label == "GPT 5.3 Codex"
    assert ("openai/gpt-5.3-codex", "GPT 5.3 Codex") in vm_unmatched.available_model_options

    spark = build_token_sparkline_geometry(s1, 300.0, 90.0, mode="model")
    assert any("Sonnet 4.6" in b.tooltip_text for b in spark.bars if b.total_tokens > 0)


def test_bailian_stays_canonical_for_reconciler_and_volcengine_capitalizes_plan_suffix() -> None:
    assert _normalize_bailian_model({"InstanceConfig": "model=Qwen3.8-Max"}) == "qwen3.8-max"
    assert _normalize_bailian_model({"ProductDetail": "bailian-DeepSeek-R1 (按量)"}) == "deepseek-r1"
    assert format_model_display_name("qwen3.8-max") == "Qwen 3.8 Max"

    class _FakeVolcengine(VolcengineClient):
        def _call(self, action: str):
            assert action == "GetAFPUsage"
            return {
                "Result": {
                    "PlanType": "medium",
                    "AFPFiveHour": {
                        "Quota": 100,
                        "Used": 20,
                    },
                }
            }

    client = _FakeVolcengine("ak", "sk", clock=lambda: datetime(2026, 12, 18, tzinfo=UTC))
    snap = client._query_agent()
    assert snap is not None
    assert snap.plan_name == "Agent Plan Medium"


def test_duplicate_display_name_options_are_disambiguated() -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    ev1 = MeteredLedgerEvent(
        event_id="dup1",
        timestamp=now - timedelta(seconds=5),
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider="openai_compatible",
        model="claude-sonnet-4-6",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=20, requests=1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=Decimal("0"),
        currency="USD",
        source="local_log",
    )
    ev2 = MeteredLedgerEvent(
        event_id="dup2",
        timestamp=now - timedelta(seconds=2),
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider="openai_compatible",
        model="claude-sonnet-4-6-20260514",
        usage=TokenUsageBreakdown(input_tokens=200, output_tokens=30, requests=1),
        estimated_cost=Decimal("0.02"),
        cache_saved_cost=Decimal("0"),
        currency="USD",
        source="local_log",
    )
    snap = build_token_stats(
        MeteredViewState(events=(ev1, ev2), log_reader_active=True, updated_at=now),
        range_key="today",
        model_filter="claude-sonnet-4-6",
        now=now,
    )
    vm = build_token_stats_view_model(snap)
    assert ("claude-sonnet-4-6", "Claude Sonnet 4.6 (claude-sonnet-4-6)") in vm.available_model_options
    assert ("claude-sonnet-4-6-20260514", "Claude Sonnet 4.6 (claude-sonnet-4-6-20260514)") in vm.available_model_options
    assert vm.focused_model_label == "Claude Sonnet 4.6 (claude-sonnet-4-6)"
