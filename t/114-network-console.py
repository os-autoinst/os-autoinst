# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest

from os_autoinst import impl_switch
from os_autoinst import vars as runtime_vars
from os_autoinst.console.network_console import NetworkConsole
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.console.ssh_iucvconn import SshIucvconn
from os_autoinst.console.ssh_serial import SSHSerial
from os_autoinst.console.ssh_x3270 import SshX3270
from os_autoinst.console.ssh_xterm_ipmi import SshXtermIPMI
from os_autoinst.console.ssh_xterm_vt import SshXtermVt
from os_autoinst.console.tty_console import TtyConsole


class ConsoleError(Exception):
    error = "backend exploded"

    def rethrow(self):
        return None


class RecordingConsole(NetworkConsole):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.connected = None

    def connect_remote(self, args):
        self.connected = args
        return "connected"


def test_ssh_port_resolution(monkeypatch):
    console = NetworkConsole("sut", {})
    assert console.ssh_port({}) == 22

    monkeypatch.setitem(runtime_vars._VARS, "SUT_SSH_PORT", 10022)
    assert console.ssh_port({}) == 10022
    assert console.ssh_port({"port": 2222}) == 2222
    assert console.ssh_port({"port": 0}) == 0
    assert console.ssh_port({"port": None}) == 10022


def test_network_console_activate_connects_and_returns():
    console = RecordingConsole("sut", {"hostname": "testhost"})

    assert console.activate() == "connected"
    assert console.connected == {"hostname": "testhost"}


def test_network_console_activate_returns_backend_error():
    class FailingConsole(RecordingConsole):
        def connect_remote(self, args):
            raise ConsoleError

    console = FailingConsole("sut", {})

    assert console.activate() == {"error": "backend exploded"}


def test_network_console_activate_reraises_other_errors():
    class FailingConsole(RecordingConsole):
        def connect_remote(self, args):
            raise ValueError("unexpected")

    console = FailingConsole("sut", {})

    with pytest.raises(ValueError, match="unexpected"):
        console.activate()


def test_network_console_default_connect_remote():
    console = NetworkConsole("sut", {})

    assert console.connect_remote({}) is None


@pytest.mark.parametrize(
    ("class_name", "console_class"),
    [
        ("consoles::sshSerial", SSHSerial),
        ("ssh-serial", SSHSerial),
        ("consoles::sshXtermVt", SshXtermVt),
        ("ssh-xterm", SshXtermVt),
        ("consoles::sshXtermIPMI", SshXtermIPMI),
        ("ipmi-xterm", SshXtermIPMI),
        ("consoles::sshIucvconn", SshIucvconn),
        ("ssh-iucvconn", SshIucvconn),
        ("consoles::sshX3270", SshX3270),
        ("ssh-x3270", SshX3270),
        ("consoles::ttyConsole", TtyConsole),
        ("tty-console", TtyConsole),
        ("consoles::network_console", NetworkConsole),
        ("network_console", NetworkConsole),
    ],
)
def test_new_consoles_are_registered(class_name, console_class):
    registry = ConsoleRegistry(
        {"console": {"class": class_name, "args": {"hostname": "testhost"}}},
        env={"OS_AUTOINST_IMPL_CONSOLE_CONSOLE": "python"},
        variables={},
    )

    assert isinstance(registry.console("console"), console_class)


@pytest.mark.parametrize(
    ("backend", "class_name"),
    [
        ("vagrant", "consoles::sshSerial"),
        ("spvm", "consoles::sshXtermVt"),
        ("pvm_hmc", "consoles::sshXtermVt"),
        ("ipmi", "consoles::sshXtermIPMI"),
        ("s390x", "consoles::sshIucvconn"),
        ("s390x", "consoles::sshX3270"),
        ("qemu", "consoles::ttyConsole"),
        ("qemu", "consoles::network_console"),
    ],
)
def test_new_consoles_select_for_their_backend(backend, class_name):
    registry = ConsoleRegistry(
        {"console": {"class": class_name, "args": {}}},
        env={"OS_AUTOINST_IMPL_BACKEND": "python"},
        variables={"BACKEND": backend},
    )

    assert registry.implementation("console") == "python"


def test_new_console_legacy_override_runs_the_current_implementation(monkeypatch):
    messages = []
    monkeypatch.setattr(impl_switch.log, "fctwarn", messages.append)
    impl_switch.reset_legacy_warnings()
    registry = ConsoleRegistry(
        {"console": {"class": "consoles::sshSerial", "args": {}}},
        env={"OS_AUTOINST_IMPL_BACKEND": "python", "OS_AUTOINST_IMPL_CONSOLE_CONSOLE": "legacy"},
        variables={"BACKEND": "vagrant"},
    )

    assert registry.implementation("console") == "python"
    assert messages == [impl_switch.warning_text("OS_AUTOINST_IMPL_CONSOLE_CONSOLE")]
