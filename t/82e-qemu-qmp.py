# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import os
import shutil
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import threading

import pytest
from qemu_helpers import FakeQmpServer

from os_autoinst.qemu.proc import Proc
from os_autoinst.qemu.qmp import ERR_NO_SOCKET, ERR_QEMU_GONE, QmpClient, QmpError


def test_qmp_client(tmp_path):
    path = str(tmp_path / "qmp")
    server = FakeQmpServer(path, [[{"return": {}}], [{"event": "RESET"}, {"return": {"status": "running"}}]]).start()
    client = QmpClient(path, attempts=50, interval=0.01)
    assert client.connect() is client
    assert client.greeting == {"QMP": {"version": {}}}
    assert client.negotiate_capabilities() == {"return": {}}
    assert client.qmp_cmd("query-status") == {"return": {"status": "running"}}
    assert len(client.events) == 1
    client.close()
    server.join()

    path = str(tmp_path / "cap")
    server = FakeQmpServer(path, [[{"return": {}}]]).start()
    client = QmpClient(path, attempts=50, interval=0.01).connect()
    assert client.negotiate_capabilities(["oob"]) == {"return": {}}
    client.close()
    server.join()

    path = str(tmp_path / "error")
    server = FakeQmpServer(path, [[{"error": {"class": "GenericError", "desc": "no"}}]]).start()
    client = QmpClient(path, attempts=50, interval=0.01).connect()
    with pytest.raises(QmpError, match="failed"):
        client.qmp_cmd("bad", fatal=True)
    client.close()
    server.join()


def test_qmp_client_send_fd(tmp_path):
    path = str(tmp_path / "sendfd")
    server = FakeQmpServer(path, [[{"return": {}}]]).start()
    client = QmpClient(path, attempts=50, interval=0.01).connect()
    dummy_file = tmp_path / "test.txt"
    dummy_file.write_text("hello")
    fd = os.open(str(dummy_file), os.O_RDONLY)
    try:
        assert client.qmp_cmd("getfd", {"fdname": "dumpfd"}, send_fd=fd) == {"return": {}}
    finally:
        os.close(fd)
    client.close()
    server.join()

    with pytest.raises(ConnectionError, match=ERR_NO_SOCKET):
        QmpClient(str(tmp_path / "missing"), attempts=1, interval=0).connect()
    with pytest.raises(ConnectionError, match=ERR_QEMU_GONE):
        QmpClient(str(tmp_path / "missing2"), attempts=1, interval=0).connect(lambda: False)
    with pytest.raises(QmpError, match="closed"):
        QmpClient().qmp_cmd("x")
    with pytest.raises(QmpError, match="closed"):
        QmpClient()._read_message()
    closed = QmpClient()
    closed.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    closed.close()
    assert closed.socket is None
    QmpClient().close()
    empty_server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    empty_path = str(tmp_path / "empty")
    empty_server.bind(empty_path)
    empty_server.listen(1)
    empty_client = QmpClient(empty_path, attempts=50, interval=0.01)

    def close_empty_connection():
        empty_server.accept()[0].close()

    thread = threading.Thread(target=close_empty_connection, daemon=True)
    thread.start()
    with pytest.raises(QmpError, match="closed"):
        empty_client.connect()
    thread.join(5)
    empty_server.close()


def test_proc_connect_qmp(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    path = str(tmp_path / "qmp_socket")
    server = FakeQmpServer(path, []).start()
    proc = Proc()
    proc.process = subprocess.Popen([shutil.which("sleep"), "5"])  # ruff: ignore[subprocess-without-shell-equals-true]
    client = proc.connect_qmp()
    assert client.greeting is not None
    client.close()
    server.join()
    proc.process.kill()
    proc.process.wait(10)


def test_qemu_end_to_end(tmp_path):
    socket_path = tmp_path / "qmp"
    proc = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
        [
            shutil.which("qemu-system-x86_64"),
            "-machine",
            "none",
            "-S",
            "-display",
            "none",
            "-qmp",
            f"unix:{socket_path},server=on,wait=off",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        client = QmpClient(str(socket_path), attempts=20, interval=0.05).connect()
        client.negotiate_capabilities()
        assert client.qmp_cmd("query-status")["return"]["status"] in {"prelaunch", "running"}
        client.close()
    finally:
        proc.terminate()
        proc.wait(10)


def test_stop_qemu_graceful_branch(monkeypatch):
    proc = Proc()
    events = []

    class Process:
        pid = 42

        def poll(self):
            return None

        def terminate(self):
            events.append("terminate")

    proc.process = Process()
    monkeypatch.setattr(proc, "waitpid", lambda _timeout=None: 42)
    proc.stop_qemu(1)
    assert events == ["terminate"]
