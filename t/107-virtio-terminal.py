# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, unused-lambda-argument, magic-value-comparison, too-many-arguments]

import os
import threading
import time
from pathlib import Path

import pytest

from os_autoinst.console import virtio_terminal
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.console.virtio_terminal import VirtioTerminal

PAYLOAD = b"Test data foo"
POLL_S = 5.0
POLL_INTERVAL_S = 0.01


class FifoPeer:
    def __init__(self, prefix, payload=b""):
        self.prefix = prefix
        self.payload = payload
        self.received = bytearray()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        read_fd = os.open(f"{self.prefix}.in", os.O_RDONLY)
        write_fd = os.open(f"{self.prefix}.out", os.O_WRONLY)
        os.set_blocking(read_fd, False)
        try:
            if self.payload:
                os.write(write_fd, self.payload)
            os.close(write_fd)
            self._ready.set()
            while not self._stop.is_set():
                try:
                    chunk = os.read(read_fd, 4096)
                except BlockingIOError:
                    time.sleep(POLL_INTERVAL_S)
                    continue
                if not chunk:
                    break
                self.received += chunk
        finally:
            os.close(read_fd)

    def wait_ready(self):
        assert self._ready.wait(POLL_S)

    def wait_received(self, expected):
        deadline = time.monotonic() + POLL_S
        while self.received != expected and time.monotonic() < deadline:
            time.sleep(POLL_INTERVAL_S)
        assert self.received == expected

    def stop(self):
        self._stop.set()
        self._thread.join(POLL_S)


def make_fifos(tmp_path):
    prefix = tmp_path / "virtio_console"
    for suffix in (".in", ".out"):
        os.mkfifo(f"{prefix}{suffix}")
    return prefix


def make_terminal(prefix, variables=None):
    return VirtioTerminal("unit-test-console", {"socked_path": str(prefix)}, variables=variables)


def test_new_defaults_match_the_perl_constructor():
    term = VirtioTerminal("unit-test-console", {})
    assert term.fd_read is None
    assert term.fd_write is None
    assert term.pipe_prefix == str(Path.cwd() / "virtio_console")
    assert term.snapshots == {}
    assert not term.preload_buffer
    assert term.screen() is None
    assert term.is_serial_terminal() is True
    assert term.get_snapshot("unknown_snapshot", "unknown_key") is None


def test_pipe_prefix_comes_from_socked_path(tmp_path):
    configured = VirtioTerminal("unit-test-console", {"socked_path": str(tmp_path / "configured")})
    assert configured.pipe_prefix == str(tmp_path / "configured")


def test_pipe_size_helpers_read_and_change_a_real_pipe(tmp_path):
    term = VirtioTerminal("unit-test-console", {})
    read_fd, write_fd = os.pipe()
    os.set_blocking(read_fd, False)
    try:
        size = term.get_pipe_sz(read_fd)
        assert size is not None
        assert size > 0
        assert term.set_pipe_sz(read_fd, size) == size
        pipe = virtio_terminal._Pipe(read_fd)
        assert pipe.read(16) is None
        os.write(write_fd, b"data")
        assert pipe.read(16) == "data"
        pipe.close()
    finally:
        os.close(write_fd)

    regular = os.open(os.devnull, os.O_RDONLY)
    try:
        assert term.get_pipe_sz(regular) is None
        assert term.set_pipe_sz(regular, 42) is None
    finally:
        os.close(regular)

    assert virtio_terminal._read_pipe_max_size() > 1


def test_disable_without_open_pipes_and_without_a_write_pipe():
    VirtioTerminal("unit-test-console", {}).disable()

    term = VirtioTerminal("unit-test-console", {})
    read_fd, write_fd = os.pipe()
    term.fd_read = virtio_terminal._Pipe(read_fd)
    term.disable()
    os.close(write_fd)
    assert term.fd_read is None
    assert term.fd_write is None


def test_open_pipe_dies_when_the_pipe_size_is_unreadable(tmp_path, monkeypatch, capsys):
    prefix = make_fifos(tmp_path)
    peer = FifoPeer(prefix)
    term = make_terminal(prefix)
    assert term.is_serial_terminal() is True
    monkeypatch.setattr(term, "get_pipe_sz", lambda fd: None)

    with pytest.raises(RuntimeError, match="Unable to read PIPE_SZ"):
        term.open_pipe()
    captured = capsys.readouterr()
    assert "open_pipe" in captured.err
    assert "pipe_prefix" in captured.err
    peer.stop()


def test_open_pipe_halves_the_requested_size_until_the_kernel_accepts(tmp_path, monkeypatch, capsys):
    prefix = make_fifos(tmp_path)
    peer = FifoPeer(prefix)
    term = make_terminal(prefix)
    accepted = []
    monkeypatch.setattr(virtio_terminal, "_read_pipe_max_size", lambda: 65536)
    monkeypatch.setattr(term, "get_pipe_sz", lambda fd: 1024)

    def set_size(fd, newsize):
        if newsize > 2048:
            return None
        accepted.append(newsize)
        return newsize

    monkeypatch.setattr(term, "set_pipe_sz", set_size)

    term.open_pipe()
    assert accepted == [2048, 2048]
    assert "Set PIPE_SZ from 1024 to 2048" in capsys.readouterr().err
    peer.stop()


def test_open_pipe_keeps_the_old_size_when_every_attempt_fails(tmp_path, monkeypatch, capsys):
    prefix = make_fifos(tmp_path)
    peer = FifoPeer(prefix)
    term = make_terminal(prefix)
    attempted = []
    monkeypatch.setattr(virtio_terminal, "_read_pipe_max_size", lambda: 65536)
    monkeypatch.setattr(term, "get_pipe_sz", lambda fd: 1024)
    monkeypatch.setattr(term, "set_pipe_sz", lambda fd, newsize: attempted.append(newsize) or None)

    term.open_pipe()
    assert 65536 in attempted
    assert "Set PIPE_SZ from 1024 to 1024" in capsys.readouterr().err
    peer.stop()


def test_open_pipe_uses_the_kernel_maximum_and_the_kernel_result(tmp_path, monkeypatch, capsys):
    prefix = make_fifos(tmp_path)
    peer = FifoPeer(prefix)
    term = make_terminal(prefix)
    monkeypatch.setattr(virtio_terminal, "_read_pipe_max_size", lambda: 65536)
    monkeypatch.setattr(term, "get_pipe_sz", lambda fd: 1024)
    monkeypatch.setattr(term, "set_pipe_sz", lambda fd, newsize: newsize)

    term.open_pipe()
    assert "Set PIPE_SZ from 1024 to 65536" in capsys.readouterr().err
    peer.stop()


def test_open_pipe_honours_virtio_console_pipe_sz(tmp_path, monkeypatch, capsys):
    prefix = make_fifos(tmp_path)
    peer = FifoPeer(prefix)
    term = make_terminal(prefix, variables={"VIRTIO_CONSOLE_PIPE_SZ": 5555})
    monkeypatch.setattr(term, "get_pipe_sz", lambda fd: 1024)
    monkeypatch.setattr(term, "set_pipe_sz", lambda fd, newsize: newsize)

    term.open_pipe()
    assert "Set PIPE_SZ from 1024 to 5555" in capsys.readouterr().err
    peer.stop()


def test_open_pipe_does_not_grow_below_the_current_size(tmp_path, monkeypatch, capsys):
    prefix = make_fifos(tmp_path)
    peer = FifoPeer(prefix)
    term = make_terminal(prefix, variables={"VIRTIO_CONSOLE_PIPE_SZ": 1})
    monkeypatch.setattr(term, "get_pipe_sz", lambda fd: 1024)
    monkeypatch.setattr(term, "set_pipe_sz", lambda fd, newsize: pytest.fail("must not set a smaller pipe"))

    term.open_pipe()
    assert "Set PIPE_SZ from 1024 to 1024" in capsys.readouterr().err
    peer.stop()


def test_open_pipe_reports_a_missing_pipe(tmp_path, capsys):
    term = VirtioTerminal("unit-test-console", {"socked_path": str(tmp_path / "missing")})
    with pytest.raises(FileNotFoundError, match="No such file or directory"):
        term.open_pipe()
    assert "open_pipe" in capsys.readouterr().err


def test_open_pipe_uses_the_kernel_maximum_by_default(tmp_path, monkeypatch, capsys):
    prefix = make_fifos(tmp_path)
    peer = FifoPeer(prefix)
    term = make_terminal(prefix)
    maximum = virtio_terminal._read_pipe_max_size()
    monkeypatch.setattr(term, "get_pipe_sz", lambda fd: 1)
    monkeypatch.setattr(term, "set_pipe_sz", lambda fd, newsize: newsize)

    assert maximum > 1
    term.open_pipe()
    assert f"Set PIPE_SZ from 1 to {maximum}" in capsys.readouterr().err
    peer.stop()


def test_activate_rejects_a_disabled_virtio_console():
    term = VirtioTerminal("unit-test-console", {}, variables={"VIRTIO_CONSOLE": 0})
    with pytest.raises(RuntimeError, match="VIRTIO_CONSOLE is set 0"):
        term.activate()


def test_activate_reuses_open_pipes_and_preloads_the_buffer(monkeypatch):
    term = VirtioTerminal("unit-test-console", {}, variables={"VIRTIO_CONSOLE": 1})
    read_fd, write_fd = os.pipe()
    term.fd_read = virtio_terminal._Pipe(read_fd)
    term.fd_write = virtio_terminal._Pipe(write_fd)
    term.preload_buffer = "preload"
    monkeypatch.setattr(term, "open_pipe", lambda: pytest.fail("must not reopen the pipes"))

    term.activate()
    assert term.screen().carry_buffer == "preload"
    assert not term.preload_buffer
    term.disable()


def test_snapshot_and_screen_round_trip(tmp_path, monkeypatch):
    prefix = make_fifos(tmp_path)
    peer = FifoPeer(prefix, PAYLOAD)
    term = make_terminal(prefix)
    monkeypatch.setattr(term, "set_pipe_sz", lambda fd, newsize: newsize)

    assert term.select() is True
    peer.wait_ready()
    assert term.snapshots == {}
    term.save_snapshot("snap1")
    assert term.get_snapshot("snap1", "buffer") == "Test data foo"
    assert term.get_snapshot("snap1", "activated") is True
    assert term.get_snapshot("snap1", "unknown_key") is None
    assert term.get_snapshot("snap1") == {"activated": True, "buffer": "Test data foo"}

    assert term.screen().read_until("Test data ", 60, cmd="backend_wait_serial", json_cmd_token="token") == {
        "matched": 1,
        "string": "Test data ",
    }
    term.save_snapshot("snap2")
    assert term.get_snapshot("snap2", "buffer") == "foo"
    assert term.get_snapshot("snap2", "activated") is True
    assert term.get_snapshot("snap2") == {"activated": True, "buffer": "foo"}

    term.screen().type_string({"text": "typed\n"})
    peer.wait_received(b"typed\n")

    term.reset()
    assert term.screen().peak() == "foo"
    assert term.activated is False
    term.save_snapshot("snap3")

    term.load_snapshot("snap1")
    assert term.screen().peak() == "Test data foo"
    assert term.activated is True

    term.load_snapshot("snap3")
    assert term.screen().peak() == "foo"
    assert term.activated is False

    term.disable()
    assert term.screen() is None
    term.preload_buffer = "test123"
    term.save_snapshot("snap4")
    assert term.get_snapshot("snap4", "buffer") == "test123"
    term.preload_buffer = "this should be overwritten by load_snapshot"
    term.load_snapshot("snap4")
    assert term.preload_buffer == "test123"
    peer.stop()


@pytest.mark.parametrize("class_name", ["virtio_terminal", "virtio-terminal", "consoles::virtio_terminal"])
def test_registry_resolves_virtio_terminal_without_a_switch(class_name):
    config = {"virtio_console": {"class": class_name, "args": {}}}
    assert ConsoleRegistry(config).implementation("virtio_console") == "python"
    assert isinstance(ConsoleRegistry(config).console("virtio_console"), VirtioTerminal)

    retained = ConsoleRegistry(config, env={"OS_AUTOINST_IMPL_CONSOLE_VIRTIO_CONSOLE": "legacy"})
    assert isinstance(retained.console("virtio_console"), VirtioTerminal)
