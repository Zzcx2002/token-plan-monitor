"""Shared pytest fixtures for token-plan-monitor."""
from __future__ import annotations

import gc
import sys
from collections.abc import Callable
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def _tk_root_session():
    """Shared session-scoped Tk root on Windows to avoid multi-interpreter TclError."""
    if sys.platform != "win32":
        pytest.skip("Windows Tk GUI")
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    root.withdraw()
    try:
        yield root
    finally:
        gc.collect()
        try:
            root.destroy()
        except tk.TclError:
            pass
        gc.collect()


@pytest.fixture(scope="function")
def tk_root(_tk_root_session):
    """Function-scoped wrapper that flushes idle tasks and collects Tk wrappers on the main thread."""
    import tkinter as tk

    yield _tk_root_session
    try:
        _tk_root_session.update_idletasks()
    except tk.TclError:
        pass
    gc.collect()


class _InMemoryKeyring:
    """Isolated in-memory keyring backend for unit tests."""

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.values[(service, username)] = value

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


@pytest.fixture(autouse=True)
def _mock_external_dns(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock external DNS resolution to avoid offline/sandbox Winsock hangs."""
    if request.node.get_closest_marker("live") is not None:
        return
    import ipaddress
    import socket

    real_getaddrinfo = socket.getaddrinfo
    loopback_hosts = {"127.0.0.1", "localhost", "::1", ""}

    def _is_ip_literal(value: str) -> bool:
        cleaned = value.strip()
        if cleaned.startswith("[") and cleaned.endswith("]"):
            cleaned = cleaned[1:-1]
        if "%" in cleaned:
            cleaned = cleaned.split("%", 1)[0]
        try:
            ipaddress.ip_address(cleaned)
            return True
        except ValueError:
            return False

    def _fake_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        host_str = host.decode("utf-8", errors="ignore") if isinstance(host, bytes) else (host or "")
        if host_str.strip().lower() in loopback_hosts or _is_ip_literal(host_str):
            return real_getaddrinfo(host, port, family, type, proto, flags)
        if isinstance(port, int):
            resolved_port = port
        elif isinstance(port, str) and port.isdigit():
            resolved_port = int(port)
        elif isinstance(port, str) and port.lower() == "http":
            resolved_port = 80
        else:
            resolved_port = 443
        sock_type = type or socket.SOCK_STREAM
        return [(socket.AF_INET, sock_type, 6, "", ("192.0.2.1", resolved_port))]

    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)


class _PipeChannel:
    """Thread-safe in-memory byte pipe with explicit write-EOF."""

    def __init__(self) -> None:
        import threading

        self._buf = bytearray()
        self._closed = False
        self._cond = threading.Condition()

    def write(self, data: bytes | bytearray | memoryview) -> int:
        raw = bytes(data)
        with self._cond:
            if self._closed:
                raise BrokenPipeError("channel closed")
            self._buf.extend(raw)
            self._cond.notify_all()
        return len(raw)

    def read(self, n: int = -1, timeout: float | None = None) -> bytes:
        import time

        deadline = None if timeout is None else (time.monotonic() + timeout)
        with self._cond:
            while not self._buf and not self._closed:
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("timed out")
                    self._cond.wait(timeout=remaining)
                else:
                    self._cond.wait()
            if not self._buf:
                return b""
            if n < 0 or n >= len(self._buf):
                out = bytes(self._buf)
                self._buf.clear()
                return out
            out = bytes(self._buf[:n])
            del self._buf[:n]
            return out

    def close_write(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()


class _MemoryRawReader:
    def __init__(
        self,
        ch: _PipeChannel,
        timeout_getter: Callable[[], float | None] | None = None,
    ) -> None:
        self._ch = ch
        self._timeout_getter = timeout_getter
        self.closed = False

    def readable(self) -> bool:
        return True

    def readinto(self, b: bytearray | memoryview) -> int:
        timeout = self._timeout_getter() if self._timeout_getter is not None else None
        data = self._ch.read(len(b), timeout=timeout)
        n = len(data)
        b[:n] = data
        return n

    def flush(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class _MemoryRawWriter:
    def __init__(self, ch: _PipeChannel) -> None:
        self._ch = ch
        self.closed = False

    def writable(self) -> bool:
        return True

    def write(self, b: bytes | bytearray | memoryview) -> int:
        return self._ch.write(b)

    def flush(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class _MemorySocket:
    """In-memory duplex socket-like endpoint (avoids Winsock socketpair hangs in sandbox)."""

    def __init__(self, rx: _PipeChannel, tx: _PipeChannel) -> None:
        self._rx = rx
        self._tx = tx
        self._timeout: float | None = None

    def __enter__(self) -> _MemorySocket:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def settimeout(self, timeout: float | None) -> None:
        self._timeout = timeout

    def setsockopt(self, *_args: object) -> None:
        return None

    def sendall(self, data: bytes) -> None:
        self._tx.write(data)

    def recv(self, bufsize: int) -> bytes:
        return self._rx.read(bufsize, timeout=self._timeout)

    def makefile(self, mode: str, buffering: int = -1):
        import io

        if "r" in mode:
            raw = _MemoryRawReader(self._rx, timeout_getter=lambda: self._timeout)
            return io.BufferedReader(raw) if buffering != 0 else raw
        raw_w = _MemoryRawWriter(self._tx)
        return io.BufferedWriter(raw_w) if buffering > 0 else raw_w

    def shutdown(self, how: int) -> None:
        import socket

        if how in (socket.SHUT_WR, socket.SHUT_RDWR):
            self._tx.close_write()

    def close(self) -> None:
        self._tx.close_write()
        self._rx.close_write()


def _memory_socketpair(*_args, **_kwargs) -> tuple[_MemorySocket, _MemorySocket]:
    c2s = _PipeChannel()
    s2c = _PipeChannel()
    return _MemorySocket(s2c, c2s), _MemorySocket(c2s, s2c)


@pytest.fixture(autouse=True)
def _mock_socketpair(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use in-memory duplex endpoints for socketpair and sandbox-blocked loopback connects."""
    if request.node.get_closest_marker("live") is not None:
        return
    import socket
    import socketserver
    import weakref

    orig_socketpair = socket.socketpair

    def _fallback_socketpair(*args, **kwargs):
        try:
            return orig_socketpair(*args, **kwargs)
        except (OSError, PermissionError):
            return _memory_socketpair(*args, **kwargs)

    monkeypatch.setattr(socket, "socketpair", _fallback_socketpair)

    bound_servers: weakref.WeakValueDictionary[int, socketserver.BaseServer] = weakref.WeakValueDictionary()
    orig_server_bind = socketserver.TCPServer.server_bind
    orig_create_connection = socket.create_connection

    def _tracking_server_bind(self: socketserver.TCPServer) -> None:
        orig_server_bind(self)
        addr = self.server_address
        if isinstance(addr, tuple) and len(addr) >= 2 and isinstance(addr[1], int):
            bound_servers[addr[1]] = self

    def _sandbox_create_connection(address, *args, **kwargs):
        try:
            return orig_create_connection(address, *args, **kwargs)
        except PermissionError:
            if isinstance(address, tuple) and len(address) >= 2:
                host, port = address[0], address[1]
                srv = bound_servers.get(port)
                if srv is not None and host in ("127.0.0.1", "localhost", "::1"):
                    s_client, s_server = _memory_socketpair()
                    if isinstance(srv, socketserver.ThreadingMixIn):
                        srv.process_request(s_server, ("127.0.0.1", 0))
                    else:
                        import threading

                        threading.Thread(
                            target=srv.process_request,
                            args=(s_server, ("127.0.0.1", 0)),
                            daemon=True,
                        ).start()
                    return s_client
            raise

    monkeypatch.setattr(socketserver.TCPServer, "server_bind", _tracking_server_bind)
    monkeypatch.setattr(socket, "create_connection", _sandbox_create_connection)


@pytest.fixture(autouse=True)
def _mock_keyring_backend(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Route Storage() to an isolated in-memory keyring in unit tests."""
    if (
        request.node.get_closest_marker("live") is not None
        or request.node.get_closest_marker("real_keyring") is not None
    ):
        return
    from token_plan_monitor.core import storage as storage_mod

    backend = _InMemoryKeyring()
    monkeypatch.setattr(storage_mod, "_select_keyring_backend", lambda: (backend, "In-Memory Test Keyring"))


@pytest.fixture(autouse=True)
def _isolate_data_dir(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Redirect TOKEN_PLAN_MONITOR_DATA_DIR to an isolated temp dir unless testing path resolution."""
    if request.node.get_closest_marker("live") is not None:
        return
    if request.path.name == "test_paths.py" or request.node.name == "test_platform_paths":
        monkeypatch.delenv("TOKEN_PLAN_MONITOR_DATA_DIR", raising=False)
        return
    data_dir = tmp_path.parent / f"{tmp_path.name}_appdata"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TOKEN_PLAN_MONITOR_DATA_DIR", str(data_dir))


@pytest.fixture(scope="session")
def _isolated_agent_log_root(tmp_path_factory: pytest.TempPathFactory):
    """Single session-scoped empty read-only directory for isolated default agent log roots."""
    import os

    isolated = tmp_path_factory.mktemp("agent_logs_isolated")
    subdirs = tuple(isolated / name for name in ("claude", "codex", "antigravity"))
    for subdir in subdirs:
        subdir.mkdir(exist_ok=True)
        if os.name != "nt":
            subdir.chmod(0o555)
    if os.name != "nt":
        isolated.chmod(0o555)
    try:
        yield isolated
    finally:
        if os.name != "nt":
            isolated.chmod(0o755)
            for subdir in subdirs:
                subdir.chmod(0o755)


@pytest.fixture(autouse=True)
def _isolate_default_agent_log_roots(
    request: pytest.FixtureRequest,
    _isolated_agent_log_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevent unit tests from scanning the developer's real ~/.claude / ~/.codex / ~/.gemini logs."""
    if request.node.get_closest_marker("live") is not None:
        return
    if request.path.name == "test_paths.py":
        return
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(_isolated_agent_log_root / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(_isolated_agent_log_root / "codex"))
    monkeypatch.setenv("ANTIGRAVITY_BRAIN_DIR", str(_isolated_agent_log_root / "antigravity"))
