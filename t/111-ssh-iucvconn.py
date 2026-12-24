# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest

from os_autoinst import vars as runtime_vars
from os_autoinst.console.ssh_iucvconn import SshIucvconn


class FakeChannel:
    def __init__(self, *, exec_result=True):
        self.exec_result = exec_result
        self.commands = []
        self.calls = []

    def error_string(self):
        return "ssh error"

    def blocking(self, mode):
        self.calls.append(("blocking", mode))

    def pty(self, mode):
        self.calls.append(("pty", mode))

    def exec(self, command):
        self.commands.append(command)
        return self.exec_result


class FakeTtyConnection:
    def __init__(self, channel):
        self.channel_result = channel

    def error_string(self):
        return "tty error"

    def channel(self):
        return self.channel_result

    def die_with_error(self):
        raise RuntimeError("no channel")


class FakeBackend:
    def __init__(self, ttyconn, ssh, serialchan, stop_result=None):
        self.ttyconn = ttyconn
        self.ssh = ssh
        self.serialchan = serialchan
        self.stop_result = stop_result
        self.new_kwargs = None
        self.serial_kwargs = None
        self.stop_calls = 0

    def new_ssh_connection(self, **kwargs):
        self.new_kwargs = kwargs
        return self.ttyconn

    def start_ssh_serial(self, **kwargs):
        self.serial_kwargs = kwargs
        return self.ssh, self.serialchan

    def stop_ssh_serial(self):
        self.stop_calls += 1
        return self.stop_result


def make_console(*, exec_result=True, channel=None, stop_result=None):
    ttychan = FakeChannel(exec_result=exec_result)
    serialchan = FakeChannel(exec_result=exec_result)
    ttyconn = FakeTtyConnection(ttychan if channel is None else channel)
    ssh = FakeChannel(exec_result=exec_result)
    backend = FakeBackend(ttyconn, ssh, serialchan, stop_result=stop_result)
    console = SshIucvconn("ssh-iucvconn", {"hostname": "testhost", "password": "secret"}, backend=backend)
    return console, backend, ttychan, serialchan


def test_connect_remote_grabs_guest_console(monkeypatch, capsys):
    monkeypatch.setitem(runtime_vars._VARS, "ZVM_GUEST", "guest.what")
    console, backend, ttychan, serialchan = make_console()

    console.connect_remote(console.args)

    assert backend.new_kwargs == {"hostname": "testhost", "password": "secret", "username": "root", "port": 22}
    assert backend.serial_kwargs == backend.new_kwargs
    assert ttychan.calls == [("blocking", 0), ("pty", 1)]
    assert ttychan.commands == ["smart_agetty hvc0"]
    assert backend.ssh.calls == [("blocking", 1), ("blocking", 0)]
    assert serialchan.commands == ["iucvconn guest lnxhvc0"]
    assert "serial console for guest: guest" in capsys.readouterr().err
    assert console.screen() is None
    console.kill_ssh()
    assert backend.stop_calls == 1


def test_connect_remote_reports_failed_commands(monkeypatch, capsys):
    monkeypatch.setitem(runtime_vars._VARS, "ZVM_GUEST", "guest.what")
    console, _backend, _ttychan, _serialchan = make_console(exec_result=False)

    console.connect_remote(console.args)

    err = capsys.readouterr().err
    assert 'Unable to execute "smart_agetty hvc0" at this point: tty error' in err
    assert "ssh iucvconn: unable to grab serial console at this point: ssh error" in err


@pytest.mark.parametrize(
    ("args", "configured", "expected"),
    [
        ({"port": 10022}, None, 10022),
        ({}, None, 22),
        ({}, 10022, 10022),
        ({"port": 2222}, 10022, 2222),
    ],
)
def test_connect_remote_uses_configured_port(monkeypatch, args, configured, expected):
    monkeypatch.delitem(runtime_vars._VARS, "ZVM_GUEST", raising=False)
    if configured is not None:
        monkeypatch.setitem(runtime_vars._VARS, "SUT_SSH_PORT", configured)
    ttychan = FakeChannel()
    serialchan = FakeChannel()
    backend = FakeBackend(FakeTtyConnection(ttychan), FakeChannel(), serialchan)
    console = SshIucvconn("ssh-iucvconn", {"hostname": "testhost", "password": "secret", **args}, backend=backend)

    console.connect_remote(console.args)

    assert backend.new_kwargs["port"] == expected
    assert backend.serial_kwargs["port"] == expected


def test_connect_remote_without_guest_name(monkeypatch, capsys):
    monkeypatch.setitem(runtime_vars._VARS, "ZVM_GUEST", "guest")
    console, _backend, _ttychan, serialchan = make_console()

    console.connect_remote(console.args)

    assert serialchan.commands == ["iucvconn None lnxhvc0"]
    assert "serial console for guest: None" in capsys.readouterr().err


def test_connect_remote_without_zvm_guest(monkeypatch, capsys):
    monkeypatch.delitem(runtime_vars._VARS, "ZVM_GUEST", raising=False)
    console, _backend, _ttychan, serialchan = make_console()

    console.connect_remote(console.args)

    assert serialchan.commands == ["iucvconn None lnxhvc0"]
    assert "serial console for guest: None" in capsys.readouterr().err


def test_connect_remote_channel_failure():
    console, _backend, _ttychan, _serialchan = make_console()
    console.backend.ttyconn.channel_result = None

    with pytest.raises(RuntimeError, match="no channel"):
        console.connect_remote(console.args)
