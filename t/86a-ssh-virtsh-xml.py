# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest
from svirt_virtsh_fakes import FakeBackend

from os_autoinst.console.ssh_virtsh import (
    DomainXml,
    SshVirtsh,
    SshVirtshError,
)


def test_domain_xml():
    xml = DomainXml(
        "openQA-SUT-1",
        {
            "memory": 1024,
            "vcpu": 1,
            "vmm_family": "kvm",
            "vmm_type": "hvm",
            "description": "openQA WebUI: no-webui-set (1): 0-no-scenario",
        },
    )
    xml.add_pty(0)
    xml.add_pty(1)
    xml.add_pty(2)
    content = xml.to_string()
    assert "<domain type='kvm'>" in content
    assert "<name>openQA-SUT-1</name>" in content
    assert "<description>openQA WebUI: no-webui-set (1): 0-no-scenario</description>" in content
    assert "<memory unit='MiB'>1024</memory>" in content
    assert "<vcpu>1</vcpu>" in content
    assert "<os><type>hvm</type></os>" in content
    assert "<features><acpi/><apic/><pae/></features>" in content
    assert "<on_reboot>destroy</on_reboot>" in content
    assert "<emulator" not in content
    assert "port='2'" in content

    xml.add_vnc("secret")
    xml.add_disk("/img.qcow2", "vda")
    xml.add_interface("52:54:00:12:34:56")
    content = xml.to_string()
    assert "passwd='secret'" in content
    assert "source file='/img.qcow2'" in content
    assert "52:54:00:12:34:56" in content

    xml_simple = DomainXml("SUT-2", {"memory": 2048, "vcpu": 2})
    xml_simple.add_vnc()
    xml_simple.add_interface()
    content_simple = xml_simple.to_string()
    assert "passwd=" not in content_simple
    assert "<mac" not in content_simple


def test_domain_xml_variants():
    s390x = DomainXml("SUT", {"memory": 1024, "vcpu": 1, "arch": "s390x"}).to_string()
    assert "<features><apic/><pae/></features>" in s390x
    assert "<acpi/>" not in s390x

    xen = DomainXml("SUT", {"memory": 1024, "vcpu": 1, "vmm_family": "xen", "vmm_type": "linux"}).to_string()
    assert "<kernel>/usr/lib/grub2/x86_64-xen/grub.xen</kernel>" in xen
    assert "<on_reboot>destroy</on_reboot>" in xen

    vmware = DomainXml(
        "SUT",
        {"memory": 1024, "vcpu": 1, "vmm_family": "vmware", "arch": "x86_64", "uefi": True, "firmware": "efi"},
    ).to_string()
    assert "<os firmware='efi'><type arch='x86_64'>hvm</type></os>" in vmware
    assert "<on_reboot>" not in vmware


def test_domain_xml_requires_memory_and_cpus():
    with pytest.raises(SshVirtshError, match="Need variable QEMURAM"):
        DomainXml("SUT", {"vcpu": 1})
    with pytest.raises(SshVirtshError, match="Need variable QEMUCPUS"):
        DomainXml("SUT", {"memory": 1024})


def test_ssh_virtsh_uefi_loader():
    backend = FakeBackend()

    def firmware_present(cmd, **kwargs):
        backend.ssh_cmds.append((cmd, kwargs))
        return 0 if cmd == "test -e /usr/share/qemu/ovmf-x86_64-ms-code.bin" else 1

    backend.run_ssh_cmd = firmware_present
    variables = {"QEMURAM": 1024, "QEMUCPUS": 1, "UEFI": 1, "ARCH": "x86_64"}
    virtsh = SshVirtsh("svirt", {"hostname": "vm-host"}, backend=backend, variables=dict(variables))
    xml = virtsh.domain_xml_string()
    assert "<loader>/usr/share/qemu/ovmf-x86_64-ms-code.bin</loader>" in xml
    assert [cmd for cmd, _kwargs in backend.ssh_cmds] == [
        "test -e /usr/share/qemu/ovmf-x86_64-ms-4m-code.bin",
        "test -e /usr/share/qemu/ovmf-x86_64-ms-code.bin",
    ]

    def no_secure_boot_present(cmd, **kwargs):
        backend.ssh_cmds.append((cmd, kwargs))
        return 0 if cmd == "test -e /usr/share/qemu/ovmf-x86_64-4m-code.bin" else 1

    backend.ssh_cmds.clear()
    backend.run_ssh_cmd = no_secure_boot_present
    no_secure_boot = SshVirtsh(
        "svirt",
        {"hostname": "vm-host"},
        backend=backend,
        variables={**variables, "UEFI_SECURE_BOOT": 0},
    )
    assert "<loader>/usr/share/qemu/ovmf-x86_64-4m-code.bin</loader>" in no_secure_boot.domain_xml_string()
    assert [cmd for cmd, _kwargs in backend.ssh_cmds] == ["test -e /usr/share/qemu/ovmf-x86_64-4m-code.bin"]
    assert virtsh.ovmf_locations()[0] == "/usr/share/qemu/ovmf-x86_64-ms-4m-code.bin"

    vmware_credentials = {"VMWARE_HOST": "esx-host", "VMWARE_PASSWORD": "vmware-password"}
    for extra in (
        {"ARCH": "s390x"},
        {"VIRSH_VMM_FAMILY": "hyperv"},
        {"VIRSH_VMM_FAMILY": "vmware", **vmware_credentials},
        {"UEFI": 0},
    ):
        backend.ssh_cmds.clear()
        skipped = SshVirtsh(
            "svirt",
            {"hostname": "vm-host"},
            backend=backend,
            variables={**variables, **extra},
        )
        assert "<loader>" not in skipped.domain_xml_string()
        assert not backend.ssh_cmds

    def firmware_missing(cmd, **kwargs):
        backend.ssh_cmds.append((cmd, kwargs))
        return 1

    backend.run_ssh_cmd = firmware_missing
    missing = SshVirtsh(
        "svirt",
        {"hostname": "vm-host"},
        backend=backend,
        variables={**variables, "VIRSH_HOSTNAME": "uefi-host"},
    )
    with pytest.raises(SshVirtshError, match="No UEFI firmware can be found on hypervisor 'uefi-host'"):
        missing.domain_xml_string()


def test_ssh_virtsh_refuses_unported_vmware_provisioning():
    backend = FakeBackend()
    virtsh = SshVirtsh(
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

    with pytest.raises(SshVirtshError, match="VMware provisioning is not ported to the Python console"):
        virtsh.define_and_start()

    assert not backend.ssh_calls
    assert not backend.ssh_cmds


def test_ssh_virtsh_xml_helpers():
    virtsh = SshVirtsh("svirt", {"hostname": "vm-host"}, variables={"QEMURAM": 1024, "QEMUCPUS": 1})
    virtsh.add_pty({"port": 2})
    virtsh.add_vnc({"password": "pw"})
    virtsh.add_disk({"file": "/disk.raw", "dev": "vdb"})
    virtsh.add_interface({"mac": "00:11:22:33:44:55"})
    xml_str = virtsh.domain_xml_string()
    assert "port='2'" in xml_str
    assert "passwd='pw'" in xml_str
    assert "file='/disk.raw'" in xml_str
    assert "00:11:22:33:44:55" in xml_str

    described = SshVirtsh(
        "svirt",
        {"hostname": "vm-host"},
        variables={
            "QEMURAM": 2048,
            "QEMUCPUS": 2,
            "OPENQA_HOSTNAME": "webui.example",
            "NAME": "opensuse-Tumbleweed",
        },
    )
    described_xml = described.domain_xml_string()
    assert "<description>openQA WebUI: webui.example (1): opensuse-Tumbleweed</description>" in described_xml
    assert "<memory unit='MiB'>2048</memory>" in described_xml
    assert "<vcpu>2</vcpu>" in described_xml

    with pytest.raises(SshVirtshError, match="Need variable QEMURAM"):
        SshVirtsh("svirt", {"hostname": "vm-host"}).domain_xml_string()
    with pytest.raises(SshVirtshError, match="Need variable QEMUCPUS"):
        SshVirtsh("svirt", {"hostname": "vm-host"}, variables={"QEMURAM": 1024}).domain_xml_string()
