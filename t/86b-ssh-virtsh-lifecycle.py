# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, private-member-access]
import types

import pytest
from svirt_virtsh_fakes import FakeBackend

from os_autoinst import vars as runtime_vars
from os_autoinst.console import virsh_disks as virsh_disks_module
from os_autoinst.console.ssh_virtsh import (
    SshVirtsh,
    SshVirtshError,
    SshVirtshSUT,
)

XML_VARIABLES = {"QEMURAM": 1024, "QEMUCPUS": 1}
VMWARE_VARIABLES = {
    **XML_VARIABLES,
    "VIRSH_VMM_FAMILY": "vmware",
    "VMWARE_HOST": "esx-host",
    "VMWARE_PASSWORD": "vmware-password",
    "VMWARE_DATASTORE": "datastore1",
}


def _virtsh(backend=None, family="kvm", **variables):
    return SshVirtsh(
        "svirt",
        {"hostname": "vm-host"},
        backend=backend or FakeBackend(),
        variables={**XML_VARIABLES, "VIRSH_VMM_FAMILY": family, **variables},
    )


def _sequence_backend(results):
    backend = FakeBackend()
    remaining = list(results)

    def run_ssh_cmd(cmd, **kwargs):
        backend.ssh_cmds.append((cmd, kwargs))
        return remaining.pop(0) if remaining else 0

    backend.run_ssh_cmd = run_ssh_cmd
    return backend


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
    virtsh.add_vnc({"port": 5901, "password": "vnc-secret"})

    virtsh.define_and_start()

    logged = capsys.readouterr().err
    assert "vnc-secret" not in logged
    assert 'passwd="[masked]"' in logged
    assert 'passwd="vnc-secret"' in backend.channel.written[0]
    assert virtsh._masked_xml("<graphics passwd='vnc-secret'/>") == "<graphics passwd='[masked]'/>"

    xml_file = "/var/lib/libvirt/images/openQA-SUT-1.xml"
    assert backend.stopped_svirt == 1
    assert backend.ssh_calls[0] == (
        f"cat > {xml_file}",
        {"keep_open": True, "hostname": "vm-host", "username": "root", "password": ""},
    )
    assert backend.channel.written[0].startswith('<?xml version="1.0"?>\n<domain type="kvm">')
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


def test_ssh_virtsh_add_disk_creates_qemu_images_with_requested_and_default_size():
    backend = FakeBackend()
    backend.run_ssh_cmd_result = (0, "", "")
    virtsh = _virtsh(backend)

    virtsh.add_disk({"create": 1, "dev_id": "a", "size": "30G"})
    assert backend.ssh_cmds[-1][0] == ("qemu-img create '/var/lib/libvirt/images/openQA-SUT-1a.img' -f qcow2 30G")

    virtsh.add_disk({"create": 1, "dev_id": "b"})
    assert backend.ssh_cmds[-1][0] == ("qemu-img create '/var/lib/libvirt/images/openQA-SUT-1b.img' -f qcow2 20G")
    content = virtsh.domain_xml_string()
    assert 'dev="vda" bus="virtio"' in content
    assert 'dev="vdb" bus="virtio"' in content


def test_ssh_virtsh_add_disk_retries_qemu_image_lock_and_recovers(monkeypatch):
    monkeypatch.setattr(virsh_disks_module, "time", types.SimpleNamespace(sleep=lambda _seconds: None))
    lock = (1, "", "lock")
    backend = _sequence_backend([lock] * 5 + [0, 0, (0, "", "")])
    virtsh = _virtsh(backend)

    virtsh.add_disk({"create": 1, "dev_id": "a", "size": "1G"})

    commands = [cmd for cmd, _kwargs in backend.ssh_cmds]
    assert "virsh destroy 'openQA-SUT-1'" in commands[-3]
    assert commands[-2] == "pkill -9 -f 'openQA-SUT-1'"
    assert commands[-1] == "qemu-img create '/var/lib/libvirt/images/openQA-SUT-1a.img' -f qcow2 1G"
    assert commands.count(commands[-1]) == 6


def test_ssh_virtsh_add_disk_gives_up_after_recovery_attempt(monkeypatch):
    monkeypatch.setattr(virsh_disks_module, "time", types.SimpleNamespace(sleep=lambda _seconds: None))
    lock = (1, "", "lock")
    backend = _sequence_backend([lock] * 5 + [0, 0, lock, lock])
    virtsh = _virtsh(backend)

    with pytest.raises(SshVirtshError, match="Too many attempts to create disk"):
        virtsh.add_disk({"create": 1, "dev_id": "a", "size": "1G"})


def test_ssh_virtsh_add_disk_reports_image_creation_errors():
    backend = FakeBackend()
    virtsh = _virtsh(backend)

    backend.run_ssh_cmd_result = (1, "", "disk full")
    with pytest.raises(SshVirtshError, match=r"qemu-img create failed.*disk full"):
        virtsh.add_disk({"create": 1, "dev_id": "a"})

    backend.run_ssh_cmd_result = (2, "", None)
    with pytest.raises(SshVirtshError, match=r"qemu-img create failed.*2"):
        virtsh.add_disk({"create": 1, "dev_id": "b"})

    backend.run_ssh_cmd_result = "malformed"
    with pytest.raises(SshVirtshError, match="Unexpected run_cmd result"):
        virtsh.add_disk({"create": 1, "dev_id": "c"})


def test_ssh_virtsh_add_disk_creates_vmware_thin_disk():
    backend = FakeBackend()
    backend.run_ssh_cmd_result = 0
    virtsh = _virtsh(backend, **VMWARE_VARIABLES)

    virtsh.add_disk({"create": 1, "dev_id": "a", "size": "40G"})

    command, kwargs = backend.ssh_cmds[-1]
    assert kwargs["hostname"] == "esx-host"
    assert "vim-cmd vmsvc/getallvms" in command
    assert "vmkfstools -v1 -U /vmfs/volumes/datastore1/openQA/openQA-SUT-1a.vmdk" in command
    assert "vmkfstools -v1 -c 40G --diskformat thin /vmfs/volumes/datastore1/openQA/openQA-SUT-1a.vmdk" in command
    content = virtsh.domain_xml_string()
    assert 'dev="hda" bus="ide"' in content
    assert 'source file="[datastore1] openQA/openQA-SUT-1a.vmdk"' in content

    backend.run_ssh_cmd_result = 1
    with pytest.raises(SshVirtshError, match="Can't create VMware image"):
        virtsh.add_disk({"create": 1, "dev_id": "b"})


def test_ssh_virtsh_add_disk_copies_vmware_cdrom_into_datastore():
    runtime_vars.set_var("VMWARE_NFS_DATASTORE", "nfs")
    try:
        backend = FakeBackend()
        backend.run_ssh_cmd_result = (0, "", "")
        virtsh = _virtsh(backend, **VMWARE_VARIABLES)

        virtsh.add_disk({"cdrom": 1, "dev_id": "b", "file": "/iso/cd.iso"})

        command, kwargs = backend.ssh_cmds[-1]
        assert kwargs["hostname"] == "esx-host"
        assert 'dest="/vmfs/volumes/datastore1/openQA/cd.iso"' in command
        content = virtsh.domain_xml_string()
        assert 'dev="hdb" bus="ide"' in content
        assert 'source file="[datastore1] openQA/cd.iso"' in content
        assert "<driver" not in content
    finally:
        runtime_vars.clear_vars()


def test_ssh_virtsh_add_disk_prepares_vmware_backingfile_and_nvram():
    runtime_vars.set_var("VMWARE_NFS_DATASTORE", "nfs")
    try:
        backend = _sequence_backend([(0, "", ""), 0, 0])
        virtsh = _virtsh(backend, **VMWARE_VARIABLES)

        virtsh.add_disk({"backingfile": 1, "dev_id": "a", "file": "foo_file.vmdk"})

        commands = [cmd for cmd, _kwargs in backend.ssh_cmds]
        assert any("vmkfstools -v1 -i /vmfs/volumes/datastore1/openQA/foo_file.vmdk" in cmd for cmd in commands)
        assert any("cp -f /vmfs/volumes/datastore1/openQA/foo_file.nvram" in cmd for cmd in commands)
        content = virtsh.domain_xml_string()
        assert 'source file="[datastore1] openQA/foo_file_openQA-SUT-1_thinfile.vmdk"' in content
    finally:
        runtime_vars.clear_vars()


def test_ssh_virtsh_copy_nvram_reports_missing_source_nvram():
    backend = FakeBackend()
    backend.run_ssh_cmd_result = 1
    virtsh = _virtsh(backend, **VMWARE_VARIABLES)

    with pytest.raises(SshVirtshError, match="No nvram was set in the source vmx file"):
        virtsh._copy_nvram_vmware("/vmfs/volumes/datastore1/openQA/", "/vmfs/volumes/ds/openQA/vm.vmdk")


def test_ssh_virtsh_add_disk_copies_backingfile_with_rsync_and_sizes_overlay():
    backend = _sequence_backend([
        0,
        (0, '{"virtual-size": 10737418240}', ""),
        (0, "", ""),
        0,
        (0, '{"virtual-size": 10737418240}', ""),
        (0, "", ""),
        0,
        (0, '{"virtual-size": 10737418240}', ""),
        (0, "", ""),
    ])
    virtsh = _virtsh(backend)
    base = "/var/lib/libvirt/images/base.img"

    virtsh.add_disk({"backingfile": 1, "dev_id": "a", "file": "/src/base.img", "size": "12"})
    assert backend.ssh_cmds[1][0] == "qemu-img info --force-share --output=json /src/base.img"
    assert backend.ssh_cmds[2][0] == (
        f"qemu-img create '/var/lib/libvirt/images/openQA-SUT-1a.img' -f qcow2 -F qcow2 -b '{base}' 12G"
    )

    virtsh.add_disk({"backingfile": 1, "dev_id": "b", "file": "/src/base.img", "size": "5"})
    assert backend.ssh_cmds[-1][0].endswith(" -F qcow2 -b '/var/lib/libvirt/images/base.img' 10737418240")

    virtsh.add_disk({"backingfile": 1, "dev_id": "c", "file": "/src/base.img"})
    assert backend.ssh_cmds[-1][0].endswith(" -F qcow2 -b '/var/lib/libvirt/images/base.img' 10737418240")
    content = virtsh.domain_xml_string()
    assert 'source file="/var/lib/libvirt/images/openQA-SUT-1a.img"' in content


def test_ssh_virtsh_copy_image_uses_worker_cache_and_decompresses(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    compressed = tmp_path / "cached.iso.xz"
    compressed.write_bytes(b"payload")
    monkeypatch.setattr(virsh_disks_module.shutil, "which", lambda _name: "/usr/bin/rsync")
    system_calls = []
    monkeypatch.setattr(SshVirtsh, "_system", staticmethod(system_calls.append))
    backend = FakeBackend()
    backend.run_ssh_cmd_result = 0
    virtsh = _virtsh(
        backend,
        SVIRT_WORKER_CACHE=1,
        SVIRT_ASSET_DOWNLOAD_INACTIVITY_TIMEOUT_M=1,
    )

    virtsh.add_disk({"cdrom": 1, "dev_id": "a", "file": "cached.iso.xz"})

    assert system_calls[0].startswith(
        "sshpass -p '' rsync -e 'ssh -o StrictHostKeyChecking=no' --timeout='60' --stats --partial --append-verify -av"
    )
    assert f"'{compressed}' 'root@vm-host:/var/lib/libvirt/images/cached.iso.xz'" in system_calls[0]
    assert backend.ssh_cmds[-1][0] == "nice ionice unxz -f -k '/var/lib/libvirt/images/cached.iso.xz'"
    assert 'source file="/var/lib/libvirt/images/cached.iso"' in virtsh.domain_xml_string()


def test_ssh_virtsh_copy_image_reports_rsync_failure():
    backend = FakeBackend()
    backend.run_ssh_cmd_result = 1
    virtsh = _virtsh(backend)

    with pytest.raises(SshVirtshError, match="rsync failed"):
        virtsh.add_disk({"cdrom": 1, "dev_id": "a", "file": "/iso/cd.iso"})


def test_ssh_virtsh_suspend_resume_and_get_remote_vmm():
    backend = FakeBackend()
    backend.run_ssh_cmd_result = 0
    virtsh = _virtsh(backend)

    virtsh.suspend()
    virtsh.resume()
    assert [cmd for cmd, _kwargs in backend.ssh_cmds] == [
        "virsh suspend openQA-SUT-1",
        "virsh resume openQA-SUT-1",
    ]

    backend.run_ssh_cmd_result = 1
    with pytest.raises(SshVirtshError, match="Can't suspend VM"):
        virtsh.suspend()
    with pytest.raises(SshVirtshError, match="Can't resume VM"):
        virtsh.resume()

    assert not virtsh.get_remote_vmm()
    virtsh.variables["VMWARE_REMOTE_VMM"] = "-c esx://esx-host"
    assert virtsh.get_remote_vmm() == "-c esx://esx-host"


def test_ssh_virtsh_provides_vmware_image_through_the_datastore_helper(monkeypatch):
    calls = []

    def fake_provide(*args, **kwargs):
        calls.append((args, kwargs))
        return "/vmfs/volumes/datastore1/openQA/image.vmdk"

    monkeypatch.setattr(virsh_disks_module, "provide_image_in_datastore", fake_provide)
    virtsh = _virtsh(family="vmware", **VMWARE_VARIABLES)

    result = virtsh.provide_image_vmware_in_ds("/src/image.vmdk.xz", "/vmfs/volumes/datastore1/openQA/", backingfile=1)

    assert result == "/vmfs/volumes/datastore1/openQA/image.vmdk"
    assert calls[0][0] == (virtsh, "/src/image.vmdk.xz", "/vmfs/volumes/datastore1/openQA/")
    assert calls[0][1] == {"backingfile": 1}


def test_ssh_virtsh_system_runs_a_local_command():
    assert SshVirtsh._system("true") == 0
