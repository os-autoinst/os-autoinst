# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, unused-function-argument, unused-lambda-argument, too-many-arguments, magic-value-comparison, hardcoded-password-string, hardcoded-password-func-arg, boolean-positional-value-in-call]

import io

import pytest
from ipmi_helpers import SOL_CLASS, DummyConsole, FakeConsole, FakeSelector, make_registry, make_vars

from os_autoinst import impl_switch
from os_autoinst.console import ipmi_sol
from os_autoinst.console.ipmi_sol import IpmiSol


@pytest.fixture
def sol_diags(monkeypatch):
    collected = []
    monkeypatch.setattr(ipmi_sol.log, "diag", collected.append)
    return collected


@pytest.fixture
def sol_sleeps(monkeypatch):
    recorded = []

    def record(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(ipmi_sol, "_sleep", record)
    return recorded


def test_sol_cmdline_contains_credentials_and_workarounds():
    console = IpmiSol("sol", {}, variables=make_vars())
    assert console.sol_cmdline() == [
        "/usr/sbin/ipmiconsole",
        "-h",
        "fake_HOSTNAME",
        "-u",
        "fake_USER",
        "-p",
        "fake_PASSWORD",
        "--dumponly",
        "-W",
        "nochecksumcheck",
    ]


def test_activate_keeps_the_write_end_and_logs_the_pid(monkeypatch, sol_diags):
    console = IpmiSol("sol", {})
    closed = []
    monkeypatch.setattr(ipmi_sol.os, "pipe", lambda: (11, 12))
    monkeypatch.setattr(ipmi_sol.os, "setpgrp", lambda: None)
    monkeypatch.setattr(ipmi_sol.os, "fork", lambda: 4242)
    monkeypatch.setattr(ipmi_sol.os, "close", closed.append)

    console.activate()
    assert closed == [11]
    assert (console.serial_pipe, console.serial_pid) == (12, 4242)
    assert sol_diags == ["started ipmiconsole 4242"]


def test_activate_streams_in_the_child_process(monkeypatch):
    console = IpmiSol("sol", {})
    closed, grabs, exits = [], [], []
    monkeypatch.setattr(ipmi_sol.os, "pipe", lambda: (11, 12))
    monkeypatch.setattr(ipmi_sol.os, "setpgrp", lambda: None)
    monkeypatch.setattr(ipmi_sol.os, "fork", lambda: 0)
    monkeypatch.setattr(ipmi_sol.os, "close", closed.append)
    monkeypatch.setattr(ipmi_sol.os, "_exit", exits.append)
    monkeypatch.setattr(console, "serial_grab", lambda: grabs.append(1))

    console.activate()
    assert closed == [12]
    assert console.serial_pipe == 11
    assert grabs == [1]
    assert exits == [0]


def test_serial_grab_writes_console_lines_and_stops_at_the_termination(monkeypatch, tmp_path):
    serialfile = tmp_path / "serial0"
    stdout = io.BytesIO(b"booting the kernel\nsecond line\n")
    console = IpmiSol("sol", {"serialfile": str(serialfile)})
    console.serial_pipe = 5
    fake_console = FakeConsole(stdout)
    selector = FakeSelector([[stdout], [stdout], [5]])
    monkeypatch.setattr(console, "spawn_console", lambda: fake_console)
    monkeypatch.setattr(ipmi_sol.selectors, "DefaultSelector", lambda: selector)

    console.serial_grab()
    assert serialfile.read_bytes() == b"booting the kernel\nsecond line\n"
    assert fake_console.terminated is True
    assert fake_console.waited is True
    assert selector.registered == [stdout, 5]


def test_serial_grab_reconnects_after_the_console_died(monkeypatch, tmp_path, sol_diags, sol_sleeps):
    serialfile = tmp_path / "serial0"
    dead, replacement = FakeConsole(io.BytesIO(b"")), FakeConsole(io.BytesIO(b"later\n"), pid=4712)
    consoles = iter([dead, replacement])
    selector = FakeSelector([[dead.stdout], [replacement.stdout, 5]])
    console = IpmiSol("sol", {"serialfile": str(serialfile)})
    console.serial_pipe = 5
    monkeypatch.setattr(console, "spawn_console", lambda: next(consoles))
    monkeypatch.setattr(ipmi_sol.selectors, "DefaultSelector", lambda: selector)

    console.serial_grab()
    assert serialfile.read_bytes() == b"later\n"
    assert sol_diags == ["SOL failed, reconnecting [4711]"]
    assert sol_sleeps == [1]
    assert dead.waited is True
    assert dead.terminated is False
    assert replacement.terminated is True


def test_spawn_console_uses_the_sol_cmdline(monkeypatch):
    console = IpmiSol("sol", {}, variables=make_vars())
    calls = []
    monkeypatch.setattr(ipmi_sol.subprocess, "Popen", lambda argv, stdout: calls.append((argv, stdout)) or "process")

    assert console.spawn_console() == "process"
    assert calls == [(console.sol_cmdline(), ipmi_sol.subprocess.PIPE)]


def test_disable_without_a_running_grabber_is_a_noop():
    console = IpmiSol("sol", {})
    assert console.disable() is None


def test_disable_terminates_and_reaps_the_grabber(monkeypatch, sol_diags):
    console = IpmiSol("sol", {})
    console.serial_pipe = 7
    console.serial_pid = 4242
    written, closed, waited = [], [], []
    monkeypatch.setattr(ipmi_sol.os, "write", lambda fd, data: written.append((fd, data)))
    monkeypatch.setattr(ipmi_sol.os, "close", closed.append)
    monkeypatch.setattr(ipmi_sol.os, "waitpid", lambda pid, options: waited.append((pid, options)) or (pid, 0))

    assert console.disable() == 4242
    assert written == [(7, b"GO!\n")]
    assert closed == [7]
    assert waited == [(4242, 0)]
    assert console.serial_pid is None
    assert sol_diags == ["waiting for termination of ipmiconsole 4242"]


def test_screen_returns_nothing():
    assert IpmiSol("sol", {}).screen() is None


def test_ipmi_sol_console_is_selected_for_the_ipmi_backend():
    registry = make_registry(
        {"sol": {"class": "consoles::ipmiSol", "args": {}}}, env={"OS_AUTOINST_IMPL_BACKEND": "python"}
    )

    assert registry.implementation("sol") == "python"
    assert isinstance(registry.console("sol"), DummyConsole)


def test_ipmi_xterm_uses_the_ssh_family_implementation():
    registry = make_registry({"sol": {"class": SOL_CLASS, "args": {}}}, env={"OS_AUTOINST_IMPL_BACKEND": "python"})

    assert registry.implementation("sol") == "python"


def test_per_console_legacy_override_runs_the_current_implementation(monkeypatch):
    messages = []
    monkeypatch.setattr(impl_switch.log, "fctwarn", messages.append)
    impl_switch.reset_legacy_warnings()
    consoles = {"sol": {"class": "consoles::ipmiSol", "args": {}}}
    legacy = make_registry(
        consoles, env={"OS_AUTOINST_IMPL_BACKEND": "python", "OS_AUTOINST_IMPL_CONSOLE_SOL": "legacy"}
    )
    python = make_registry(consoles, env={"OS_AUTOINST_IMPL_CONSOLE_SOL": "python"})

    assert legacy.implementation("sol") == "python"
    assert python.implementation("sol") == "python"
    assert messages == [impl_switch.warning_text("OS_AUTOINST_IMPL_CONSOLE_SOL")]
