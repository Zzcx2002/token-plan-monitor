"""Tests for Linux /proc/<pid>/stat per-PID CPU% sampling (Wave 1C)."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from token_plan_monitor.core import process_utils as pu


def _make_stat_line(
    pid: int,
    comm: str,
    ppid: int,
    utime: int,
    stime: int,
    starttime: int,
) -> str:
    # Fields after '(comm)':
    # 0:state 1:ppid 2:pgrp 3:session 4:tty_nr 5:tpgid 6:flags
    # 7:minflt 8:cminflt 9:majflt 10:cmajflt 11:utime 12:stime
    # 13:cutime 14:cstime 15:priority 16:nice 17:num_threads 18:itrealvalue 19:starttime
    fields = [
        "S",
        str(ppid),
        str(pid),
        str(pid),
        "0",
        "-1",
        "4194304",
        "10",
        "0",
        "0",
        "0",
        str(utime),
        str(stime),
        "0",
        "0",
        "20",
        "0",
        "1",
        "0",
        str(starttime),
    ]
    return f"{pid} ({comm}) " + " ".join(fields) + "\n"


@pytest.fixture(autouse=True)
def _clear_linux_cpu_cache():
    with pu._LINUX_CPU_LOCK:
        pu._LINUX_CPU_CACHE.clear()
    yield
    with pu._LINUX_CPU_LOCK:
        pu._LINUX_CPU_CACHE.clear()


def test_linux_cpu_first_sample_zero_then_accurate_delta(tmp_path: Path) -> None:
    proc_dir = tmp_path / "proc"
    p1 = proc_dir / "101"
    p1.mkdir(parents=True)
    (p1 / "stat").write_text(_make_stat_line(101, "claude", 1, utime=100, stime=20, starttime=5000), encoding="utf-8")
    (p1 / "cmdline").write_bytes(b"/usr/bin/claude\x00--chat\x00")

    times = iter([10.0, 12.0, 12.0])
    with (
        patch("token_plan_monitor.core.process_utils.time.monotonic", side_effect=times),
        patch("token_plan_monitor.core.process_utils._get_linux_clk_tck", return_value=100),
    ):
        first = pu.sample_processes_linux(proc_root=proc_dir)
        assert first is not None and len(first) == 1
        assert first[0].cpu_percent == pytest.approx(0.0)
        assert first[0].comm == "/usr/bin/claude"
        assert first[0].args == "/usr/bin/claude --chat"

        # +50 ticks (40 user + 10 sys) over 2.0s at 100 Hz => 25.0%
        (p1 / "stat").write_text(_make_stat_line(101, "claude", 1, utime=140, stime=30, starttime=5000), encoding="utf-8")
        second = pu.sample_processes_linux(proc_root=proc_dir)
        assert second is not None and len(second) == 1
        assert second[0].cpu_percent == pytest.approx(25.0)

        # elapsed <= 0 returns 0.0
        (p1 / "stat").write_text(_make_stat_line(101, "claude", 1, utime=160, stime=30, starttime=5000), encoding="utf-8")
        third = pu.sample_processes_linux(proc_root=proc_dir)
        assert third is not None and len(third) == 1
        assert third[0].cpu_percent == pytest.approx(0.0)


def test_linux_cpu_nested_parens_and_spaces_in_comm(tmp_path: Path) -> None:
    proc_dir = tmp_path / "proc"
    p1 = proc_dir / "202"
    p1.mkdir(parents=True)
    (p1 / "stat").write_text(
        _make_stat_line(202, "Web Content (1)", 1, utime=10, stime=5, starttime=9001),
        encoding="utf-8",
    )
    (p1 / "cmdline").write_bytes(b"")

    times = iter([100.0, 101.0])
    with (
        patch("token_plan_monitor.core.process_utils.time.monotonic", side_effect=times),
        patch("token_plan_monitor.core.process_utils._get_linux_clk_tck", return_value=100),
    ):
        first = pu.sample_processes_linux(proc_root=proc_dir)
        assert first is not None and len(first) == 1
        assert first[0].comm == "Web Content (1)"
        assert first[0].ppid == 1
        assert first[0].cpu_percent == pytest.approx(0.0)

        (p1 / "stat").write_text(
            _make_stat_line(202, "Web Content (1)", 1, utime=40, stime=15, starttime=9001),
            encoding="utf-8",
        )
        second = pu.sample_processes_linux(proc_root=proc_dir)
        assert second is not None and len(second) == 1
        # +40 ticks over 1.0s at 100 Hz => 40.0%
        assert second[0].cpu_percent == pytest.approx(40.0)


def test_linux_cpu_pid_reuse_resets_baseline_and_prunes(tmp_path: Path) -> None:
    proc_dir = tmp_path / "proc"
    p1 = proc_dir / "303"
    p1.mkdir(parents=True)
    (p1 / "stat").write_text(_make_stat_line(303, "codex", 1, utime=500, stime=100, starttime=1000), encoding="utf-8")

    p2 = proc_dir / "404"
    p2.mkdir(parents=True)
    (p2 / "stat").write_text(_make_stat_line(404, "helper", 1, utime=10, stime=0, starttime=2000), encoding="utf-8")

    times = iter([1.0, 2.0, 3.0])
    with (
        patch("token_plan_monitor.core.process_utils.time.monotonic", side_effect=times),
        patch("token_plan_monitor.core.process_utils._get_linux_clk_tck", return_value=100),
    ):
        pu.sample_processes_linux(proc_root=proc_dir)
        assert (303, 1000) in pu._LINUX_CPU_CACHE
        assert (404, 2000) in pu._LINUX_CPU_CACHE

        # PID 303 reused with a new starttime=7777; PID 404 exited
        (p1 / "stat").write_text(_make_stat_line(303, "codex", 1, utime=5, stime=5, starttime=7777), encoding="utf-8")
        (p2 / "stat").unlink()
        p2.rmdir()

        resumed = pu.sample_processes_linux(proc_root=proc_dir)
        assert resumed is not None and len(resumed) == 1
        assert resumed[0].pid == 303
        assert resumed[0].cpu_percent == pytest.approx(0.0)
        assert (303, 7777) in pu._LINUX_CPU_CACHE
        assert (303, 1000) not in pu._LINUX_CPU_CACHE
        assert (404, 2000) not in pu._LINUX_CPU_CACHE

        (p1 / "stat").write_text(_make_stat_line(303, "codex", 1, utime=25, stime=15, starttime=7777), encoding="utf-8")
        next_poll = pu.sample_processes_linux(proc_root=proc_dir)
        assert next_poll is not None and len(next_poll) == 1
        # +30 ticks over 1.0s at 100 Hz => 30.0%
        assert next_poll[0].cpu_percent == pytest.approx(30.0)


def test_get_linux_clk_tck_fallback() -> None:
    with patch("token_plan_monitor.core.process_utils.os.sysconf", side_effect=OSError("unsupported"), create=True):
        assert pu._get_linux_clk_tck() == 100
    with patch("token_plan_monitor.core.process_utils.os.sysconf", return_value=250, create=True):
        assert pu._get_linux_clk_tck() == 250
