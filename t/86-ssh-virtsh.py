# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest
from svirt_virtsh_fakes import FakeBackend

from os_autoinst import vars as runtime_vars
from os_autoinst.backend.consoles import ConsoleBackend
from os_autoinst.backend.errors import BackendError
from os_autoinst.console import ssh_xterm_vt
from os_autoinst.console.local_xvnc import LocalXvnc
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.console.ssh_virtsh import (
    DEFAULT_HYPERVISOR_SSH_TIMEOUT,
    DEFAULT_SERIAL_DEVICE,
    DEFAULT_SERIAL_PORT,
    DEFAULT_SSH_PORT,
    SshVirtsh,
    SshVirtshError,
)
from os_autoinst.console.ssh_xterm_vt import SshXtermVt


def test_ssh_virtsh_init_and_credentials():
    assert issubclass(SshVirtshError, BackendError)
    assert DEFAULT_SSH_PORT == 22
    assert DEFAULT_SERIAL_PORT == 1
    assert DEFAULT_SERIAL_DEVICE == "console"
    assert DEFAULT_HYPERVISOR_SSH_TIMEOUT == 1800

    # Missing hostname
    with pytest.raises(SshVirtshError, match="we need a hostname to ssh to"):
        SshVirtsh("svirt", {})

    # Default init
    virtsh = SshVirtsh("svirt", {"hostname": "vm-host", "password": "pass"})
    assert virtsh.instance == 1
    assert virtsh.name == "openQA-SUT-1"
    assert virtsh.vmm_family == "kvm"
    assert virtsh.vmm_type == "hvm"
    assert virtsh.ssh_port({}) == 22
    assert virtsh.ssh_port({"port": 2222}) == 2222
    assert virtsh.get_ssh_credentials() == {"hostname": "vm-host", "username": "root", "password": "pass"}

    with pytest.raises(SshVirtshError, match="Unknown ssh credentials domain invalid"):
        virtsh.get_ssh_credentials("invalid")

    # VMware credentials
    with pytest.raises(SshVirtshError, match="Need variable VMWARE_HOST"):
        SshVirtsh(
            "svirt",
            {"hostname": "vm-host"},
            variables={"VIRSH_VMM_FAMILY": "vmware"},
        )

    with pytest.raises(SshVirtshError, match="Need variable VMWARE_PASSWORD"):
        SshVirtsh(
            "svirt",
            {"hostname": "vm-host"},
            variables={"VIRSH_VMM_FAMILY": "vmware", "VMWARE_HOST": "esx-host"},
        )

    vmware_virtsh = SshVirtsh(
        "svirt",
        {"hostname": "vm-host"},
        variables={"VIRSH_VMM_FAMILY": "vmware", "VMWARE_HOST": "esx-host", "VMWARE_PASSWORD": "pw"},
    )
    assert vmware_virtsh.get_ssh_credentials("sshVMwareServer") == {
        "hostname": "esx-host",
        "username": "root",
        "password": "pw",
    }


def test_ssh_virtsh_run_cmd_and_get_cmd_output():
    backend = FakeBackend()
    virtsh = SshVirtsh("svirt", {"hostname": "vm-host"}, backend=backend, variables={"QEMURAM": 1024, "QEMUCPUS": 1})
    credentials = {"hostname": "vm-host", "username": "root", "password": ""}

    assert virtsh.run_cmd('echo "BLAFAFU"') == (0, "output_stdout", "output_stderr")
    assert backend.ssh_cmds[-1] == ('echo "BLAFAFU"', credentials)

    backend.run_ssh_cmd_result = (0, "BLAFAFU", "")
    assert virtsh.run_cmd('echo -n "BLAFAFU"', wantarray=True) == (0, "BLAFAFU", "")
    assert backend.ssh_cmds[-1][1] == {**credentials, "wantarray": True}

    backend.run_ssh_cmd_result = 0
    assert virtsh.run_cmd('echo "BLAFAFU"', keep_open=False) == 0
    assert backend.ssh_cmds[-1][1] == {**credentials, "keep_open": False}

    backend.run_ssh_cmd_result = (None, "BLAFAFU", None)
    assert virtsh.get_cmd_output('echo -n "BLAFAFU"') == "BLAFAFU"
    assert backend.ssh_cmds[-1][1] == {**credentials, "timeout": None, "wantarray": True}

    backend.run_ssh_cmd_result = (None, "STDOUT", "STDERR")
    assert virtsh.get_cmd_output("cmd", {"wantarray": True}) == ["STDOUT", "STDERR"]
    assert virtsh.get_cmd_output("cmd", {"timeout": 5}) == "STDOUT"
    assert backend.ssh_cmds[-1][1] == {**credentials, "timeout": 5, "wantarray": True}

    vmware = SshVirtsh(
        "svirt",
        {"hostname": "vm-host"},
        backend=backend,
        variables={
            "QEMURAM": 1024,
            "QEMUCPUS": 1,
            "VIRSH_VMM_FAMILY": "vmware",
            "VMWARE_HOST": "esx-host",
            "VMWARE_PASSWORD": "vmware-password",
        },
    )
    assert vmware.get_cmd_output("cmd", {"domain": "sshVMwareServer"}) == "STDOUT"
    assert backend.ssh_cmds[-1][1]["hostname"] == "esx-host"
    assert backend.ssh_cmds[-1][1]["password"] == "vmware-password"

    backend.run_ssh_cmd_result = "malformed"
    with pytest.raises(SshVirtshError, match="Unexpected run_ssh_cmd result for 'cmd': 'malformed'"):
        virtsh.get_cmd_output("cmd")


def test_ssh_virtsh_operations_require_a_backend():
    xml_vars = {"QEMURAM": 1024, "QEMUCPUS": 1}
    virtsh = SshVirtsh("svirt", {"hostname": "vm-host"}, variables=dict(xml_vars))
    dummy = SshVirtsh("svirt", {"hostname": "vm-host"}, backend=object(), variables=dict(xml_vars))

    for operation in (
        lambda: virtsh.run_cmd("test"),
        lambda: virtsh.get_cmd_output("test"),
        virtsh.stop_vm,
        virtsh.start_serial_grab,
        virtsh.stop_serial_grab,
        lambda: virtsh.attach_to_running("guest"),
        virtsh.define_and_start,
    ):
        with pytest.raises(SshVirtshError, match="No backend available to run svirt console operations"):
            operation()

    with pytest.raises(SshVirtshError, match="Backend does not support run_ssh_cmd"):
        dummy.run_cmd("test")
    with pytest.raises(SshVirtshError, match="Backend does not support run_ssh_cmd"):
        dummy.get_cmd_output("test")
    with pytest.raises(SshVirtshError, match="Backend does not support do_stop_vm_svirt"):
        dummy.stop_vm()
    with pytest.raises(SshVirtshError, match="Backend does not support start_serial_grab"):
        dummy.start_serial_grab()
    with pytest.raises(SshVirtshError, match="Backend does not support stop_serial_grab"):
        dummy.stop_serial_grab()


def test_ssh_virtsh_attach_to_running():
    backend = FakeBackend()
    virtsh = SshVirtsh("svirt", {"hostname": "vm-host"}, backend=backend, variables={"QEMURAM": 1024, "QEMUCPUS": 1})

    virtsh.attach_to_running("")
    virtsh.attach_to_running("guest-vm")
    assert virtsh.name == "guest-vm"
    assert backend.serial_grab_started[-1] == "guest-vm"
    assert virtsh.variables["SVIRT_KEEP_VM_RUNNING"] == 1

    virtsh.variables["SVIRT_KEEP_VM_RUNNING"] = 0
    virtsh.attach_to_running({"name": "guest-vm2", "stop_vm": True})
    assert virtsh.name == "guest-vm2"
    assert virtsh.variables["SVIRT_KEEP_VM_RUNNING"] == 0

    virtsh.stop_vm()
    assert backend.stopped_svirt == 1
    virtsh.start_serial_grab()
    virtsh.stop_serial_grab()
    assert backend.serial_grab_started[-1] == "guest-vm2"
    assert backend.serial_grab_stopped[-1] == "guest-vm2"


def test_ssh_virtsh_retrying_timeouts():
    backend = FakeBackend()
    virtsh = SshVirtsh(
        "svirt",
        {"hostname": "vm-host"},
        backend=backend,
        variables={"SVIRT_ASSET_DOWNLOAD_ATTEMPTS": 3},
    )

    # Immediate success
    assert virtsh.run_cmd_retrying_on_timeouts("cmd1") == (0, "output_stdout", "output_stderr")

    # Retry on LIBSSH2_ERROR_TIMEOUT and succeed
    attempts = [0]

    def flake_cmd(cmd, **kwargs):
        attempts[0] += 1
        if attempts[0] == 1:
            raise RuntimeError("LIBSSH2_ERROR_TIMEOUT occurred")
        return (0, "success", "")

    backend.run_ssh_cmd = flake_cmd
    res = virtsh.run_cmd_retrying_on_timeouts("flaky")
    assert res == (0, "success", "")
    assert attempts[0] == 2
    assert backend.ssh_closed == 1

    # Exhaust retries on timeout
    def always_timeout(cmd, **kwargs):
        raise RuntimeError("LIBSSH2_ERROR_TIMEOUT")

    backend.run_ssh_cmd = always_timeout
    with pytest.raises(RuntimeError, match="LIBSSH2_ERROR_TIMEOUT"):
        virtsh.run_cmd_retrying_on_timeouts("timeout_fail")
    assert backend.ssh_closed == 3

    # Other error does not retry
    attempts_other = [0]

    def fatal_error(cmd, **kwargs):
        attempts_other[0] += 1
        raise ValueError("Non-timeout failure")

    backend.run_ssh_cmd = fatal_error
    with pytest.raises(ValueError, match="Non-timeout failure"):
        virtsh.run_cmd_retrying_on_timeouts("fail_fast")
    assert attempts_other[0] == 1
    assert backend.ssh_closed == 3


def test_ssh_virtsh_activation_inherits_vnc_screen_and_rebuilds_domain_xml(monkeypatch, capsys):
    backend = FakeBackend()
    monkeypatch.setattr(LocalXvnc, "activate", lambda self: None)
    ssh_ports = []
    monkeypatch.setattr(
        ssh_xterm_vt,
        "_ssh_port_open",
        lambda hostname, port: ssh_ports.append((hostname, port)) or True,
    )
    windows = []
    monkeypatch.setattr(SshXtermVt, "callxterm", lambda self, command, name: windows.append((command, name)) or 7)
    monkeypatch.setitem(runtime_vars._VARS, "SVIRT_HYPERVISOR_SSH_TIMEOUT", 7)
    virtsh = SshVirtsh(
        "svirt",
        {"hostname": "vm-host", "password": "secret"},
        backend=backend,
        variables={"QEMURAM": 1024, "QEMUCPUS": 1},
    )
    virtsh.add_disk({"file": "/var/lib/libvirt/images/stale.qcow2"})

    assert isinstance(virtsh, SshXtermVt)
    assert virtsh.screen() is virtsh

    virtsh.activate()

    assert ssh_ports == [("vm-host", 22), ("vm-host", 22)]
    assert "Wait for SSH on host vm-host (timeout: 7.0)" in capsys.readouterr().err
    assert "/var/lib/libvirt/images/stale.qcow2" not in virtsh.domain_xml_string()
    command, name = windows[0]
    assert "root@vm-host" in command
    assert name == "ssh:svirt"


def test_console_proxy_returns_plain_virtsh_name_attribute():
    backend = ConsoleBackend()
    backend.console_registry = ConsoleRegistry(
        {"svirt": {"class": "SshVirtsh", "args": {"hostname": "vm-host", "name": "openQA-SUT-7"}}},
        classes={"SshVirtsh": SshVirtsh},
        env={"OS_AUTOINST_IMPL_CONSOLE_SVIRT": "python"},
    )

    assert backend.proxy_console_call({"console": "svirt", "function": "name", "args": []}) == {
        "result": "openQA-SUT-7"
    }


def test_ssh_virtsh_activation_fails_when_hypervisor_ssh_is_unreachable(monkeypatch):
    backend = FakeBackend()
    monkeypatch.setattr(ssh_xterm_vt, "_ssh_port_open", lambda hostname, port: False)
    monkeypatch.setattr(ssh_xterm_vt, "_sleep", lambda _seconds: None)
    clock = iter([0.0, 0.0, 1801.0])
    monkeypatch.setattr(ssh_xterm_vt, "_now", lambda: next(clock))
    virtsh = SshVirtsh(
        "svirt",
        {"hostname": "vm-host"},
        backend=backend,
        variables={"QEMURAM": 1024, "QEMUCPUS": 1},
    )

    with pytest.raises(SshVirtshError, match="hypervisor host vm-host is not reachable after 1800 seconds"):
        virtsh.activate()

    assert virtsh.domainxml is None
