# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Daemon lifecycle parity: port file, pipe close, exit status, no leaked socket."""

import contextlib
import os
import signal
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import threading
import time
from pathlib import Path

import pytest
from migration_commands_servers import JOB, SpawnedServer, http_request, make_workdir, read_status_line

from os_autoinst import commands as cs
from os_autoinst import ipc


def wait_until(predicate, timeout: float = 20) -> None:
    """Wait until the predicate holds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("condition not reached")


def port_is_free(port: int) -> bool:
    """Return whether the port can be bound again."""
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


def test_port_file_and_pipe_close(tmp_path: Path) -> None:
    server = SpawnedServer(make_workdir(tmp_path))
    port = server.port
    assert port > 0
    assert http_request(port, "GET", f"/{JOB}/vars")[0] == 200

    server.fake.stop()
    wait_until(lambda: not server.process.is_running())
    assert server.process.exit_status == 0
    wait_until(lambda: port_is_free(port))


def test_stop_terminates_and_releases_socket(tmp_path: Path) -> None:
    server = SpawnedServer(make_workdir(tmp_path))
    port = server.port
    assert server.process.is_running()
    server.stop()
    assert not server.process.is_running()
    assert server.process.exit_status == 0
    server.process.stop()
    assert port_is_free(port)


def test_port_already_in_use_is_reported(tmp_path: Path) -> None:
    del tmp_path
    with socket.socket() as listener:
        listener.bind(("", 0))
        listener.listen()
        port = listener.getsockname()[1]
        with pytest.raises(RuntimeError, match="already in use"):
            cs.start_server(port)


def test_read_status_line_and_status_port() -> None:
    reader, writer = os.pipe()
    try:
        os.write(writer, b"ok 4321\n")
        assert cs._read_status_line(reader, 5)  # ruff: ignore[private-member-access] == "ok 4321"
        assert cs._read_status_line(reader, 0.01)  # ruff: ignore[private-member-access].startswith("error: ")
    finally:
        os.close(reader)
        os.close(writer)
    assert cs._status_port("ok 4321", 1)  # ruff: ignore[private-member-access] == 4321
    with pytest.raises(RuntimeError, match="boom"):
        cs._status_port("error: boom", 1234)  # ruff: ignore[private-member-access]
    with pytest.raises(RuntimeError, match="exited before reporting"):
        cs._status_port("", 1234)  # ruff: ignore[private-member-access]


def test_status_stream() -> None:
    assert cs._status_stream(None) is None  # ruff: ignore[private-member-access]
    reader, writer = os.pipe()
    try:
        stream = cs._status_stream(writer)  # ruff: ignore[private-member-access]
        assert stream is not None
        stream.write("line\n")
        stream.close()
        assert os.read(reader, 16) == b"line\n"
    finally:
        os.close(reader)


def test_main_success_path() -> None:
    local, peer = socket.socketpair()
    result: list[int] = []
    thread = threading.Thread(
        target=lambda: result.append(cs.main(["--port", "0", "--isotovideo-fd", str(local.fileno())]))
    )
    thread.start()
    time.sleep(0.3)
    peer.close()
    thread.join(10)
    with contextlib.suppress(OSError):
        local.close()
    assert result == [0]


def test_main_reports_bind_error() -> None:
    with socket.socket() as listener:
        listener.bind(("", 0))
        listener.listen()
        port = listener.getsockname()[1]
        local, peer = socket.socketpair()
        try:
            assert cs.main(["--port", str(port), "--isotovideo-fd", str(local.fileno())]) == 1
        finally:
            local.close()
            peer.close()


def test_run_daemon_in_main_thread_installs_and_restores_signals(tmp_path: Path) -> None:
    workdir = make_workdir(tmp_path)
    previous = Path.cwd()
    os.chdir(workdir)
    local, peer = socket.socketpair()
    status_reader, status_writer = os.pipe()
    observed: dict[str, object] = {}

    def request() -> None:
        line = read_status_line(status_reader, 10)
        observed["port"] = int(line.split()[1])
        observed["status"] = http_request(int(line.split()[1]), "GET", f"/{JOB}/vars")[0]
        peer.shutdown(socket.SHUT_RDWR)
        peer.close()

    client = threading.Thread(target=request)
    client.start()
    try:
        cs.run_daemon(0, local, os.fdopen(status_writer, "w"))
    finally:
        os.chdir(previous)
        os.close(status_reader)
    client.join(10)
    assert observed["status"] == 200


def test_watch_isotovideo_stops_on_bad_descriptor(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None)
    probe = socket.socket()
    closed_fd = probe.fileno()
    probe.close()
    event = threading.Event()
    cs.watch_isotovideo(app, closed_fd, event)
    assert event.is_set()


def test_watch_isotovideo_returns_when_already_stopped(tmp_path: Path) -> None:
    event = threading.Event()
    event.set()
    cs.watch_isotovideo(cs.CommandApp(tmp_path, None), -1, event)
    assert event.is_set()


def test_signal_handler_sets_stop_event() -> None:
    event = threading.Event()
    previous = cs._install_stop_handler(event)  # ruff: ignore[private-member-access]
    handler = signal.getsignal(signal.SIGTERM)
    assert callable(handler)
    handler(signal.SIGTERM, None)
    assert event.is_set()
    cs._restore_signal_handlers(previous)  # ruff: ignore[private-member-access]


def test_module_entry_point() -> None:
    old_argv = sys.argv
    sys.argv = ["os_autoinst.commands", "--help"]
    source = Path(cs.__file__).read_text(encoding="utf-8")
    namespace = {"__name__": "__main__", "__file__": cs.__file__}
    try:
        with pytest.raises(SystemExit) as exit_info:
            exec(compile(source, cs.__file__, "exec"), namespace)  # ruff: ignore[exec-builtin]
    finally:
        sys.argv = old_argv
    assert exit_info.value.code == 0


def test_watch_isotovideo_skips_quit_sentinel(tmp_path: Path) -> None:
    local, peer = socket.socketpair()
    app = cs.CommandApp(tmp_path, None)
    ipc.send_json(peer, {"QUIT": 1})
    event = threading.Event()
    watcher = threading.Thread(target=cs.watch_isotovideo, args=(app, local, event))
    watcher.start()
    peer.shutdown(socket.SHUT_RDWR)
    peer.close()
    watcher.join(5)
    assert event.is_set()


class _FakeProcess:
    def __init__(self, *, running: bool, timeout: bool = False) -> None:
        self.running = running
        self.timeout = timeout
        self.returncode: int | None = None if running else 0
        self.terminated = 0
        self.killed = 0
        self.waits = 0

    def poll(self) -> int | None:
        return None if self.running else 0

    def terminate(self) -> None:
        self.terminated += 1

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        self.waits += 1
        if self.timeout and self.waits == 1:
            raise subprocess.TimeoutExpired("daemon", 1)
        self.running = False
        self.returncode = 0
        return 0

    def kill(self) -> None:
        self.killed += 1
        self.running = False
        self.returncode = -9


def test_server_process_stop_paths() -> None:
    stopped = cs.ServerProcess(_FakeProcess(running=False), 1)
    assert not stopped.is_running()
    stopped.stop()
    assert stopped.exit_status == 0

    hanging = cs.ServerProcess(_FakeProcess(running=True, timeout=True), 2)
    assert hanging.is_running()
    hanging.stop()
    assert hanging.exit_status == 0
