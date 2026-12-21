"""Wave 3B regression tests for agent/metered log scanning & process polling perf."""
from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from token_plan_monitor.agent import detector, log_parsers, log_scanner
from token_plan_monitor.agent.log_watcher import AgentLogWatcher
from token_plan_monitor.agent.models import AgentPreferences, CustomAgentSpec
from token_plan_monitor.core import agent_log_common, process_utils
from token_plan_monitor.metered.log_reader import MeteredLogReader
from token_plan_monitor.metered.models import MeteredLogReaderConfig


def _write_jsonl(path: Path, records: list[dict], *, mtime: datetime | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(rec) + "\n" for rec in records)
    path.write_text(text, encoding="utf-8")
    if mtime is not None:
        ts = mtime.timestamp()
        os.utime(path, (ts, ts))


def test_parse_antigravity_tail_base_offset_and_incremental_alignment(tmp_path: Path):
    chunk1 = (
        json.dumps({
            "type": "PLANNER_RESPONSE",
            "status": "RUNNING",
            "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "First"}}],
        })
        + "\n"
    ).encode("utf-8")
    chunk2 = (
        json.dumps({
            "type": "PLANNER_RESPONSE",
            "status": "RUNNING",
            "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Second"}}],
        })
        + "\n"
        + json.dumps({"type": "GENERIC", "text": "spawned 11111111-1111-1111-1111-111111111111"})
        + "\n"
    ).encode("utf-8")

    _, inv1, _, _ = log_parsers.parse_antigravity_tail(chunk1, skip_first_partial=False, base_offset=0)
    _, inv2, _, men2 = log_parsers.parse_antigravity_tail(
        chunk2, skip_first_partial=False, base_offset=len(chunk1)
    )
    assert len(inv1) == 1 and inv1[0][0] == len(chunk1)
    assert len(inv2) == 1 and inv2[0][0] > len(chunk1)
    assert men2["11111111-1111-1111-1111-111111111111"] > inv2[0][0]

    # End-to-end incremental tail cache alignment in AgentLogWatcher
    watcher = AgentLogWatcher(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
    )
    tr = tmp_path / "agy" / "conv-parent" / ".system_generated" / "logs" / "transcript.jsonl"
    tr.parent.mkdir(parents=True)
    tr.write_bytes(chunk1)
    st1 = tr.stat()
    _, cached_inv1, _, _ = watcher._read_antigravity_tail_cached(tr, st1)
    assert cached_inv1 == ((len(chunk1), "First"),)

    with tr.open("ab") as fh:
        fh.write(chunk2)
    st2 = tr.stat()
    _, cached_inv2, _, cached_men2 = watcher._read_antigravity_tail_cached(tr, st2)
    assert len(cached_inv2) == 2
    assert cached_inv2[0][0] < cached_inv2[1][0]
    assert cached_men2["11111111-1111-1111-1111-111111111111"] > cached_inv2[1][0]


def test_antigravity_tail_cache_caps_links_and_mentions_at_256(tmp_path: Path):
    watcher = AgentLogWatcher(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
    )
    tr = tmp_path / "agy" / "conv-big" / ".system_generated" / "logs" / "transcript.jsonl"
    tr.parent.mkdir(parents=True)

    lines_1 = []
    for i in range(200):
        cid = f"conv-item-{i:04d}"
        lines_1.append(json.dumps({
            "type": "GENERIC",
            "text": f'Created the following subagent: {{"conversationId": "{cid}", "role": "Worker"}}',
        }))
    tr.write_text("\n".join(lines_1) + "\n", encoding="utf-8")
    _, _, links1, men1 = watcher._read_antigravity_tail_cached(tr, tr.stat())
    assert len(links1) == 200
    assert len(men1) == 200

    lines_2 = []
    for i in range(200, 320):
        cid = f"conv-item-{i:04d}"
        lines_2.append(json.dumps({
            "type": "GENERIC",
            "text": f'Created the following subagent: {{"conversationId": "{cid}", "role": "Worker"}}',
        }))
    with tr.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines_2) + "\n")

    _, _, links2, men2 = watcher._read_antigravity_tail_cached(tr, tr.stat())
    assert len(links2) == 256
    assert len(men2) == 256
    assert "conv-item-0319" in links2
    assert "conv-item-0000" not in links2
    assert "conv-item-0319" in men2
    assert "conv-item-0000" not in men2


def test_codex_date_prefixes_dedup_and_mtime_dir_cache_avoids_blind_rescans(tmp_path: Path, monkeypatch):
    assert log_scanner.codex_date_prefixes is agent_log_common.codex_date_prefixes

    cache = agent_log_common.MtimeDirCache()
    root = tmp_path / "claude"
    proj_a = root / "proj-a"
    proj_b = root / "proj-b"
    _write_jsonl(proj_a / "s1.jsonl", [{"type": "user"}])
    _write_jsonl(proj_b / "s2.jsonl", [{"type": "user"}])

    scandir_calls: list[Path] = []
    orig_scandir = os.scandir

    def spy_scandir(p):
        scandir_calls.append(Path(p))
        return orig_scandir(p)

    monkeypatch.setattr(agent_log_common.os, "scandir", spy_scandir)
    res1 = cache.walk_jsonl(root)
    assert len(res1) == 2
    assert len(scandir_calls) == 3  # root, proj-a, proj-b

    scandir_calls.clear()
    res2 = cache.walk_jsonl(root)
    assert len(res2) == 2
    assert scandir_calls == []

    # Modifying proj-a rescans only proj-a, not root or proj-b
    prev_st = proj_a.stat()
    _write_jsonl(proj_a / "s3.jsonl", [{"type": "user"}])
    if proj_a.stat().st_mtime_ns == prev_st.st_mtime_ns:
        os.utime(proj_a, ns=(prev_st.st_atime_ns, prev_st.st_mtime_ns + 1_000_000))
    res3 = cache.walk_jsonl(root)
    assert len(res3) == 3
    assert scandir_calls == [proj_a]


def test_log_scanner_and_metered_reader_skip_ttl_rescans_when_mtime_unchanged(tmp_path: Path, monkeypatch):
    scanner_state = log_scanner.LogScannerState()
    now = datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)

    claude_root = tmp_path / "claude"
    proj = claude_root / "proj-x"
    sub_dir = proj / "s1" / "subagents"
    sub_dir.mkdir(parents=True)
    _write_jsonl(proj / "s1.jsonl", [{"type": "user"}], mtime=now)
    os.utime(proj, (now.timestamp(), now.timestamp()))

    found1 = log_scanner.iter_recent_jsonl(claude_root, now, 300.0, state=scanner_state)
    assert len(found1) == 1

    # Within _DIR_RESCAN_TTL_SECONDS (8s); mtime_ns unchanged -> no os.scandir rescans
    scandir_calls: list[Path] = []
    orig_scandir = os.scandir

    def spy_claude_scandir(p):
        scandir_calls.append(Path(p))
        return orig_scandir(p)

    monkeypatch.setattr(agent_log_common.os, "scandir", spy_claude_scandir)
    found2 = log_scanner.iter_recent_jsonl(
        claude_root, now + timedelta(seconds=4), 300.0, state=scanner_state
    )
    assert len(found2) == 1
    assert scandir_calls == []

    # New nested subagents/*.jsonl is discovered immediately without 8s blind spot
    prev_sub_st = sub_dir.stat()
    _write_jsonl(sub_dir / "agent-1.jsonl", [{"type": "user"}], mtime=now + timedelta(seconds=5))
    if sub_dir.stat().st_mtime_ns == prev_sub_st.st_mtime_ns:
        os.utime(sub_dir, ns=(prev_sub_st.st_atime_ns, prev_sub_st.st_mtime_ns + 1_000_000))
    found3 = log_scanner.iter_recent_jsonl(
        claude_root, now + timedelta(seconds=6), 300.0, state=scanner_state
    )
    assert len(found3) == 2
    monkeypatch.setattr(agent_log_common.os, "scandir", orig_scandir)

    # MeteredLogReader: past 15s and 60s, unchanged mtime_ns does not trigger scandir/iterdir
    codex_root = tmp_path / "codex"
    day_dir = codex_root / now.strftime("%Y/%m/%d")
    _write_jsonl(day_dir / "rollout-1.jsonl", [{"type": "session_meta"}], mtime=now)
    agy_root = tmp_path / "agy"
    _write_jsonl(agy_root / "c1" / ".system_generated" / "logs" / "transcript.jsonl", [{"type": "GENERIC"}], mtime=now)

    reader = MeteredLogReader(claude_root=claude_root, codex_root=codex_root, antigravity_root=agy_root)
    cfg = MeteredLogReaderConfig(enabled=True)
    reader.poll(cfg)

    mono_now = [1000.0]
    monkeypatch.setattr("token_plan_monitor.metered.log_reader.time.monotonic", lambda: mono_now[0])
    reader.poll(cfg)

    mono_now[0] = 1005.0  # +5s (< 15s TTL and < 60s Codex full scan)
    scandir_calls: list[Path] = []
    orig_scandir = os.scandir

    def spy_scandir(p):
        scandir_calls.append(Path(p))
        return orig_scandir(p)

    monkeypatch.setattr(agent_log_common.os, "scandir", spy_scandir)
    reader.poll(cfg)
    assert scandir_calls == []


def test_sample_processes_windows_filters_unrelated_and_skips_cached_electron_helpers(monkeypatch):
    if sys.platform != "win32":
        return

    with process_utils._WIN_CMDLINE_LOCK:
        saved_skipped = dict(process_utils._WIN_SKIPPED_PIDS)
        process_utils._WIN_SKIPPED_PIDS.clear()

    try:
        # Synthetic process tree:
        # 101 (node.exe, unrelated) -> child 102 (conhost.exe)
        # 201 (node.exe, claude-code) -> child 202 (conhost.exe)
        # 301 (Code.exe, --type=renderer electron helper)
        entries = [
            (101, 1, "node.exe"),
            (102, 101, "conhost.exe"),
            (201, 1, "node.exe"),
            (202, 201, "conhost.exe"),
            (301, 1, "Cursor.exe"),
        ]
        idx = {"i": 0}

        class _FakeKernel32:
            def CreateToolhelp32Snapshot(self, *_a):
                return 999

            def Process32FirstW(self, _h, entry_ptr):
                idx["i"] = 0
                pid, ppid, exe = entries[0]
                e = entry_ptr._obj
                e.th32ProcessID = pid
                e.th32ParentProcessID = ppid
                e.szExeFile = exe
                return 1

            def Process32NextW(self, _h, entry_ptr):
                idx["i"] += 1
                if idx["i"] >= len(entries):
                    return 0
                pid, ppid, exe = entries[idx["i"]]
                e = entry_ptr._obj
                e.th32ProcessID = pid
                e.th32ParentProcessID = ppid
                e.szExeFile = exe
                return 1

            def CloseHandle(self, _h):
                return 1

        detail_calls: list[tuple[int, bool]] = []

        def fake_details(_k, _n, pid, *, fetch_cmdline, **_kw):
            detail_calls.append((pid, fetch_cmdline))
            if pid == 101:
                return 1.0, "node.exe webpack-dev-server.js", False
            if pid == 201:
                return 5.0, "node.exe @anthropic-ai/claude-code", False
            if pid == 301:
                return 0.0, "Code.exe --type=renderer", True
            if pid == 202:
                return 2.0, None, False
            return 0.0, None, False

        monkeypatch.setattr(process_utils, "_get_win32_process_apis", lambda: (_FakeKernel32(), None))
        monkeypatch.setattr(process_utils, "_read_windows_process_details", fake_details)

        markers = detector.candidate_markers_for(
            AgentPreferences(custom_agents=[CustomAgentSpec(agent_id="my-agent", label="MyAgent", pattern="my-agent")])
        )
        assert "my-agent" in markers

        samples = process_utils.sample_processes_windows(
            candidate_exes=detector._CANDIDATE_WIN_EXES,
            cmdline_markers=markers,
        )
        assert samples is not None
        # 102 (child of unrelated node 101) was NOT queried in 2nd pass; 202 (child of claude 201) WAS queried.
        assert (102, False) not in detail_calls
        assert (202, False) in detail_calls
        assert (301, True) in detail_calls

        # Second poll: already-classified Electron helper 301 is skipped without calling _read_windows_process_details
        detail_calls.clear()
        process_utils.sample_processes_windows(
            candidate_exes=detector._CANDIDATE_WIN_EXES,
            cmdline_markers=markers,
        )
        assert all(pid != 301 for pid, _ in detail_calls)

        # Pruning removes dead PIDs from _WIN_SKIPPED_PIDS
        process_utils._prune_windows_cmdline_cache(set())
        with process_utils._WIN_CMDLINE_LOCK:
            assert 301 not in process_utils._WIN_SKIPPED_PIDS
    finally:
        with process_utils._WIN_CMDLINE_LOCK:
            process_utils._WIN_SKIPPED_PIDS.clear()
            process_utils._WIN_SKIPPED_PIDS.update(saved_skipped)


def test_r1_codex_periodic_full_walk_and_agy_ttl_rescan(tmp_path: Path, monkeypatch):
    scanner_state = log_scanner.LogScannerState()
    now = datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)

    codex_root = tmp_path / "codex"
    old_day = codex_root / "2026" / "11" / "01"
    _write_jsonl(old_day / "rollout-old.jsonl", [{"type": "session_meta"}], mtime=now - timedelta(days=43))
    today_dir = codex_root / now.strftime("%Y/%m/%d")
    _write_jsonl(today_dir / "rollout-today.jsonl", [{"type": "session_meta"}], mtime=now)

    # First scan with date prefixes misses older day
    found1 = log_scanner.iter_recent_jsonl(
        codex_root,
        now,
        300.0,
        allowed_date_prefixes=(now.strftime("%Y/%m/%d"),),
        state=scanner_state,
    )
    assert [p.name for p, _, _ in found1] == ["rollout-today.jsonl"]

    # Touch resumed old session without changing codex_root mtime_ns
    old_file = old_day / "rollout-old.jsonl"
    os.utime(old_file, (now.timestamp(), now.timestamp()))
    found2 = log_scanner.iter_recent_jsonl(
        codex_root,
        now + timedelta(seconds=35),
        300.0,
        allowed_date_prefixes=(now.strftime("%Y/%m/%d"),),
        state=scanner_state,
    )
    assert {p.name for p, _, _ in found2} == {"rollout-today.jsonl", "rollout-old.jsonl"}

    # Antigravity dir cache expires after _DIR_CACHE_TTL_SECONDS even if root mtime_ns unchanged
    agy_root = tmp_path / "agy"
    conv_logs = agy_root / "c1" / ".system_generated" / "logs"
    conv_logs.mkdir(parents=True, exist_ok=True)
    reader = MeteredLogReader(
        claude_root=tmp_path / "no-claude",
        codex_root=tmp_path / "no-codex",
        antigravity_root=agy_root,
    )
    cfg = MeteredLogReaderConfig(enabled=True)
    mono_now = [1000.0]
    monkeypatch.setattr("token_plan_monitor.metered.log_reader.time.monotonic", lambda: mono_now[0])
    reader.poll(cfg)

    root_st = agy_root.stat()
    _write_jsonl(
        conv_logs / "transcript.jsonl",
        [{"type": "MODEL_RESPONSE", "timestamp": now.isoformat(), "model": "gemini-2.5-pro", "usage": {"input_tokens": 10, "output_tokens": 5}}],
        mtime=now,
    )
    os.utime(agy_root, ns=(root_st.st_atime_ns, root_st.st_mtime_ns))

    # Past TTL -> discovers new transcript.jsonl in _dir_cache
    mono_now[0] = 1020.0
    reader.poll(cfg)
    cached_agy = reader._dir_cache.get(("antigravity", agy_root))
    assert cached_agy is not None
    assert (conv_logs / "transcript.jsonl") in cached_agy[2]
