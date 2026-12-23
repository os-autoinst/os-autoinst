# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the Python s390x backend, matching t/29-backend-s390x.t."""

from __future__ import annotations

import pytest
import svirt_ssh_fakes
from svirt_ssh_fakes import FakeSSHClient

from os_autoinst.backend.base import Backend
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.s390x import S390X_CONSOLE, S390X_CONSOLE_CLASS, S390xBackend
from os_autoinst.console.base import Console
from os_autoinst.console.registry import ConsoleRegistry

CONSOLE_OVERRIDES = {
    "OS_AUTOINST_IMPL_CONSOLE_X3270": "python",
    "OS_AUTOINST_IMPL_CONSOLE_BOOTLOADER": "python",
    "OS_AUTOINST_IMPL_CONSOLE_WORKER": "python",
}
REMOTE_CONSOLES = {
    "bootloader": {"class": "consoles::bootloader"},
    "worker": {"class": "consoles::worker"},
}


class RecordingConsole(Console):
    """Record selection and deactivation instead of reaching a terminal."""

    def __init__(self, testapi_console, args=None, *, backend=None, variables=None):
        """Create the console with an unselected and enabled state."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self.selections = 0
        self.disabled = False
        self.screen_value = None

    def screen(self):
        """Return no screen so selection does not capture a screenshot."""
        return self.screen_value

    def select(self):
        """Count the selection and report that activation happened."""
        self.selections += 1
        return True

    def disable(self):
        """Record the deactivation."""
        self.disabled = True


class FailingConsole(Console):
    """Fail during selection the way a broken x3270 connection does."""

    def __init__(self, testapi_console, args=None, *, backend=None, variables=None):
        """Create the console with the activation error it will raise."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self.error_message = "x3270 activation failed"

    def select(self):
        """Raise the activation error the backend has to propagate."""
        raise RuntimeError(self.error_message)


def make_backend(variables, consoles=None, console_class=RecordingConsole):
    """Return an s390x backend whose registry can build the given fakes."""
    classes = {
        S390X_CONSOLE_CLASS: console_class,
        "consoles::bootloader": RecordingConsole,
        "consoles::worker": RecordingConsole,
    }
    registry = ConsoleRegistry(consoles or {}, classes=classes, env=CONSOLE_OVERRIDES, variables=variables)
    return S390xBackend(variables, registry=registry)


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    """Run every test in a scratch directory so the serial file stays local."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_dispatch_selects_the_s390x_backend():
    backend = Backend({"BACKEND": "s390x", "WORKER_HOSTNAME": "localhost"})
    assert isinstance(backend, S390xBackend)


def test_constructor_requires_the_worker_hostname():
    with pytest.raises(BackendError, match="Need variable WORKER_HOSTNAME"):
        S390xBackend()
    with pytest.raises(BackendError, match="Need variable WORKER_HOSTNAME"):
        S390xBackend({})


def test_constructor_keeps_an_empty_worker_hostname_like_the_perl_defined_check():
    backend = S390xBackend({"WORKER_HOSTNAME": ""})
    assert backend.variables == {"WORKER_HOSTNAME": ""}


def test_check_socket_reports_no_command_pipe_by_default():
    backend = make_backend({"WORKER_HOSTNAME": "localhost"})
    assert backend.check_socket(None) is False
    assert backend.check_socket(None, write=True) is False


def test_start_vm_truncates_the_serial_file_and_adds_the_x3270_console(workdir):
    backend = make_backend({"WORKER_HOSTNAME": "localhost"})
    (workdir / "serial0").write_text("stale serial output", encoding="utf-8")
    assert backend.do_start_vm() == 1
    assert (workdir / "serial0").stat().st_size == 0
    console = backend.console(S390X_CONSOLE)
    assert isinstance(console, RecordingConsole)
    assert console.backend is backend
    assert console.args == {}
    assert console.selections == 1
    assert backend.current_console is console


def test_start_vm_raises_the_console_selection_error():
    backend = make_backend({"WORKER_HOSTNAME": "localhost"}, console_class=FailingConsole)
    with pytest.raises(BackendError, match="x3270 activation failed"):
        backend.do_start_vm()


def test_stop_vm_deactivates_the_x3270_console_and_leaves_bootloader_and_worker_alone():
    backend = make_backend({"WORKER_HOSTNAME": "localhost"}, consoles=REMOTE_CONSOLES)
    backend.do_start_vm()
    bootloader = backend.console("bootloader")
    worker = backend.console("worker")
    backend.do_stop_vm()
    assert backend.console(S390X_CONSOLE).disabled is True
    assert backend.current_console is None
    assert bootloader.disabled is False
    assert worker.disabled is False


def test_generic_ssh_connection_uses_the_explicit_credentials(monkeypatch):
    svirt_ssh_fakes.install(monkeypatch)
    backend = make_backend({"WORKER_HOSTNAME": "localhost"})
    backend.new_ssh_connection(hostname="zvm.example.com", password="s3cret", username="linux", port=2222)
    hostname, options = FakeSSHClient.last.connection
    assert hostname == "zvm.example.com"
    assert options["username"] == "linux"
    assert options["password"] == "s3cret"
    assert options["port"] == 2222
    backend.close_ssh_connections()
    assert FakeSSHClient.last.closed is False


def test_generic_ssh_connection_defaults_to_root_on_port_22(monkeypatch):
    svirt_ssh_fakes.install(monkeypatch)
    backend = make_backend({"WORKER_HOSTNAME": "localhost"})
    backend.new_ssh_connection(hostname="zvm.example.com")
    _hostname, options = FakeSSHClient.last.connection
    assert options["username"] == "root"
    assert options["password"] is None
    assert options["port"] == 22


def test_generic_ssh_connection_keeps_a_cached_connection_open(monkeypatch):
    svirt_ssh_fakes.install(monkeypatch)
    backend = make_backend({"WORKER_HOSTNAME": "localhost"})
    first = backend.new_ssh_connection(hostname="zvm.example.com", password="pw", keep_open=True)
    second = backend.new_ssh_connection(hostname="zvm.example.com", password="pw", keep_open=True)
    assert second is first
    assert FakeSSHClient.last.transport.channel.closed is True
    backend.close_ssh_connections()
    assert FakeSSHClient.last.closed is True
    third = backend.new_ssh_connection(hostname="zvm.example.com", password="pw", keep_open=True)
    assert third is not first
