# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, private-member-access]
import threading

from os_autoinst.backend.qemu import QemuBackend
from os_autoinst.qemu.proc import Proc

FAKE_QEMU = """#!/usr/bin/env python3
import json
import os
import signal
import socket
import sys

arguments = sys.argv[1:]
socket_path = None
for index, argument in enumerate(arguments):
    if argument == "-chardev" and arguments[index + 1].startswith("socket,path="):
        socket_path = arguments[index + 1].split("path=", 1)[1].split(",", 1)[0]
if socket_path is None:
    sys.exit("no QMP socket requested")
if os.path.exists(socket_path):
    os.unlink(socket_path)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
    server.bind(socket_path)
    server.listen(1)
    print("fake QEMU listening", flush=True)
    while True:
        connection, _ = server.accept()
        with connection:
            connection.sendall(b'{"QMP": {"version": {"qemu": {"major": 9, "minor": 1, "micro": 0}}}}\\n')
            stream = connection.makefile("rwb", buffering=0)
            for line in stream:
                message = json.loads(line)
                reply = {"status": "running"} if message["execute"] == "query-status" else {}
                stream.write((json.dumps({"return": reply}) + "\\n").encode())
"""


def _fake_qemu(tmp_path):
    path = tmp_path / "fake-qemu"
    path.write_text(FAKE_QEMU, encoding="utf-8")
    path.chmod(0o755)
    return path


def _configured_proc(tmp_path, monkeypatch):
    monkeypatch.setenv("OSUTILS_WAIT_ATTEMPT_INTERVAL", "0.01")
    socket_path = tmp_path / "qmp_socket"
    proc = Proc(qemu_bin=str(_fake_qemu(tmp_path)))
    proc.static_param("chardev", [f"socket,path={socket_path},server=on,wait=off,id=qmp_socket"])
    proc.static_param("qmp", "chardev:qmp_socket")
    return proc


def test_proc_reconnects_to_a_restarted_fake_qemu(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    proc = _configured_proc(tmp_path, monkeypatch)
    errors = []
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(args.exc_value))

    proc.exec_qemu()
    first = proc.connect_qmp()
    assert first.negotiate_capabilities() == {"return": {}}
    proc.stop_qemu()

    proc.exec_qemu()
    second = proc.connect_qmp()
    assert second.qmp_cmd("query-status") == {"return": {"status": "running"}}
    proc.stop_qemu()

    assert errors == []


def test_closing_pipes_does_not_break_a_blocked_reader(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    backend = QemuBackend({"ARCH": "x86_64"})
    backend.proc = _configured_proc(tmp_path, monkeypatch)
    errors = []
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(args.exc_value))

    backend.qemupipe = backend.proc.exec_qemu()
    backend.started = False
    backend.close_pipes()
    backend.proc.stop_qemu()

    assert errors == []
