# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, float-equality-comparison]
import os
import socket
from types import SimpleNamespace

import pytest

from os_autoinst.backend import qemu as qemu_module
from os_autoinst.backend.qemu import QemuBackend


@pytest.fixture
def diagnostics(monkeypatch):
    collected = []
    monkeypatch.setattr(qemu_module.log, "diag", collected.append)
    return collected


def test_read_qemupipe(monkeypatch):
    backend = QemuBackend()
    assert backend.read_qemupipe() == 0

    r, w = os.pipe()
    backend.qemupipe = r
    try:
        os.write(w, b"qemu-system-x86_64: line1\n")
        bytes_read = backend.read_qemupipe()
        assert bytes_read > 0

        # Empty read
        os.close(w)
        assert backend.read_qemupipe() == 0

        # Read error on closed fd
        os.close(r)
        assert backend.read_qemupipe() == 0
    finally:
        backend.qemupipe = None


def test_check_socket(monkeypatch):
    backend = QemuBackend()
    backend.qemupipe = 42

    # 1. qemupipe write check
    assert backend.check_socket(42, write=True) is True

    # 2. qemupipe read with data
    monkeypatch.setattr(backend, "read_qemupipe", lambda: 10)
    assert backend.check_socket(42, write=False) is True

    # 3. qemupipe read EOF triggers close_pipes
    closed = []
    backend.close_pipes = lambda: closed.append(True)
    monkeypatch.setattr(backend, "read_qemupipe", lambda: 0)
    assert backend.check_socket(42, write=False) is True
    assert closed == [True]

    # 4. other socket delegates to super
    super_checked = []
    monkeypatch.setattr(
        qemu_module.Backend,
        "check_socket",
        lambda self, handle, write=False: super_checked.append((handle, write)) or True,
    )
    assert backend.check_socket(100, write=False) is True
    assert super_checked == [(100, False)]


def test_is_shutdown(diagnostics):
    backend = QemuBackend()

    backend.handle_qmp_command = lambda cmd: {"return": {"status": "shutdown"}}
    assert backend.is_shutdown() == 1

    backend.handle_qmp_command = lambda cmd: {"return": {"status": "running"}}
    assert backend.is_shutdown() == 0
    assert any("QEMU status is not 'shutdown'" in diag for diag in diagnostics)

    backend.handle_qmp_command = lambda cmd: {}
    assert backend.is_shutdown() == 0


def test_stop_qemu_and_do_stop_vm():
    backend = QemuBackend()
    stopped_proc = []
    backend.proc.stop_qemu = lambda: stopped_proc.append(True)
    deleted_fifos = []
    backend._stop_children_processes = lambda: deleted_fifos.append("children")

    backend.stop_qemu()
    assert stopped_proc == [True]
    assert deleted_fifos == ["children"]

    # do_stop_vm with wait_finish
    waited = []
    saved_state = []
    backend.variables["QEMU_WAIT_FINISH"] = 1
    backend.proc.qemu_pid = lambda: 1234
    backend.proc.waitpid = lambda: waited.append(1234)
    backend.proc.save_state = lambda: saved_state.append(True)

    backend.do_stop_vm()
    assert waited == [1234]
    assert saved_state == [True]

    # do_stop_vm without wait_finish
    backend.variables.clear()
    backend.do_stop_vm()


def test_close_pipes_branching():
    backend = QemuBackend()
    backend.started = True
    stopped_vm = []
    backend.do_stop_vm = lambda: stopped_vm.append(True)

    r, w = os.pipe()
    backend.qemupipe = r
    backend.select_read.add(r, "qemu_pipe")
    backend.select_write.add(r, "qemu_pipe")

    fake_qmp = SimpleNamespace(closed=False)
    fake_qmp.close = lambda: setattr(fake_qmp, "closed", True)
    backend.qmpsocket = fake_qmp

    # stop_only_qemu prevents super close_pipes
    backend.stop_only_qemu = True
    backend.close_pipes()
    assert stopped_vm == [True]
    assert backend.qemupipe is None
    assert fake_qmp.closed is True
    os.close(w)

    # expected_shutdown prevents super close_pipes
    backend.started = False
    backend.stop_only_qemu = False
    backend.expected_shutdown = True
    backend.close_pipes()

    # closeall forces super close_pipes
    backend.expected_shutdown = False
    backend.close_pipes(_closeall=True)


def test_close_pipes_keeps_process_owned_output_descriptor():
    backend = QemuBackend()
    read_fd, write_fd = os.pipe()
    backend.qemupipe = read_fd
    backend.select_read.add(read_fd, "qemu_pipe")
    backend.proc.close_output = lambda: True
    backend.close_pipes()
    assert backend.qemupipe is None
    os.fstat(read_fd)
    os.close(read_fd)
    os.close(write_fd)


def test_assert_port_availability_method(monkeypatch):
    def connect_to_port(self, address):
        assert address == ("127.0.0.1", 1111)

    monkeypatch.setattr(socket.socket, "connect", connect_to_port)
    with pytest.raises(RuntimeError, match="is already in use"):
        QemuBackend._assert_port_availability(1111, "service")
