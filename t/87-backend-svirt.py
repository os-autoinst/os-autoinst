# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest
import svirt_ssh_fakes
from svirt_ssh_fakes import make_vars

from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.svirt import (
    SERIAL_CONSOLE_DEFAULT_DEVICE,
    SERIAL_CONSOLE_DEFAULT_PORT,
    SERIAL_TERMINAL_DEFAULT_DEVICE,
    SERIAL_TERMINAL_DEFAULT_PORT,
    SERIAL_USER_TERMINAL_DEFAULT_DEVICE,
    SERIAL_USER_TERMINAL_DEFAULT_PORT,
    SvirtBackend,
)
from os_autoinst.backend.virt import DEFAULT_QEMUCPUS, DEFAULT_QEMURAM
from os_autoinst.console.registry import ConsoleRegistry


@pytest.fixture(autouse=True)
def fake_paramiko(monkeypatch):
    svirt_ssh_fakes.install(monkeypatch)


def test_svirt_backend_constants_and_init():
    assert SERIAL_CONSOLE_DEFAULT_PORT == 0
    assert SERIAL_CONSOLE_DEFAULT_DEVICE == "console"
    assert SERIAL_TERMINAL_DEFAULT_PORT == 1
    assert SERIAL_TERMINAL_DEFAULT_DEVICE == "console"
    assert SERIAL_USER_TERMINAL_DEFAULT_PORT == 2
    assert SERIAL_USER_TERMINAL_DEFAULT_DEVICE == "console"

    with pytest.raises(BackendError, match="Need variable WORKER_HOSTNAME"):
        SvirtBackend({})

    backend = SvirtBackend(make_vars())
    assert backend.variables["QEMURAM"] == DEFAULT_QEMURAM
    assert backend.variables["QEMUCPUS"] == DEFAULT_QEMUCPUS
    assert backend.vmm_family == "kvm"
    assert not backend.is_hyperv
    assert not backend.is_vmware
    assert backend.vmname == "openQA-SUT-1"
    assert backend.virsh() == "virsh"
    assert backend.get_cmdline() == "virsh dominfo openQA-SUT-1"

    backend_vmware = SvirtBackend(make_vars(VMWARE_REMOTE_VMM="-c esx://host", VIRSH_VMM_FAMILY="vmware"))
    assert backend_vmware.virsh() == "virsh -c esx://host"
    assert backend_vmware.is_vmware


def test_svirt_backend_credentials():
    backend = SvirtBackend(make_vars())
    creds = backend.get_ssh_credentials()
    assert creds == {"hostname": "test-host", "username": "root", "password": "secret-password"}

    with pytest.raises(BackendError, match="Missing ssh credentials domain 'unknown'"):
        backend.get_ssh_credentials("unknown")

    b_no_host = SvirtBackend({"WORKER_HOSTNAME": "localhost"})
    with pytest.raises(BackendError, match="Need variable VIRSH_HOSTNAME"):
        b_no_host.get_ssh_credentials()

    b_no_pass = SvirtBackend({"WORKER_HOSTNAME": "localhost", "VIRSH_HOSTNAME": "h"})
    with pytest.raises(BackendError, match="Need variable VIRSH_PASSWORD"):
        b_no_pass.get_ssh_credentials()

    b_hyp_no_guest = SvirtBackend(make_vars(VIRSH_VMM_FAMILY="hyperv"))
    with pytest.raises(BackendError, match="Need variable VIRSH_GUEST"):
        b_hyp_no_guest.get_ssh_credentials()

    b_hyp_no_gpass = SvirtBackend(make_vars(VIRSH_VMM_FAMILY="hyperv", VIRSH_GUEST="guest-host"))
    with pytest.raises(BackendError, match="Need variable VIRSH_GUEST_PASSWORD"):
        b_hyp_no_gpass.get_ssh_credentials()

    b_hyp = SvirtBackend(make_vars(VIRSH_VMM_FAMILY="hyperv", VIRSH_GUEST="guest-host", VIRSH_GUEST_PASSWORD="gpass"))
    assert b_hyp.get_ssh_credentials("hyperv") == {
        "hostname": "guest-host",
        "username": "root",
        "password": "gpass",
    }


def test_hide_password_keeps_connection_arguments_readable():
    hidden = SvirtBackend.hide_password({"hostname": "h", "password": "secret-password"})
    assert hidden == {"hostname": "h", "password": "SECRET"}
    assert SvirtBackend.hide_password({"hostname": "h"}) == {"hostname": "h"}


def test_svirt_backend_start_vm(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = SvirtBackend(make_vars(RAIDLEVEL=1))
    reg = ConsoleRegistry({})
    backend.console_registry = reg
    assert backend.do_start_vm() == {}
    assert backend.variables["NUMDISKS"] == 4
    assert "svirt" in reg.names()

    backend2 = SvirtBackend(make_vars(NUMDISKS=2))
    backend2.console_registry = ConsoleRegistry({})
    backend2.do_start_vm()
    assert backend2.variables["NUMDISKS"] == 2

    b_err = SvirtBackend({"WORKER_HOSTNAME": "localhost"})
    b_err.console_registry = ConsoleRegistry({})
    with pytest.raises(BackendError, match="Need variables VIRSH_HOSTNAME"):
        b_err.do_start_vm()


def test_svirt_backend_stop_vm(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = SvirtBackend(make_vars())
    cmds = []

    dominfo_calls = [0]

    def mock_clean_stop(cmd, **_kwargs):
        cmds.append(cmd)
        if "dominfo" in cmd:
            dominfo_calls[0] += 1
            return 0 if dominfo_calls[0] == 1 else 1
        return 0

    backend.run_ssh_cmd = mock_clean_stop
    backend.do_stop_vm_svirt()
    assert any("destroy openQA-SUT-1" in cmd for cmd in cmds)

    cmds.clear()
    backend.run_ssh_cmd = lambda _cmd, **_kwargs: 0
    backend.do_stop_vm_svirt()

    cmds.clear()
    backend.run_ssh_cmd = lambda cmd, **_kwargs: cmds.append(cmd) or 1
    backend.do_stop_vm_svirt()
    assert len(cmds) == 1

    cmds.clear()
    backend.run_ssh_cmd = lambda cmd, **_kwargs: cmds.append(cmd) or 0
    backend.do_stop_vm_hyperv()
    assert any("Stop-VM -Force" in cmd for cmd in cmds)

    cmds.clear()
    assert backend.do_stop_vm() == {}
    assert any("destroy openQA-SUT-1" in cmd for cmd in cmds)

    b_hyp_normal = SvirtBackend(
        make_vars(
            VIRSH_VMM_FAMILY="hyperv",
            VIRSH_GUEST="guest",
            VIRSH_GUEST_PASSWORD="gp",
        )
    )
    cmds.clear()
    b_hyp_normal.run_ssh_cmd = lambda cmd, **_kwargs: cmds.append(cmd) or 0
    assert b_hyp_normal.do_stop_vm() == {}
    assert any("Stop-VM" in cmd for cmd in cmds)

    backend.variables["SVIRT_KEEP_VM_RUNNING"] = 1
    cmds.clear()
    assert backend.do_stop_vm() == {}
    assert not cmds

    b_hyp = SvirtBackend(
        make_vars(
            VIRSH_VMM_FAMILY="hyperv",
            VIRSH_GUEST="guest",
            VIRSH_GUEST_PASSWORD="gp",
            SVIRT_KEEP_VM_RUNNING=1,
        )
    )
    b_hyp.need_delete_log = True
    b_hyp.run_ssh_cmd = lambda cmd, **_kwargs: cmds.append(cmd) or 0
    b_hyp.scp_get = lambda src, dest: cmds.append(f"scp {src} {dest}")
    b_hyp.do_stop_vm()
    assert any(cmd.startswith("scp ") for cmd in cmds)
    assert any("rm -v" in cmd for cmd in cmds)


def test_svirt_backend_ignores_invented_no_destroy_variables(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = SvirtBackend(make_vars(VIRSH_NO_DESTROY=1, VIRSH_VM_NO_DESTROY=1))
    commands = []
    backend.run_ssh_cmd = lambda cmd, **_kwargs: commands.append(cmd) or 0

    backend.do_stop_vm()

    assert any("destroy openQA-SUT-1" in cmd for cmd in commands)


def test_svirt_backend_is_shutdown_and_can_handle():
    backend = SvirtBackend(make_vars())
    backend.run_ssh_cmd = lambda _cmd, **_kwargs: "shut off"
    assert backend.is_shutdown() == "shut off"

    b_hyp = SvirtBackend(make_vars(VIRSH_VMM_FAMILY="hyperv"))
    b_hyp.run_ssh_cmd = lambda _cmd, **_kwargs: "state Off"
    assert b_hyp.is_shutdown() == "state Off"

    assert backend.can_handle({"function": "snapshots"}) == {"ret": 1}
    assert backend.can_handle({"function": "other"}) is None

    b_xen = SvirtBackend(make_vars(VIRSH_VMM_FAMILY="xen"))
    assert b_xen.can_handle({"function": "snapshots"}) is None


def test_svirt_backend_vmname_from_console():
    class FakeConsole:
        name = "custom-vm-name"

    registry = ConsoleRegistry({"svirt": {"class": "Dummy", "args": {}}})
    backend = SvirtBackend(make_vars(), registry=registry)
    backend.console_registry.console = lambda _name: FakeConsole()
    assert backend.vmname == "custom-vm-name"
