# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest
import svirt_ssh_fakes

from os_autoinst import vars as runtime_vars
from os_autoinst.backend.svirt import SshSession
from os_autoinst.console import ssh_serial
from os_autoinst.console.ssh_serial import SSHSerial


class FakeChannel:
    def __init__(self, *, pty_result=True, shell_result=True):
        self.pty_result = pty_result
        self.shell_result = shell_result
        self.calls = []

    def pty(self, *args):
        self.calls.append(("pty", args))
        return self.pty_result

    def ext_data(self, mode):
        self.calls.append(("ext_data", mode))

    def shell(self):
        self.calls.append(("shell",))
        return self.shell_result

    def blocking(self, mode):
        self.calls.append(("blocking", mode))
        return mode


class FakeSSH:
    def __init__(self, channel=None):
        self.channel_result = channel
        self.hostname = "testhost"
        self.disconnected = False

    def channel(self):
        return self.channel_result

    def die_with_error(self, message=""):
        raise RuntimeError(message or "ssh failure")

    def disconnect(self):
        self.disconnected = True


class FakeBackend:
    def __init__(self, ssh):
        self.ssh = ssh
        self.kwargs = None

    def new_ssh_connection(self, **kwargs):
        self.kwargs = kwargs
        return self.ssh


def test_ssh_serial_defaults_and_disable(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ssh_serial, "get_password", lambda: "fallback")
    monkeypatch.chdir(tmp_path)
    channel = FakeChannel()
    ssh = FakeSSH(channel)
    backend = FakeBackend(ssh)
    console = SSHSerial("ssh-serial", {"hostname": "testhost"}, backend=backend)

    console.activate()

    assert backend.kwargs == {
        "hostname": "testhost",
        "password": "fallback",
        "username": "root",
        "use_ssh_agent": 0,
        "port": 22,
    }
    assert channel.calls == [
        ("pty", ("dumb", {"echo": 1}, 2048)),
        ("ext_data", "merge"),
        ("shell",),
        ("blocking", 0),
    ]
    assert console.screen() is not None
    assert console.is_serial_terminal() is True
    assert (tmp_path / "serial_terminal.txt").exists()

    console.disable()
    assert ssh.disconnected is True
    assert console.screen() is None
    assert "Closing SSH connection with testhost" in capsys.readouterr().err
    console.disable()


def test_ssh_serial_explicit_arguments_and_port(monkeypatch, tmp_path):
    monkeypatch.setitem(runtime_vars._VARS, "SUT_SSH_PORT", 10022)
    channel = FakeChannel()
    backend = FakeBackend(FakeSSH(channel))
    logfile = tmp_path / "serial.log"
    console = SSHSerial(
        "ssh-serial",
        {
            "hostname": "testhost",
            "password": "secret",
            "username": "user",
            "use_ssh_agent": 1,
            "pty_cols": 80,
            "port": 2222,
            "logfile": str(logfile),
        },
        backend=backend,
    )

    console.activate()

    assert backend.kwargs == {
        "hostname": "testhost",
        "password": "secret",
        "username": "user",
        "use_ssh_agent": 1,
        "port": 2222,
    }
    assert channel.calls[0] == ("pty", ("dumb", {"echo": 1}, 80))
    assert logfile.exists()


def test_ssh_serial_uses_sut_ssh_port(monkeypatch, tmp_path):
    monkeypatch.setitem(runtime_vars._VARS, "SUT_SSH_PORT", 10022)
    backend = FakeBackend(FakeSSH(FakeChannel()))
    console = SSHSerial("ssh-serial", {"hostname": "testhost", "logfile": str(tmp_path / "log")}, backend=backend)

    console.activate()

    assert backend.kwargs["port"] == 10022


def test_ssh_serial_activate_drives_a_real_channel_with_the_net_ssh2_surface(monkeypatch, tmp_path):
    svirt_ssh_fakes.install(monkeypatch)
    channel = svirt_ssh_fakes.FakeParamikoChannel()
    session = SshSession("testhost", password="pw")
    svirt_ssh_fakes.FakeSSHClient.last.transport.channel = channel
    console = SSHSerial(
        "ssh-serial",
        {"hostname": "testhost", "password": "pw", "logfile": str(tmp_path / "serial_terminal.txt")},
        backend=FakeBackend(session),
    )

    console.activate()

    assert channel.pty_kwargs == {"term": "dumb", "width": 2048, "height": 24}
    assert channel.combine_stderr is True
    assert channel.shell_requested is True
    assert console.screen().ssh_channel.blocking() is False
    assert session.hostname == "testhost"


def test_ssh_serial_requires_hostname():
    console = SSHSerial("ssh-serial", {}, backend=FakeBackend(FakeSSH(FakeChannel())))

    with pytest.raises(RuntimeError, match="we need a hostname to ssh to"):
        console.activate()


@pytest.mark.parametrize("failure", ["channel", "pty", "shell"])
def test_ssh_serial_startup_failures(failure, tmp_path):
    channel = FakeChannel(pty_result=failure != "pty", shell_result=failure != "shell")
    ssh = FakeSSH(None if failure == "channel" else channel)
    console = SSHSerial(
        "ssh-serial", {"hostname": "testhost", "logfile": str(tmp_path / "log")}, backend=FakeBackend(ssh)
    )

    with pytest.raises(
        RuntimeError, match=r"ssh failure|Cannot open SSH channel|PTY request failed|Failed to start remote shell"
    ):
        console.activate()
