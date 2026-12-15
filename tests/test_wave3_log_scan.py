"""Wave 3 C5/C6: content-stable event ids and bounded log-scan cursor state."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from token_plan_monitor.metered import log_reader as lr_mod
from token_plan_monitor.metered.log_reader import (
    MeteredLogReader,
    _parse_antigravity_line,
    _parse_claude_line,
    _parse_codex_line_with_state,
)
from token_plan_monitor.metered.models import MeteredLogReaderConfig


def _claude_line_without_id(*, in_tokens: int = 100, out_tokens: int = 50) -> str:
    return json.dumps(
        {
            "timestamp": "2026-12-01T10:00:00Z",
            "message": {
                "model": "claude-sonnet-4",
                "usage": {"input_tokens": in_tokens, "output_tokens": out_tokens},
            },
        }
    )


def _claude_cfg() -> MeteredLogReaderConfig:
    return MeteredLogReaderConfig(
        enabled=True,
        claude_enabled=True,
        codex_enabled=False,
        antigravity_enabled=False,
    )


def _reader_kwargs(tmp_path: Path, cursor_path: Path | None = None) -> dict[str, object]:
    return {
        "claude_root": tmp_path / "claude",
        "codex_root": tmp_path / "codex",
        "antigravity_root": tmp_path / "agy",
        "cursor_path": cursor_path,
    }


def test_claude_offset_fallback_event_id_is_content_stable():
    line = _claude_line_without_id()
    path = Path("session.jsonl")

    first = _parse_claude_line(line, path=path, offset_hint=0, overrides=())
    shifted = _parse_claude_line(line, path=path, offset_hint=4096, overrides=())

    assert first is not None and shifted is not None
    assert first.event_id == shifted.event_id
    assert first.event_id.startswith("cl-")
    assert len(first.event_id) == 3 + 16
    assert first.request_id is None and shifted.request_id is None
    line_digest = hashlib.sha256(line.encode("utf-8")).hexdigest()
    expected = "cl-" + hashlib.sha256(
        f"session.jsonl:{line_digest}".encode()
    ).hexdigest()[:16]
    assert first.event_id == expected


def test_codex_and_antigravity_offset_fallbacks_are_content_stable():
    codex_line = json.dumps(
        {
            "timestamp": "2026-12-01T10:05:00Z",
            "type": "event_msg",
            "payload": {
                "model": "gpt-5",
                "info": {"last_token_usage": {"input_tokens": 500, "output_tokens": 100}},
            },
        }
    )
    rollout = Path("rollout.jsonl")
    cx_a, _, _ = _parse_codex_line_with_state(
        codex_line, path=rollout, offset_hint=0, overrides=()
    )
    cx_b, _, _ = _parse_codex_line_with_state(
        codex_line, path=rollout, offset_hint=8192, overrides=()
    )
    assert cx_a is not None and cx_b is not None
    assert cx_a.event_id == cx_b.event_id
    assert cx_a.event_id.startswith("cx-") and len(cx_a.event_id) == 3 + 16
    assert cx_a.request_id is None

    agy_line = json.dumps(
        {
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "created_at": "2026-12-03T07:11:18Z",
            "model": "gemini-4",
            "input_tokens": 100,
            "output_tokens": 50,
        }
    )
    transcript = Path("transcript.jsonl")
    agy_a = _parse_antigravity_line(
        agy_line, path=transcript, conv_id="conv-1", offset_hint=0, overrides=()
    )
    agy_b = _parse_antigravity_line(
        agy_line, path=transcript, conv_id="conv-1", offset_hint=2048, overrides=()
    )
    assert agy_a is not None and agy_b is not None
    assert agy_a.event_id == agy_b.event_id
    assert agy_a.event_id.startswith("agy_") and len(agy_a.event_id) == 4 + 24


def test_byte_identical_rescan_after_cursor_reset_has_no_new_event_ids(tmp_path):
    claude_dir = tmp_path / "claude" / "proj1"
    claude_dir.mkdir(parents=True)
    log_file = claude_dir / "session.jsonl"
    log_file.write_text(_claude_line_without_id() + "\n", encoding="utf-8")
    cursor_file = tmp_path / "log_cursors.json"
    kwargs = _reader_kwargs(tmp_path, cursor_file)

    reader = MeteredLogReader(**kwargs)
    first = reader.poll(_claude_cfg())
    assert len(first) == 1 and cursor_file.is_file()

    cursor_file.unlink()  # simulated reset of the persisted cursor state
    resumed = MeteredLogReader(**kwargs)
    second = resumed.poll(_claude_cfg())

    assert len(second) == 1
    assert second[0].event_id == first[0].event_id
    first_ids = {e.event_id for e in first}
    assert {e.event_id for e in second} - first_ids == set()


def test_shifted_line_offset_after_padding_keeps_event_id(tmp_path):
    claude_dir = tmp_path / "claude" / "proj1"
    claude_dir.mkdir(parents=True)
    log_file = claude_dir / "session.jsonl"
    line = _claude_line_without_id()
    log_file.write_text(line + "\n", encoding="utf-8")
    kwargs = _reader_kwargs(tmp_path)

    first = MeteredLogReader(**kwargs).poll(_claude_cfg())
    assert len(first) == 1

    # Same event line content, now at offset 1 instead of 0.
    log_file.write_text("\n" + line + "\n", encoding="utf-8")
    shifted = MeteredLogReader(**kwargs).poll(_claude_cfg())
    assert len(shifted) == 1
    assert shifted[0].event_id == first[0].event_id


def test_steady_state_polls_only_parse_appended_bytes(tmp_path, monkeypatch):
    claude_dir = tmp_path / "claude" / "proj1"
    claude_dir.mkdir(parents=True)
    log_file = claude_dir / "session.jsonl"
    first_line = _claude_line_without_id()
    log_file.write_text(first_line + "\n", encoding="utf-8")
    first_line_end_offset = log_file.stat().st_size
    reader = MeteredLogReader(**_reader_kwargs(tmp_path))

    parsed_offsets: list[int] = []
    original = lr_mod._parse_claude_line

    def spy(*args, **kwargs):
        parsed_offsets.append(kwargs["offset_hint"])
        return original(*args, **kwargs)

    monkeypatch.setattr(lr_mod, "_parse_claude_line", spy)

    assert len(reader.poll(_claude_cfg())) == 1
    assert parsed_offsets == [0]

    parsed_offsets.clear()
    assert reader.poll(_claude_cfg()) == []
    assert parsed_offsets == []

    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(_claude_line_without_id(in_tokens=200, out_tokens=20) + "\n")
    assert len(reader.poll(_claude_cfg())) == 1
    assert parsed_offsets == [first_line_end_offset]


def test_lru_eviction_keeps_committed_cursors_across_save_load(tmp_path, monkeypatch):
    monkeypatch.setattr(lr_mod, "MAX_TRACKED_CURSORS", 2)
    cursor_file = tmp_path / "log_cursors.json"
    kwargs = _reader_kwargs(tmp_path, cursor_file)
    reader = MeteredLogReader(**kwargs)
    a, b, c = (Path(name) for name in ("a.jsonl", "b.jsonl", "c.jsonl"))

    reader._set_cursor(a, lr_mod._FileCursor(mtime_ns=1, offset=10))
    reader._set_cursor(b, lr_mod._FileCursor(mtime_ns=2, offset=20))
    reader._save_cursors()
    assert len(reader._cursors) == 2

    reader._set_cursor(c, lr_mod._FileCursor(mtime_ns=3, offset=30))
    assert len(reader._cursors) == 2
    assert a not in reader._cursors  # oldest access evicted from the hot LRU
    assert b in reader._cursors and c in reader._cursors

    # a was committed before eviction; the next save must merge it from disk.
    reader._save_cursors()
    persisted = json.loads(cursor_file.read_text(encoding="utf-8"))["cursors"]
    assert {str(a), str(b), str(c)} <= set(persisted)
    assert persisted[str(a)]["offset"] == 10

    reloaded = MeteredLogReader(**kwargs)
    assert b in reloaded._cursors and c in reloaded._cursors
    assert a not in reloaded._cursors  # hot cap still applies after load
    reloaded._save_cursors()
    assert set(json.loads(cursor_file.read_text(encoding="utf-8"))["cursors"]) >= {
        str(a),
        str(b),
        str(c),
    }
