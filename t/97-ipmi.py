# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, unused-function-argument, unused-lambda-argument, too-many-arguments, magic-value-comparison, hardcoded-password-string, hardcoded-password-func-arg, boolean-positional-value-in-call]

import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]

import pytest
from ipmi_helpers import Runner, completed, make_backend, make_registry, make_vars, record_ipmitool

from os_autoinst.backend import ipmi as ipmi_module
from os_autoinst.backend.base import Backend
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.ipmi import IpmiBackend


@pytest.fixture
def diags(monkeypatch):
    collected = []
    monkeypatch.setattr(ipmi_module.log, "diag", collected.append)
    return collected


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []

    def record(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(ipmi_module, "_sleep", record)
    return recorded


def test_backend_requires_worker_hostname():
    with pytest.raises(BackendError, match="Need variable WORKER_HOSTNAME"):
        IpmiBackend({})


def test_backend_selection_returns_the_ipmi_backend():
    assert isinstance(Backend(make_vars(BACKEND="ipmi")), IpmiBackend)


def test_ipmi_cmdline_uses_the_default_options():
    backend = make_backend()
    assert backend.ipmi_cmdline() == [
        "ipmitool",
        "-I",
        "lanplus",
        "-H",
        "fake_HOSTNAME",
        "-U",
        "fake_USER",
        "-P",
        "fake_PASSWORD",
    ]


@pytest.mark.parametrize(
    ("options", "expected_tokens"),
    [("-I lan -C 3", ["-I", "lan", "-C", "3"]), ("", []), ("-I lanplus ", ["-I", "lanplus"]), (" -I", ["", "-I"])],
)
def test_ipmi_cmdline_splits_the_options_like_perl(options, expected_tokens):
    backend = make_backend(IPMI_OPTIONS=options)
    cmdline = backend.ipmi_cmdline()
    assert cmdline[1:-6] == expected_tokens


@pytest.mark.parametrize("missing", ["HOSTNAME", "USER", "PASSWORD"])
def test_ipmi_cmdline_requires_each_credential(missing):
    variables = make_vars()
    del variables[f"IPMI_{missing}"]
    with pytest.raises(BackendError, match=f"Need variable IPMI_{missing}"):
        IpmiBackend(variables).ipmi_cmdline()


def test_ipmitool_returns_the_output_and_logs_it(monkeypatch, diags):
    runner = Runner(completed("locating the BMC\n"))
    monkeypatch.setattr(ipmi_module.subprocess, "run", runner)
    backend = make_backend()

    assert backend.ipmitool("mc guid") == "locating the BMC"
    assert diags == ["IPMI: locating the BMC"]
    assert runner.calls == [
        ["ipmitool", "-I", "lanplus", "-H", "fake_HOSTNAME", "-U", "fake_USER", "-P", "fake_PASSWORD", "mc", "guid"]
    ]


def test_ipmitool_masks_the_password_in_its_error(monkeypatch, sleeps):
    monkeypatch.setattr(ipmi_module.subprocess, "run", Runner(completed(stderr="Invalid user name\n", code=1)))
    backend = make_backend()

    with pytest.raises(BackendError) as error:
        backend.ipmitool("chassis power status")

    message = str(error.value)
    assert message == (
        "ipmitool -I lanplus -H fake_HOSTNAME -U fake_USER -P [masked] chassis power status: Invalid user name"
    )
    assert "fake_PASSWORD" not in message


def test_ipmitool_retries_until_a_call_succeeds(monkeypatch, sleeps, diags):
    runner = Runner(completed(code=1), completed(code=1), completed("is on\n"))
    monkeypatch.setattr(ipmi_module.subprocess, "run", runner)
    backend = make_backend()

    assert backend.ipmitool("chassis power status", tries=3) == "is on"
    assert len(runner.calls) == 3
    assert sleeps == [4, 4]
    assert diags == ["IPMI: is on"]


def test_ipmitool_sleeps_after_every_failed_try_before_giving_up(monkeypatch, sleeps):
    runner = Runner(completed(code=1), completed(code=1))
    monkeypatch.setattr(ipmi_module.subprocess, "run", runner)
    backend = make_backend()

    with pytest.raises(BackendError, match=": "):
        backend.ipmitool("mc info", tries=2)
    assert sleeps == [4, 4]


def test_dell_sleep_is_a_noop_without_dell_hardware(monkeypatch, sleeps):
    backend = make_backend(IPMI_HW="supermicro")
    backend.dell_sleep()
    assert sleeps == []


def test_dell_sleep_waits_on_dell_hardware(monkeypatch, sleeps):
    backend = make_backend(IPMI_HW="dell")
    backend.dell_sleep()
    assert sleeps == [4]


def test_dell_hardware_sleeps_after_a_successful_command(monkeypatch, sleeps):
    monkeypatch.setattr(ipmi_module.subprocess, "run", Runner(completed("is on\n")))
    backend = make_backend(IPMI_HW="dell")

    assert backend.ipmitool("chassis power status") == "is on"
    assert sleeps == [4]


def test_restart_host_cycles_power_off_and_on(monkeypatch, sleeps):
    backend = make_backend()
    calls = record_ipmitool(
        backend,
        monkeypatch,
        ["is on", "", "foo", "", "is on", "", "is off", "", "foo", "", "is off", "", "is on"],
    )

    assert backend.restart_host() is True
    assert calls == [
        ("chassis power status", 3),
        ("chassis power off", 1),
        ("chassis power status", 3),
        ("chassis power off", 1),
        ("chassis power status", 3),
        ("chassis power off", 1),
        ("chassis power status", 3),
        ("chassis power on", 1),
        ("chassis power status", 3),
        ("chassis power on", 1),
        ("chassis power status", 3),
        ("chassis power on", 1),
        ("chassis power status", 3),
    ]
    assert sleeps == [3, 3, 3, 3, 3, 3]


def test_restart_host_skips_power_off_when_the_host_already_is_off(monkeypatch, sleeps):
    backend = make_backend()
    calls = record_ipmitool(backend, monkeypatch, ["is off", "", "is on"])

    assert backend.restart_host() is True
    assert calls == [("chassis power status", 3), ("chassis power on", 1), ("chassis power status", 3)]
    assert sleeps == [3]


def test_restart_host_gives_up_polling_after_the_last_try(monkeypatch, sleeps):
    backend = make_backend()
    calls = record_ipmitool(backend, monkeypatch, ["foo"] * 19)

    assert backend.restart_host() is True
    assert sleeps == [3] * 8
    assert [cmd for cmd, _tries in calls] == [
        "chassis power status",
        "chassis power off",
        *["chassis power status", "chassis power off"] * 4,
        "chassis power on",
        *["chassis power status", "chassis power on"] * 4,
    ]


def test_get_mc_status_queries_guid_info_and_selftest(monkeypatch):
    backend = make_backend()
    calls = record_ipmitool(backend, monkeypatch, ["", "", ""])

    backend.get_mc_status()
    assert calls == [("mc guid", 1), ("mc info", 1), ("mc selftest", 1)]


def test_get_mc_status_skips_the_selftest_when_asked(monkeypatch):
    backend = make_backend(IPMI_SKIP_SELFTEST="1")
    calls = record_ipmitool(backend, monkeypatch, ["", ""])

    backend.get_mc_status()
    assert calls == [("mc guid", 1), ("mc info", 1)]


@pytest.mark.parametrize(("status", "expected"), [("Chassis Power is off", True), ("Chassis Power is on", False)])
def test_is_shutdown_reads_the_power_status(monkeypatch, status, expected):
    backend = make_backend()
    calls = record_ipmitool(backend, monkeypatch, [status])

    assert backend.is_shutdown() is expected
    assert calls == [("chassis power status", 3)]


def test_check_socket_only_handles_the_command_pipe():
    backend = make_backend()
    read_fd, write_fd = os.pipe()
    other_fd = os.open(os.devnull, os.O_RDONLY)
    try:
        backend.cmdpipe = read_fd
        assert backend.check_socket(read_fd, write=True) is True
        assert backend.check_socket(other_fd) is False
    finally:
        backend.cmdpipe = None
        os.close(read_fd)
        os.close(write_fd)
        os.close(other_fd)


def test_do_start_vm_checks_the_mc_restarts_and_registers_the_sol_console(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    registry = make_registry(env={"OS_AUTOINST_IMPL_CONSOLE_SOL": "python"})
    backend = make_backend(registry=registry)
    calls = record_ipmitool(backend, monkeypatch, ["", "", "", "is off", "", "is on"])

    assert backend.do_start_vm() == {}
    assert calls == [
        ("mc guid", 1),
        ("mc info", 1),
        ("mc selftest", 1),
        ("chassis power status", 3),
        ("chassis power on", 1),
        ("chassis power status", 3),
    ]
    assert (tmp_path / "serial0").read_bytes() == b""
    assert registry.names() == ["sol"]
    assert registry.persistent("sol") is True
    console = registry.console("sol")
    assert console.args == {"persistent": True, "log": 0}


def test_do_start_vm_honours_the_disable_switches(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    registry = make_registry(env={"OS_AUTOINST_IMPL_CONSOLE_SOL": "python"})
    variables = make_vars(
        IPMI_DO_NOT_RESTART_HOST="1",
        IPMI_SKIP_SELFTEST="1",
        IPMI_SOL_PERSISTENT_CONSOLE="0",
        HARDWARE_CONSOLE_LOG="1",
    )
    backend = IpmiBackend(variables, registry=registry)
    calls = record_ipmitool(backend, monkeypatch, ["", ""])

    backend.do_start_vm()
    assert calls == [("mc guid", 1), ("mc info", 1)]
    assert registry.persistent("sol") is False
    assert registry.console("sol").args == {"persistent": False, "log": "1"}


def test_do_start_vm_resets_the_mc_when_requested(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = make_backend(registry=make_registry(), IPMI_BACKEND_MC_RESET="1")
    resets = []
    monkeypatch.setattr(backend, "do_mc_reset", lambda: resets.append(1))
    record_ipmitool(backend, monkeypatch, ["", "", "", "is off", "", "is on"])

    backend.do_start_vm()
    assert resets == [1]


def test_do_stop_vm_powers_off_and_deactivates_the_sol_console(monkeypatch):
    registry = make_registry({"sol": {"class": "consoles::ipmiSol", "args": {}}})
    backend = make_backend(registry=registry)
    calls = record_ipmitool(backend, monkeypatch, [""])
    console = registry.console("sol")

    assert backend.do_stop_vm() == {}
    assert calls == [("chassis power off", 1)]
    assert console.disabled == 1


def test_do_stop_vm_leaves_the_power_alone_when_asked(monkeypatch):
    backend = make_backend(registry=make_registry(), IPMI_DO_NOT_POWER_OFF="1")
    calls = record_ipmitool(backend, monkeypatch, [])

    assert backend.do_stop_vm() == {}
    assert calls == []


def test_do_mc_reset_cleans_up_the_sol_console_first(monkeypatch, sleeps, diags):
    registry = make_registry({"sol": {"class": "consoles::ipmiSol", "args": {}}})
    backend = make_backend(registry=registry)
    console = registry.console("sol")
    record_ipmitool(backend, monkeypatch, ["", "is on"])
    monkeypatch.setattr(ipmi_module.subprocess, "run", Runner(completed()))

    backend.do_mc_reset()
    assert console.resets == 1
    assert console.disabled == 1
    assert diags == [
        "Before doing mc reset, sol console exists, so cleanup it",
        "sol console reset done",
        "deactivate console sol done",
        "IPMI mc reset success, waiting some seconds before trying to connect again",
        "sleep period ends, probing connection with ping",
        "IPMI: ipmitool is recovered after mc reset",
    ]
    assert sleeps == [10]


def test_do_mc_reset_retries_when_the_command_fails(monkeypatch, sleeps, diags):
    backend = make_backend(registry=make_registry(), IPMI_MC_RESET_MAX_TRIES="3")
    record_ipmitool(backend, monkeypatch, [BackendError("fake error"), BackendError("fake error"), "", "is on"])
    monkeypatch.setattr(ipmi_module.subprocess, "run", Runner(completed(), completed()))

    backend.do_mc_reset()
    assert sleeps == [3, 3, 10]
    assert diags[0] == "IPMI mc reset failure: fake error"
    assert diags[-1] == "IPMI: ipmitool is recovered after mc reset"


def test_do_mc_reset_gives_up_after_the_configured_tries(monkeypatch, sleeps):
    backend = make_backend(registry=make_registry(), IPMI_MC_RESET_MAX_TRIES="2")
    record_ipmitool(backend, monkeypatch, [BackendError("fake error"), BackendError("fake error")])

    with pytest.raises(BackendError, match=r"IPMI mc reset failure after 2 tries! Exit\.\.\."):
        backend.do_mc_reset()
    assert sleeps == [3, 3]


def test_do_mc_reset_probes_ping_and_ipmitool_until_both_answer(monkeypatch, sleeps, diags):
    backend = make_backend(registry=make_registry(), IPMI_MC_RESET_TIMEOUT="1")
    record_ipmitool(backend, monkeypatch, ["", "", BackendError("ipmi still down"), "", "is on"])
    pings = Runner(
        subprocess.CalledProcessError(1, "ping"),
        completed(),
        completed(),
    )
    monkeypatch.setattr(ipmi_module.subprocess, "run", pings)

    backend.do_mc_reset()
    assert sleeps == [10, 3, 10, 10]
    assert diags[-1] == "IPMI: ipmitool is recovered after mc reset"
    assert pings.calls[0] == ["/bin/sh", "-c", "ping -c1 'fake_HOSTNAME'"]


def test_do_mc_reset_gives_up_when_the_ping_never_passes(monkeypatch, sleeps):
    backend = make_backend(registry=make_registry(), IPMI_MC_RESET_TIMEOUT="1", IPMI_MC_RESET_MAX_TRIES="1")
    record_ipmitool(backend, monkeypatch, [""])
    monkeypatch.setattr(ipmi_module.subprocess, "run", Runner(subprocess.CalledProcessError(1, "ping")))

    with pytest.raises(BackendError, match=r"IPMI mc reset failure after 1 tries! Exit\.\.\."):
        backend.do_mc_reset()
    assert sleeps == [10, 3]


def test_do_mc_reset_uses_the_configured_waits(monkeypatch, sleeps):
    variables = make_vars(
        IPMI_MC_RESET_MAX_TRIES="1",
        IPMI_MC_RESET_SLEEP_TIME_S="7",
        IPMI_MC_RESET_TIMEOUT="3",
        IPMI_MC_RESET_PING_COUNT="2",
        IPMI_MC_RESET_IPMI_TRIES="4",
    )
    backend = IpmiBackend(variables, registry=make_registry())
    calls = record_ipmitool(backend, monkeypatch, ["", "is on"])
    pings = Runner(completed())
    monkeypatch.setattr(ipmi_module.subprocess, "run", pings)

    backend.do_mc_reset()
    assert sleeps == [7]
    assert pings.calls == [["/bin/sh", "-c", "ping -c2 'fake_HOSTNAME'"]]
    assert calls == [("mc reset cold", 1), ("chassis power status", 4)]
