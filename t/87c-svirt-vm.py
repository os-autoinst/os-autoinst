# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import types

import paramiko
import pytest
import svirt_ssh_fakes
from svirt_ssh_fakes import FakeParamikoChannel, FakeSSHClient, make_vars

from os_autoinst.backend import svirt_vm
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.svirt import SshChannel, SshSession, SvirtBackend
from os_autoinst.console.ssh_virtsh import SshVirtsh


@pytest.fixture(autouse=True)
def fake_paramiko(monkeypatch):
    svirt_ssh_fakes.install(monkeypatch)


def test_svirt_backend_snapshots(monkeypatch):
    sleeps = []
    monkeypatch.setattr(svirt_vm, "time", types.SimpleNamespace(sleep=sleeps.append))
    backend = SvirtBackend(make_vars())
    cmds = []
    backend.run_ssh_cmd = lambda cmd, **_kwargs: cmds.append(cmd) or 0

    backend.save_snapshot({"name": "snap1"})
    assert any("snapshot-create-as openQA-SUT-1 snap1" in cmd for cmd in cmds)

    assert not backend.load_snapshot({"name": "snap1"})

    b_vmware = SvirtBackend(make_vars(VIRSH_VMM_FAMILY="vmware"))
    b_vmware.run_ssh_cmd = lambda _cmd, **_kwargs: 0
    assert b_vmware.load_snapshot({"name": "snap1"}) == "vmware_fixup"

    backend.run_ssh_cmd = lambda _cmd, **_kwargs: 1
    with pytest.raises(BackendError, match="svirt: save_snapshot failed"):
        backend.save_snapshot({"name": "snap1"})

    with pytest.raises(BackendError, match="svirt: load_snapshot failed"):
        backend.load_snapshot({"name": "snap1"})

    b_hyp = SvirtBackend(make_vars(VIRSH_VMM_FAMILY="hyperv", VIRSH_GUEST="g", VIRSH_GUEST_PASSWORD="p"))
    cmds.clear()
    pgrep_calls = [0]

    def mock_hyp_load(cmd, **_kwargs):
        cmds.append(cmd)
        if "pgrep" in cmd:
            pgrep_calls[0] += 1
            return 1 if pgrep_calls[0] == 1 else 0
        return 0

    b_hyp.run_ssh_cmd = mock_hyp_load
    b_hyp.save_snapshot({"name": "snapH"})
    assert any("Checkpoint-VM" in cmd for cmd in cmds)

    sleeps.clear()
    assert not b_hyp.load_snapshot({"name": "snapH"})
    assert pgrep_calls[0] == 2
    assert sleeps == [svirt_vm.FREERDP_START_WAIT_S] * 2

    b_hyp.run_ssh_cmd = lambda _cmd, **_kwargs: 1
    sleeps.clear()
    with pytest.raises(BackendError, match="xfreerdp did not start"):
        b_hyp.load_snapshot({"name": "snapH"})
    assert sleeps == [svirt_vm.FREERDP_START_WAIT_S] * svirt_vm.MAX_FREERDP_ATTEMPTS


def test_svirt_backend_serial_console_and_logs(tmp_path):
    backend = SvirtBackend(make_vars())
    log_file = backend.serial_terminal_log_file()
    assert "serial_terminal.txt.Token123" in log_file

    b_no_tok = SvirtBackend({"WORKER_HOSTNAME": "localhost"})
    with pytest.raises(BackendError, match="Need variable JOBTOKEN"):
        b_no_tok.serial_terminal_log_file()

    with pytest.raises(BackendError, match="Need variable JOBTOKEN"):
        b_no_tok.open_serial_console_via_ssh("SUT")

    backend.need_delete_log = True
    with pytest.raises(BackendError, match="Fatal error"):
        backend.die("Fatal error")

    backend.need_delete_log = False
    with pytest.raises(BackendError, match="Plain error"):
        backend.die("Plain error")

    ssh = SshSession("test-host", password="pw")
    channel = FakeParamikoChannel()
    FakeSSHClient.last.transport.channel = channel
    commands = []

    def fake_run_ssh(cmd, **_kwargs):
        commands.append(cmd)
        return ssh, SshChannel(channel)

    backend.run_ssh = fake_run_ssh

    def mock_run_ssh_cmd(cmd, **kwargs):
        if "test -e" in cmd:
            return 0
        if "grep -q" in cmd:
            return 1
        return [0, "stdout", "stderr"] if kwargs.get("wantarray") else 0

    backend.run_ssh_cmd = mock_run_ssh_cmd
    got_ssh, got_chan = backend.open_serial_console_via_ssh("SUT-1", devname="console", port=1)
    assert got_ssh is ssh
    assert got_chan is not None
    assert "virsh console SUT-1 console1" in commands[-1]
    assert "script -f /tmp/serial_terminal.txt.Token123 -c" in commands[-1]

    backend.open_serial_console_via_ssh("NAME")
    assert "virsh console NAME ; echo" in commands[-1]
    backend.open_serial_console_via_ssh("NAME", devname="DEV")
    assert "virsh console NAME DEV; echo" in commands[-1]
    backend.open_serial_console_via_ssh("NAME", devname="DEV", port=666)
    assert "virsh console NAME DEV666; echo" in commands[-1]
    backend.open_serial_console_via_ssh("NAME", port=666)
    assert "virsh console NAME 666; echo" in commands[-1]

    b_hyp = SvirtBackend(make_vars(VIRSH_VMM_FAMILY="hyperv", HYPERV_SERVER="hyp-srv"))
    b_hyp.run_ssh = fake_run_ssh
    b_hyp.run_ssh_cmd = mock_run_ssh_cmd
    b_hyp.open_serial_console_via_ssh("SUT-H", port=222)
    assert "socat - TCP4:hyp-srv:222,crnl;" in commands[-1]

    b_vmw = SvirtBackend(make_vars(VIRSH_VMM_FAMILY="vmware", VMWARE_HOST="vmw-host"))
    b_vmw.run_ssh = fake_run_ssh
    b_vmw.run_ssh_cmd = mock_run_ssh_cmd
    b_vmw.open_serial_console_via_ssh("SUT-V", port=333)
    assert "socat - TCP4:vmw-host:333,crnl;" in commands[-1]


def test_svirt_backend_serial_console_errors():
    backend = SvirtBackend(make_vars())
    ssh = SshSession("test-host", password="pw")
    backend.run_ssh = lambda _cmd, **_kwargs: (ssh, SshChannel(FakeParamikoChannel()))
    backend.run_ssh_cmd = lambda _cmd, **_kwargs: 1
    with pytest.raises(BackendError, match="Command 'script' did not create logfile"):
        backend.open_serial_console_via_ssh("SUT-fail")

    def mock_marker_fail(cmd, **kwargs):
        if "test -e" in cmd or "grep -q" in cmd:
            return 0
        return [0, "Script wrapper failed", ""] if kwargs.get("wantarray") else 0

    backend.run_ssh_cmd = mock_marker_fail
    with pytest.raises(BackendError, match="problem with virsh"):
        backend.open_serial_console_via_ssh("SUT-marker-fail")


def test_svirt_backend_serial_grab_and_assets(tmp_path):
    backend = SvirtBackend(make_vars())
    assert backend.start_serial_grab() is True
    backend.stop_serial_grab()

    b_hyp = SvirtBackend(
        make_vars(
            VIRSH_VMM_FAMILY="hyperv",
            VIRSH_GUEST="g",
            VIRSH_GUEST_PASSWORD="p",
            HYPERV_SERVER="hs",
            HYPERV_SERIAL_PORT="11",
        )
    )
    assert b_hyp.start_serial_grab("guest-h") is True
    assert FakeSSHClient.last.transport.channel.command == "socat - TCP4:hs:11,crnl"

    b_vmw = SvirtBackend(
        make_vars(
            VIRSH_VMM_FAMILY="vmware",
            VMWARE_HOST="vs",
            VMWARE_SERIAL_PORT="22",
        )
    )
    assert b_vmw.start_serial_grab("guest-v") is True
    assert FakeSSHClient.last.transport.channel.command == "socat - TCP4:vs:22,crnl"

    assert backend.get_wait_still_screen_on_here_doc_input() == 0
    assert b_hyp.get_wait_still_screen_on_here_doc_input() == 1
    assert b_vmw.get_wait_still_screen_on_here_doc_input() == 1

    target_dir = tmp_path / "assets"
    result = backend.do_extract_assets({"name": "test.qcow2", "dir": str(target_dir)})
    assert result == {"exported": str(target_dir / "test.qcow2")}
    assert (target_dir / "test.qcow2").read_bytes() == b"asset-from-hypervisor"


def test_svirt_backend_scp_get_reports_failure(tmp_path):
    backend = SvirtBackend(make_vars())
    session = SshSession("test-host", password="pw")
    FakeSSHClient.last.sftp_error = paramiko.SSHException("channel closed")
    backend.new_ssh_connection = lambda **_kwargs: session
    with pytest.raises(BackendError, match="SCP failed"):
        backend.scp_get("/var/lib/libvirt/images/asset.qcow2", str(tmp_path / "asset.qcow2"))


def test_console_variables_shared_with_backend():
    variables = make_vars()
    backend = SvirtBackend(variables)
    assert backend.variables is variables
    backend.start_serial_grab = lambda *_args: True
    console = SshVirtsh("svirt", {"hostname": "test-host"}, backend=backend, variables=variables)

    console.attach_to_running({"name": "guest"})

    assert variables["SVIRT_KEEP_VM_RUNNING"] == 1
    assert backend._is_keep_vm_running() is True
    commands = []
    backend.run_ssh_cmd = lambda cmd, **_kwargs: commands.append(cmd) or 0
    backend.do_stop_vm()
    assert not commands
