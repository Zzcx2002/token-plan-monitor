from __future__ import annotations

import json
from decimal import Decimal

from token_plan_monitor.metered.log_reader import (
    ANTIGRAVITY_LOG_ACCOUNT_ID,
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
    MeteredLogReader,
)
from token_plan_monitor.metered.models import MeteredLogReaderConfig


def test_incremental_claude_and_codex_log_parsing(tmp_path):
    claude_dir = tmp_path / "claude" / "proj1"
    codex_dir = tmp_path / "codex" / "2026"
    claude_dir.mkdir(parents=True)
    codex_dir.mkdir(parents=True)

    c_file = claude_dir / "session.jsonl"
    x_file = codex_dir / "rollout.jsonl"

    c_rows = [
        "{bad json line",
        json.dumps(
            {
                "uuid": "req-c-1",
                "timestamp": "2026-12-01T10:00:00Z",
                "message": {
                    "model": "claude-sonnet-4-20260514",
                    "content": "DO_NOT_RECORD_THIS",
                    "usage": {
                        "input_tokens": 1000,
                        "output_tokens": 500,
                        "cache_read_input_tokens": 2000,
                        "cache_creation_input_tokens": 100,
                    },
                },
            }
        ),
    ]
    c_file.write_text("\n".join(c_rows) + "\n", encoding="utf-8")

    x_rows = [
        json.dumps(
            {
                "id": "req-x-1",
                "timestamp": "2026-12-01T10:05:00Z",
                "type": "event_msg",
                "payload": {
                    "model": "gpt-5",
                    "info": {
                        "last_token_usage": {
                            "input_tokens": 1500,
                            "cached_input_tokens": 500,
                            "output_tokens": 400,
                            "reasoning_output_tokens": 100,
                        }
                    },
                },
            }
        )
    ]
    x_file.write_text("\n".join(x_rows) + "\n", encoding="utf-8")

    reader = MeteredLogReader(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
    )
    cfg = MeteredLogReaderConfig(enabled=True, claude_enabled=True, codex_enabled=True)

    events1 = reader.poll(cfg)
    assert len(events1) == 2
    c_ev = next(e for e in events1 if e.account_id == CLAUDE_LOG_ACCOUNT_ID)
    x_ev = next(e for e in events1 if e.account_id == CODEX_LOG_ACCOUNT_ID)
    assert c_ev.source == "local_log"
    assert c_ev.usage.cache_read_tokens == 2000
    assert c_ev.estimated_cost > Decimal("0")
    assert "DO_NOT_RECORD_THIS" not in c_ev.to_line()

    assert x_ev.usage.input_tokens == 1000
    assert x_ev.usage.cache_read_tokens == 500
    assert x_ev.usage.reasoning_tokens == 100

    # Second poll with no new lines yields empty list
    assert reader.poll(cfg) == []

    # Append a new line; cursor advances incrementally
    with c_file.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "uuid": "req-c-2",
                    "timestamp": "2026-12-01T10:10:00Z",
                    "message": {
                        "model": "claude-haiku-4",
                        "usage": {"input_tokens": 200, "output_tokens": 50},
                    },
                }
            )
            + "\n"
        )
    events2 = reader.poll(cfg)
    assert len(events2) == 1
    assert events2[0].model == "claude-haiku-4"


def test_log_reader_cursor_persistence_and_oversized_line_recovery(tmp_path, monkeypatch):
    import token_plan_monitor.metered.log_reader as lr_mod

    claude_dir = tmp_path / "claude" / "proj"
    claude_dir.mkdir(parents=True)
    log_file = claude_dir / "session.jsonl"
    cursor_file = tmp_path / "log_cursors.json"

    # Line without explicit requestId/uuid (tests deterministic byte offset id)
    line1 = json.dumps(
        {
            "timestamp": "2026-12-01T10:00:00Z",
            "message": {"model": "claude-sonnet-4", "usage": {"input_tokens": 100, "output_tokens": 50}},
        }
    )
    log_file.write_text(line1 + "\n", encoding="utf-8")

    cfg = MeteredLogReaderConfig(enabled=True, claude_enabled=True, codex_enabled=False)
    reader1 = MeteredLogReader(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
        cursor_path=cursor_file,
    )
    evs1 = reader1.poll(cfg)
    assert len(evs1) == 1
    assert cursor_file.is_file()

    # Restarted reader loading persisted cursors must NOT re-read line1
    reader2 = MeteredLogReader(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
        cursor_path=cursor_file,
    )
    assert reader2.poll(cfg) == []

    # Now test oversized line recovery (> MAX_READ_BYTES_PER_FILE) followed by a normal line
    monkeypatch.setattr(lr_mod, "MAX_READ_BYTES_PER_FILE", 256)
    big_line = json.dumps({"padding": "x" * 400})
    normal_line = json.dumps(
        {
            "uuid": "after-big",
            "timestamp": "2026-12-01T10:05:00Z",
            "message": {"model": "claude-haiku-4", "usage": {"input_tokens": 50, "output_tokens": 25}},
        }
    )
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(big_line + "\n" + normal_line + "\n")

    # First poll skips the oversized line and advances cursor past it
    evs_skip = reader2.poll(cfg)
    assert evs_skip == []
    # Next poll reads the normal line right after the oversized line without stalling
    evs_after = reader2.poll(cfg)
    assert len(evs_after) == 1
    assert evs_after[0].model == "claude-haiku-4"


def test_codex_turn_context_model_and_duplicate_total_suppression(tmp_path):
    codex_dir = tmp_path / "codex" / "2026"
    codex_dir.mkdir(parents=True)
    x_file = codex_dir / "rollout.jsonl"
    rows = [
        json.dumps({"type": "turn_context", "payload": {"model": "o4-mini"}}),
        json.dumps(
            {
                "timestamp": "2026-12-01T10:05:00Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "last_token_usage": {"input_tokens": 500, "output_tokens": 100},
                        "total_token_usage": {"total_tokens": 600},
                    },
                },
            }
        ),
        json.dumps(
            {
                "timestamp": "2026-12-01T10:05:02Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "last_token_usage": {"input_tokens": 500, "output_tokens": 100},
                        "total_token_usage": {"total_tokens": 600},
                    },
                },
            }
        ),
    ]
    x_file.write_text("\n".join(rows) + "\n", encoding="utf-8")
    reader = MeteredLogReader(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
    )
    cfg = MeteredLogReaderConfig(enabled=True, claude_enabled=False, codex_enabled=True)
    evs = reader.poll(cfg)
    assert len(evs) == 1
    assert evs[0].model == "o4-mini"


def test_metered_storage_prunes_expired_months_and_avoids_4mb_rescan(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.metered.models import MeteredLedgerEvent, TokenUsageBreakdown

    storage = Storage(tmp_path)
    events_dir = storage.metered_dir / "events"
    events_dir.mkdir(parents=True, exist_ok=True)
    old_file = events_dir / "ds.2020-01.jsonl"
    old_file.write_text('{"v":1}\n', encoding="utf-8")

    # Simulate file >= 4 MB where _prune_metered_events_if_needed was already checked at that size
    cur_file = events_dir / "ds.2026-12.jsonl"
    cur_file.write_bytes(b"{}\n" + b" " * (4 * 1024 * 1024))
    storage._metered_last_prune_size[cur_file] = cur_file.stat().st_size

    prune_calls = 0
    orig_prune = storage._prune_metered_events_if_needed

    def spy_prune(path, now):
        nonlocal prune_calls
        prune_calls += 1
        return orig_prune(path, now)

    monkeypatch.setattr(storage, "_prune_metered_events_if_needed", spy_prune)
    ev = MeteredLedgerEvent(
        event_id="ev-small",
        timestamp=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        account_id="ds",
        provider="deepseek",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(10, 5, 0, 0, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="CNY",
    )
    for _ in range(5):
        storage.append_metered_event(ev)
    assert prune_calls == 0

    storage._prune_expired_event_files(events_dir, datetime(2026, 12, 1, tzinfo=UTC))
    assert not old_file.exists()


def test_antigravity_transcript_parsing_and_reference_cost(tmp_path):
    conv_dir = tmp_path / "brain" / "conv-123" / ".system_generated" / "logs"
    conv_dir.mkdir(parents=True)
    transcript = conv_dir / "transcript.jsonl"
    full_transcript = conv_dir / "transcript_full.jsonl"

    rows = [
        json.dumps({"step_index": 0, "type": "USER_INPUT", "status": "DONE", "content": "SECRET_PROMPT"}),
        json.dumps({
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "created_at": "2026-12-03T07:11:18Z",
            "model": "gemini-4-neon-high",
            "input_tokens": 1000000,
            "cache_read_tokens": 1000000,
            "output_tokens": 100000,
            "thinking": "PRIVATE_THOUGHT",
        }),
    ]
    transcript.write_text("\n".join(rows) + "\n", encoding="utf-8")
    # transcript_full.jsonl must be ignored to prevent double counting
    full_transcript.write_text("\n".join(rows) + "\n", encoding="utf-8")

    reader = MeteredLogReader(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "brain",
    )
    cfg = MeteredLogReaderConfig(enabled=True, claude_enabled=False, codex_enabled=False, antigravity_enabled=True)
    evs = reader.poll(cfg)
    assert len(evs) == 1
    ev = evs[0]
    assert ev.account_id == ANTIGRAVITY_LOG_ACCOUNT_ID
    assert ev.model == "gemini-4-neon-high"
    assert ev.usage.input_tokens == 1000000
    assert ev.usage.cache_read_tokens == 1000000
    assert ev.usage.output_tokens == 100000
    assert ev.currency == "USD"
    # $3.00 input + $0.15 cache_read + $1.50 output = $4.65
    assert ev.estimated_cost == Decimal("4.650000")
    assert "SECRET_PROMPT" not in ev.to_line()
    assert "PRIVATE_THOUGHT" not in ev.to_line()

    # Incremental poll with no new lines returns []
    assert reader.poll(cfg) == []

    # Disabled toggle skips scanning
    cfg_off = MeteredLogReaderConfig(enabled=True, claude_enabled=False, codex_enabled=False, antigravity_enabled=False)
    (conv_dir.parent.parent.parent / "conv-456" / ".system_generated" / "logs").mkdir(parents=True)
    (conv_dir.parent.parent.parent / "conv-456" / ".system_generated" / "logs" / "transcript.jsonl").write_text(
        rows[1] + "\n", encoding="utf-8"
    )
    assert reader.poll(cfg_off) == []
