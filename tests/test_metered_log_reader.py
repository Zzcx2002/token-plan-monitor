from __future__ import annotations

import json
from decimal import Decimal

from token_plan_monitor.metered_log_reader import (
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
    MeteredLogReader,
)
from token_plan_monitor.metered_models import MeteredLogReaderConfig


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

    reader = MeteredLogReader(claude_root=tmp_path / "claude", codex_root=tmp_path / "codex")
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
