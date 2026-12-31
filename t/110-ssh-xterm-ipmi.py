# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest

from os_autoinst import vars as runtime_vars
from os_autoinst.console import ssh_xterm_ipmi
from os_autoinst.console.local_xvnc import LocalXvnc
from os_autoinst.console.ssh_xterm_ipmi import SshXtermIPMI


class FakeBackend:
    def __init__(self, *, ipmi_error=None):
        self.ipmi_error = ipmi_error
        self.ipmi_calls = []
        self.mc_resets = 0

    def ipmi_cmdline(self):
        return ["echo", "simulating", "ipmi"]

    def ipmitool(self, command):
        self.ipmi_calls.append(command)
        if self.ipmi_error is not None:
            raise RuntimeError(self.ipmi_error)
        return "ok"

    def do_mc_reset(self):
        self.mc_resets += 1


def prepare(monkeypatch):
    monkeypatch.setattr(LocalXvnc, "activate", lambda self: None)
    windows = []
    monkeypatch.setattr(SshXtermIPMI, "callxterm", lambda self, command, name: windows.append((command, name)) or 123)
    return windows


def test_start_sol_activates_serial_over_lan(monkeypatch):
    backend = FakeBackend()
    windows = prepare(monkeypatch)
    console = SshXtermIPMI("sshXtermIPMI", {"serial": "/dev/ttyS0"}, backend=backend, variables={})

    console.start_sol()

    assert backend.ipmi_calls == ["sol deactivate"]
    assert windows == [("echo simulating ipmi sol activate", "ipmitool:sshXtermIPMI")]
    assert console.xterm_pid == 123


def test_start_sol_accepts_already_deactivated(monkeypatch):
    backend = FakeBackend(ipmi_error="SOL payload already de-activated")
    prepare(monkeypatch)
    console = SshXtermIPMI("sshXtermIPMI", {}, backend=backend, variables={})

    console.start_sol()

    assert backend.ipmi_calls == ["sol deactivate"]
    assert console.xterm_pid == 123


def test_start_sol_rejects_unexpected_ipmi_response(monkeypatch):
    backend = FakeBackend(ipmi_error="something else")
    prepare(monkeypatch)
    console = SshXtermIPMI("sshXtermIPMI", {}, backend=backend, variables={})

    with pytest.raises(RuntimeError, match="Unexpected IPMI response: something else"):
        console.start_sol()


def test_activate_starts_screen_and_resets_reconnects(monkeypatch):
    backend = FakeBackend()
    prepare(monkeypatch)
    console = SshXtermIPMI("sshXtermIPMI", {}, backend=backend, variables={})
    console.reconnects = 9

    console.activate()

    assert console.reconnects == 0
    assert console.xterm_pid == 123


def test_reset_deactivates_only_when_active():
    backend = FakeBackend()
    console = SshXtermIPMI("sshXtermIPMI", {}, backend=backend, variables={})

    console.reset()
    assert backend.ipmi_calls == []

    console.activated = True
    console.reset()
    assert backend.ipmi_calls == ["sol deactivate"]
    assert console.activated is False


def test_disable_resets_and_closes_display(monkeypatch):
    backend = FakeBackend()
    monkeypatch.setattr(LocalXvnc, "disable", lambda self: setattr(self, "display_closed", True))
    console = SshXtermIPMI("sshXtermIPMI", {}, backend=backend, variables={})
    console.activated = True

    console.disable()

    assert backend.ipmi_calls == ["sol deactivate"]
    assert console.activated is False
    assert console.display_closed is True


def test_do_mc_reset_only_when_active():
    backend = FakeBackend()
    console = SshXtermIPMI("sshXtermIPMI", {}, backend=backend, variables={})

    console.do_mc_reset()
    assert backend.mc_resets == 0

    console.activated = True
    console.do_mc_reset()
    assert backend.mc_resets == 1
    assert console.activated is False


def test_current_screen_returns_screen_while_xterm_lives(monkeypatch):
    monkeypatch.delitem(runtime_vars._VARS, "IPMI_SOL_MAX_RECONNECTS", raising=False)
    monkeypatch.setattr(LocalXvnc, "current_screen", lambda self: "screen")
    monkeypatch.setattr(ssh_xterm_ipmi.os, "waitpid", lambda pid, options: (0, 0))
    console = SshXtermIPMI("sshXtermIPMI", {}, backend=FakeBackend(), variables={})
    console.xterm_pid = 123

    assert console.current_screen() == "screen"
    assert console.reconnects == 0


def test_current_screen_reconnects_until_limit(monkeypatch, capsys):
    monkeypatch.setitem(runtime_vars._VARS, "IPMI_SOL_MAX_RECONNECTS", 1)
    monkeypatch.setattr(LocalXvnc, "current_screen", lambda self: "screen")
    monkeypatch.setattr(ssh_xterm_ipmi.os, "waitpid", lambda pid, options: (123, 0))
    monkeypatch.setattr(ssh_xterm_ipmi, "_sleep", lambda _seconds: None)
    backend = FakeBackend()
    prepare(monkeypatch)
    console = SshXtermIPMI("sshXtermIPMI", {}, backend=backend, variables={})
    console.xterm_pid = 123
    starts = []
    console.start_sol = lambda: starts.append(True)

    with pytest.raises(RuntimeError, match="Too many IPMI SOL errors"):
        console.current_screen()

    assert starts == [True]
    assert console.reconnects == 2
    assert "IPMI SOL connection died, reconnect 1 / 1" in capsys.readouterr().err
