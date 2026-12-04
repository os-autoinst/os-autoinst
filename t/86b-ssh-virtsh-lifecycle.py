# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest
from svirt_virtsh_fakes import FakeBackend

from os_autoinst.console.ssh_virtsh import (
    SshVirtsh,
    SshVirtshError,
    SshVirtshSUT,
)


def test_ssh_virtsh_define_and_start(capsys):
    backend = FakeBackend()

    def run_ssh_cmd(cmd, **kwargs):
        backend.ssh_cmds.append((cmd, kwargs))
        if " define " in cmd:
            return (0, "", "")
        if " start " in cmd:
            return 0
        if " dumpxml " in cmd:
            return (0, "<domain type='kvm' id='7'><name>openQA-SUT-1</name></domain>", "")
        msg = f"unexpected command {cmd}"
        raise AssertionError(msg)

    backend.run_ssh_cmd = run_ssh_cmd
    virtsh = SshVirtsh("svirt", {"hostname": "vm-host"}, backend=backend, variables={"QEMURAM": 1024, "QEMUCPUS": 1})
    virtsh.add_vnc({"password": "vnc-secret"})

    virtsh.define_and_start()

    logged = capsys.readouterr().err
    assert "vnc-secret" not in logged
    assert "passwd='[masked]'" in logged
    assert "passwd='vnc-secret'" in backend.channel.written[0]
    assert virtsh._masked_xml("<graphics passwd='vnc-secret'/>") == "<graphics passwd='[masked]'/>"

    xml_file = "/var/lib/libvirt/images/openQA-SUT-1.xml"
    assert backend.stopped_svirt == 1
    assert backend.ssh_calls[0] == (
        f"cat > {xml_file}",
        {"keep_open": True, "hostname": "vm-host", "username": "root", "password": ""},
    )
    assert backend.channel.written[0].startswith("<domain type='kvm'>")
    assert "<name>openQA-SUT-1</name>" in backend.channel.written[0]
    assert backend.channel.eof_sent is True
    assert backend.channel.closed is True
    assert [cmd for cmd, _kwargs in backend.ssh_cmds] == [
        f"virsh define {xml_file}",
        "virsh start openQA-SUT-1 2> >(tee /tmp/os-autoinst-openQA-SUT-1-stderr.log >&2)",
        "virsh dumpxml openQA-SUT-1",
    ]
    assert backend.ssh_cmds[0][1]["wantarray"] is True
    assert virtsh.variables["VIRSH_VM_ID"] == "7"
    assert backend.serial_grab_started[-1] == "openQA-SUT-1"

    backend.stopped_svirt = 0
    virtsh.define_and_start(pre_cleanup=False)
    assert backend.stopped_svirt == 0

    backend.channel.write_result = 0
    with pytest.raises(SshVirtshError, match="ssh command failed"):
        virtsh.define_and_start()

    remote = SshVirtsh(
        "svirt",
        {"hostname": "vm-host"},
        backend=backend,
        variables={"QEMURAM": 1024, "QEMUCPUS": 1, "VMWARE_REMOTE_VMM": "-c esx://esx-host"},
    )
    assert remote.virsh() == "virsh -c esx://esx-host"


def test_ssh_virtsh_define_and_start_failures():
    backend = FakeBackend()
    virtsh = SshVirtsh("svirt", {"hostname": "vm-host"}, backend=backend, variables={"QEMURAM": 1024, "QEMUCPUS": 1})

    for result, expected in (
        ((1, "", "some define error\n"), "virsh define failed: some define error"),
        ((2, "", None), "virsh define failed: exit code 2"),
    ):
        backend.run_ssh_cmd_result = result
        with pytest.raises(SshVirtshError, match=expected):
            virtsh.define_and_start()

    backend.run_ssh_cmd_result = (1, "", "bad config passwd='define-secret'")
    with pytest.raises(SshVirtshError) as define_error:
        virtsh.define_and_start()
    assert "passwd='[masked]'" in str(define_error.value)
    assert "define-secret" not in str(define_error.value)

    def start_fails(cmd, **kwargs):
        backend.ssh_cmds.append((cmd, kwargs))
        if " define " in cmd:
            return (0, "", "")
        if " start " in cmd:
            return 1
        return (0, "<domain type='kvm'><graphics passwd='dump-secret'/></domain>", "")

    backend.run_ssh_cmd = start_fails
    with pytest.raises(SshVirtshError, match=r"virsh start failed: 1\n\nvirsh domain XML:") as start_error:
        virtsh.define_and_start()
    assert "passwd='[masked]'" in str(start_error.value)
    assert "dump-secret" not in str(start_error.value)

    def no_domain_id(cmd, **kwargs):
        backend.ssh_cmds.append((cmd, kwargs))
        if " define " in cmd:
            return (0, "", "")
        if " start " in cmd:
            return 0
        return (0, "<domain type='kvm'><graphics passwd='dump-secret'/></domain>", "")

    backend.run_ssh_cmd = no_domain_id
    virtsh.variables["VMWARE_VNC_OVER_WS"] = 1
    with pytest.raises(SshVirtshError, match="virsh domain XML does not specify VM ID") as vm_id_error:
        virtsh.define_and_start(pre_cleanup=False)
    assert "passwd='[masked]'" in str(vm_id_error.value)
    assert "dump-secret" not in str(vm_id_error.value)

    virtsh.variables.pop("VMWARE_VNC_OVER_WS")
    virtsh.define_and_start(pre_cleanup=False)
    assert not virtsh.variables["VIRSH_VM_ID"]
    assert not virtsh._domain_id("no xml here")


def test_ssh_virtsh_sut(capsys):
    backend = FakeBackend()
    sut = SshVirtshSUT("root-sut-serial", {}, backend=backend)
    assert sut.is_serial_terminal() is True
    assert sut.screen() is None
    assert sut.libvirt_domain == "openQA-SUT-1"
    assert sut.serial_port_no == 1
    assert sut.pty_dev == "console"

    sut.activate()
    assert "Activate console on libvirt_domain:openQA-SUT-1 devname:console port:1" in capsys.readouterr().err
    assert backend.serial_console_requests[-1] == (
        "openQA-SUT-1",
        {"devname": "console", "port": 1, "blocking": False},
    )
    assert sut.screen() is not None
    assert sut._ssh is not None

    # Disable
    sut.disable()
    assert sut.screen() is None
    assert sut._ssh is None
    # Disable twice is safe
    sut.disable()

    # Disable with _ssh having no disconnect method
    sut._ssh = object()
    sut.disable()
    assert sut._ssh is None

    # open_serial_console_via_ssh delegation
    ssh, chan = sut.open_serial_console_via_ssh("custom-domain", devname="devX", port=999)
    assert ssh is not None
    assert chan is not None

    # Errors without backend
    sut_no_backend = SshVirtshSUT("root-sut-serial", {})
    with pytest.raises(SshVirtshError, match="Backend does not support open_serial_console_via_ssh"):
        sut_no_backend.activate()

    with pytest.raises(SshVirtshError, match="No backend available to open serial console via ssh"):
        sut_no_backend.open_serial_console_via_ssh()
