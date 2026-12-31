# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest

from os_autoinst import vars as runtime_vars
from os_autoinst.console import ssh_xterm_vt
from os_autoinst.console.local_xvnc import LocalXvnc
from os_autoinst.console.ssh_xterm_vt import SshXtermVt


class FakeConnection:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeChannel:
    def __init__(self, *, exec_result=True):
        self.exec_result = exec_result
        self.commands = []
        self.blocking_calls = []

    def error_string(self):
        return "ssh error"

    def exec(self, command):
        self.commands.append(command)
        return self.exec_result

    def blocking(self, mode):
        self.blocking_calls.append(mode)


class FakeBackend:
    def __init__(self, *, exec_result=True):
        self.exec_result = exec_result
        self.start_kwargs = None
        self.stop_calls = 0
        self.ssh = FakeChannel(exec_result=exec_result)
        self.serialchan = FakeChannel(exec_result=exec_result)

    def start_ssh_serial(self, **kwargs):
        self.start_kwargs = kwargs
        return self.ssh, self.serialchan

    def stop_ssh_serial(self):
        self.stop_calls += 1


def prepare(monkeypatch, backend):
    monkeypatch.setattr(LocalXvnc, "activate", lambda self: None)
    monkeypatch.setattr(ssh_xterm_vt, "_ssh_port_open", lambda hostname, port: True)
    windows = []
    monkeypatch.setattr(SshXtermVt, "callxterm", lambda self, command, name: windows.append((command, name)) or 7)
    return windows


def test_activate_starts_serial_console(monkeypatch, capsys):
    backend = FakeBackend()
    windows = prepare(monkeypatch, backend)
    console = SshXtermVt(
        "sut",
        {"hostname": "testhost", "password": "secret", "serial": "/dev/ttyS0", "port": 10022, "gui": 1},
        backend=backend,
        variables={},
    )

    console.activate()

    assert backend.start_kwargs == {
        "hostname": "testhost",
        "password": "secret",
        "username": "root",
        "port": 10022,
    }
    assert backend.ssh.blocking_calls == [1, 0]
    assert backend.serialchan.commands == ["/dev/ttyS0"]
    assert "ssh xterm vt: grabbing serial console" in capsys.readouterr().err
    command, name = windows[0]
    assert "-X" in command
    assert "-p 10022 root@testhost" in command
    assert name == "ssh:sut"


def test_activate_without_serial_uses_password_fallback(monkeypatch, capsys):
    backend = FakeBackend()
    windows = prepare(monkeypatch, backend)
    monkeypatch.setattr(ssh_xterm_vt, "get_password", lambda: "fallback")
    monkeypatch.setitem(runtime_vars._VARS, "SSH_XTERM_WAIT_SUT_ALIVE_TIMEOUT", 3)
    console = SshXtermVt("sut", {"hostname": "testhost"}, backend=backend, variables={})

    console.activate()

    assert backend.start_kwargs is None
    assert "Wait for SSH on host testhost (timeout: 3.0)" in capsys.readouterr().err
    assert windows[0][1] == "ssh:sut"


def test_activate_warns_when_sut_port_is_closed(monkeypatch, capsys):
    backend = FakeBackend()
    prepare(monkeypatch, backend)
    monkeypatch.setattr(ssh_xterm_vt, "_ssh_port_open", lambda hostname, port: False)
    monkeypatch.setattr(ssh_xterm_vt, "_sleep", lambda _seconds: None)
    clock = iter([0.0, 0.0, 2.0])
    monkeypatch.setattr(ssh_xterm_vt, "_now", lambda: next(clock))
    monkeypatch.setitem(runtime_vars._VARS, "SSH_XTERM_WAIT_SUT_ALIVE_TIMEOUT", 0)
    console = SshXtermVt("sut", {"hostname": "testhost"}, backend=backend, variables={})

    console.activate()

    assert "does not seems to have an active SSH server" in capsys.readouterr().err


def test_activate_reports_failed_serial_grab(monkeypatch, capsys):
    backend = FakeBackend(exec_result=False)
    prepare(monkeypatch, backend)
    console = SshXtermVt("sut", {"hostname": "testhost", "serial": "/dev/ttyS0"}, backend=backend, variables={})

    console.activate()

    assert "unable to grab serial console at this point: ssh error" in capsys.readouterr().err


def test_activate_requires_hostname(monkeypatch):
    monkeypatch.setattr(LocalXvnc, "activate", lambda self: None)
    console = SshXtermVt("sut", {}, backend=FakeBackend(), variables={})

    with pytest.raises(RuntimeError, match="we need a hostname to ssh to"):
        console.activate()


def test_wait_for_ssh_port_defaults(monkeypatch):
    monkeypatch.setattr(ssh_xterm_vt, "_ssh_port_open", lambda hostname, port: True)
    console = SshXtermVt("sut", {}, variables={})

    assert console.wait_for_ssh_port("testhost") is True


def test_wait_for_ssh_port_times_out(monkeypatch, capsys):
    monkeypatch.setattr(ssh_xterm_vt, "_ssh_port_open", lambda hostname, port: False)
    monkeypatch.setattr(ssh_xterm_vt, "_sleep", lambda _seconds: None)
    clock = iter([0.0, 0.0, 2.0])
    monkeypatch.setattr(ssh_xterm_vt, "_now", lambda: next(clock))
    console = SshXtermVt("sut", {}, variables={})

    assert console.wait_for_ssh_port("testhost", timeout=0) is False
    assert "Wait for SSH on host testhost (timeout: 0.0)" in capsys.readouterr().err


def test_ssh_port_open_handles_connections(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setattr(ssh_xterm_vt.socket, "create_connection", lambda address, timeout: connection)
    assert ssh_xterm_vt._ssh_port_open("testhost", 22) is True
    assert connection.closed is True

    def refuse(address, timeout):
        raise OSError("connection refused")

    monkeypatch.setattr(ssh_xterm_vt.socket, "create_connection", refuse)
    assert ssh_xterm_vt._ssh_port_open("testhost", 22) is False


def test_kill_ssh():
    backend = FakeBackend()
    console = SshXtermVt("sut", {}, backend=backend, variables={})

    console.kill_ssh()

    assert backend.stop_calls == 1
