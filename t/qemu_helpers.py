# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared fixtures for the QEMU builder tests."""

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import json
import socket
import threading
from pathlib import Path

from os_autoinst.qemu.qmp import QmpClient


class FakeQmpServer:
    def __init__(self, path, replies):
        self.path = path
        self.replies = list(replies)
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.error = None

    def start(self):
        self.thread.start()
        for _ in range(1000):
            if Path(self.path).exists():
                break
            threading.Event().wait(0.001)
        return self

    def run(self):
        try:  # ruff: ignore[too-many-statements-in-try-clause]
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(self.path)
                server.listen(1)
                connection, _ = server.accept()
                with connection:
                    connection.sendall(b'{"QMP": {"version": {}}}\n')
                    stream = connection.makefile("rwb", buffering=0)
                    for reply in self.replies:
                        stream.readline()
                        for message in reply:
                            stream.write((json.dumps(message) + "\n").encode())
        except Exception as err:  # ruff: ignore[blind-except]
            self.error = err

    def join(self):
        self.thread.join(5)
        assert self.error is None


def drive_convert(device, *, compress=True):
    return device.gen_qemu_img_convert("out", "hd0", compress=compress)


def _assert_qmp_ready(socket_path):
    client = QmpClient(str(socket_path), attempts=50, interval=0.01).connect()
    client.negotiate_capabilities()
    assert client.qmp_cmd("query-status")["return"]["status"] in {"prelaunch", "running"}
    client.close()
