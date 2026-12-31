# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest

from os_autoinst import vars as runtime_vars
from os_autoinst.console import ssh_x3270
from os_autoinst.console.ssh_x3270 import SshX3270


class FakeS3270:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.sent = []

    def send_3270(self, command):
        self.sent.append(command)
        if command == "Snap(Ascii)":
            return {"command_output": self.outputs.pop(0)}
        return {"command_status": "ok"}


class FakeBackend:
    def __init__(self):
        self.consoles = {"worker": {"DISPLAY": ":1"}}


def test_activate_connects_and_supplies_password(monkeypatch, capsys):
    monkeypatch.setitem(runtime_vars._VARS, "PARMFILE", {"Hostname": "testhost"})
    monkeypatch.setattr(ssh_x3270, "get_password", lambda: "secret")
    s3270 = FakeS3270([["Connecting to testhost..."], ["Password: "]])
    monkeypatch.setattr(SshX3270, "new_3270_console", lambda self, args: {"console": s3270}, raising=False)
    console = SshX3270("sshX3270", {"port": 10022}, backend=FakeBackend(), variables={})

    console.activate()

    output = capsys.readouterr().out
    assert "Connecting to testhost..." in output
    assert "secret" not in output
    assert s3270.sent[0].startswith('Connect("-e TERM=vt100 ssh ')
    assert "-p 10022 root@testhost; read" in s3270.sent[0]
    assert s3270.sent[1:] == [
        "Snap",
        "Snap(Ascii)",
        "Snap",
        "Snap(Ascii)",
        'String("secret")',
        "ENTER",
    ]


def test_activate_times_out_without_password_prompt(monkeypatch):
    monkeypatch.setitem(runtime_vars._VARS, "PARMFILE", {"Hostname": "testhost"})
    monkeypatch.setattr(ssh_x3270, "get_password", lambda: "secret")
    monkeypatch.setattr(ssh_x3270, "_sleep", lambda _seconds: None)
    s3270 = FakeS3270([["Connecting..."]] * 10)
    monkeypatch.setattr(SshX3270, "new_3270_console", lambda self, args: {"console": s3270}, raising=False)
    console = SshX3270("sshX3270", {}, backend=FakeBackend(), variables={})

    with pytest.raises(RuntimeError, match="ssh password prompt timeout"):
        console.activate()

    assert s3270.sent[-1] == "Snap(Ascii)"


def test_activate_without_prompt_attempts_sends_password(monkeypatch):
    monkeypatch.setitem(runtime_vars._VARS, "PARMFILE", {"Hostname": "testhost"})
    monkeypatch.setattr(ssh_x3270, "get_password", lambda: "secret")
    monkeypatch.setattr(ssh_x3270, "PROMPT_ATTEMPTS", [])
    s3270 = FakeS3270([])
    monkeypatch.setattr(SshX3270, "new_3270_console", lambda self, args: {"console": s3270}, raising=False)
    console = SshX3270("sshX3270", {}, backend=FakeBackend(), variables={})

    console.activate()

    assert s3270.sent == [
        (
            'Connect("-e TERM=vt100 ssh -o TCPKeepAlive=yes -o ServerAliveCountMax=480 '
            "-o ServerAliveInterval=60 -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no "
            '-o PubkeyAuthentication=no root@testhost; read")'
        ),
        'String("secret")',
        "ENTER",
    ]


def test_ssh_port_resolution(monkeypatch):
    monkeypatch.delitem(runtime_vars._VARS, "SUT_SSH_PORT", raising=False)
    console = SshX3270("sshX3270", {}, variables={})
    assert console.ssh_port({}) == 22

    monkeypatch.setitem(runtime_vars._VARS, "SUT_SSH_PORT", 10022)
    assert console.ssh_port({}) == 10022
    assert console.ssh_port({"port": 2222}) == 2222
