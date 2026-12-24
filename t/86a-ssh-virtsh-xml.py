# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, private-member-access]
import re
import xml.etree.ElementTree as ET  # ruff: ignore[suspicious-xml-etree-import]
from pathlib import Path

import pytest
from svirt_virtsh_fakes import FakeBackend

from os_autoinst.console.ssh_virtsh import (
    DomainXml,
    SshVirtsh,
    SshVirtshError,
)
from os_autoinst.testapi_vars import set_password

XML_VARIABLES = {"QEMURAM": 1024, "QEMUCPUS": 1}
VMWARE_VARIABLES = {
    **XML_VARIABLES,
    "VIRSH_VMM_FAMILY": "vmware",
    "VMWARE_HOST": "esx-host",
    "VMWARE_PASSWORD": "vmware-password",
    "VMWARE_DATASTORE": "datastore1",
}


def _canonical(xml: str) -> str:
    return ET.canonicalize(xml, strip_text=True)


def _fixture(name: str) -> str:
    content = Path(__file__).with_name(name).read_text()
    return _canonical(re.sub(r"<!--.*?-->\n?", "", content, flags=re.DOTALL))


def _virtsh(family: str = "kvm", **variables: object) -> SshVirtsh:
    backend = FakeBackend()
    backend.run_ssh_cmd_result = 0
    return SshVirtsh(
        "svirt",
        {"hostname": "vm-host"},
        backend=backend,
        variables={**XML_VARIABLES, "VIRSH_VMM_FAMILY": family, **variables},
    )


def test_domain_xml_matches_perl_fixture():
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
    xml.add_vnc({"port": 5901, "password": "secret"})
    for port in (0, 1, 2):
        xml.add_pty({"target_port": port})
    content = xml.to_string()
    assert _canonical(content) == _fixture("22-svirt-virsh-config.xml")
    assert "<emulator" not in content

    xml.add_disk(
        device="disk",
        source_file="/img.qcow2",
        dev="vda",
        bus="virtio",
        driver_type="qcow2",
        driver_cache="unsafe",
    )
    xml.add_interface({"type": "user", "mac": {"address": "52:54:00:12:34:56"}, "model": {"type": "virtio"}})
    content = xml.to_string()
    assert 'passwd="secret"' in content
    assert 'file="/img.qcow2"' in content
    assert "52:54:00:12:34:56" in content

    xml_simple = DomainXml("SUT-2", {"memory": 2048, "vcpu": 2})
    xml_simple.add_vnc()
    xml_simple.add_interface()
    content_simple = xml_simple.to_string()
    assert "passwd=" not in content_simple
    assert "<mac" not in content_simple


def test_domain_xml_variants():
    s390x = DomainXml("SUT", {"memory": 1024, "vcpu": 1, "arch": "s390x"}).to_string()
    assert "<features>\n    <apic/>\n    <pae/>\n  </features>" in s390x
    assert "<acpi/>" not in s390x

    xen = DomainXml("SUT", {"memory": 1024, "vcpu": 1, "vmm_family": "xen", "vmm_type": "linux"}).to_string()
    assert "<kernel>/usr/lib/grub2/x86_64-xen/grub.xen</kernel>" in xen
    assert "<on_reboot>destroy</on_reboot>" in xen

    vmware = DomainXml(
        "openQA-SUT-1",
        {
            "memory": 1024,
            "vcpu": 1,
            "vmm_family": "vmware",
            "vmm_type": "hvm",
            "arch": "x86_64",
            "uefi": True,
            "firmware": "efi",
            "description": "openQA WebUI: no-webui-set (1): 0-no-scenario",
        },
    ).to_string()
    assert '<os firmware="efi">' in vmware
    assert '<type arch="x86_64">hvm</type>' in vmware
    assert "<on_reboot>" not in vmware
    assert _canonical(vmware) == _fixture("22-svirt-virsh-config-uefi.xml")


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
        variables=VMWARE_VARIABLES,
    )

    with pytest.raises(SshVirtshError, match="VMware provisioning is not ported to the Python console"):
        virtsh.define_and_start()

    assert not backend.ssh_calls
    assert not backend.ssh_cmds


def test_ssh_virtsh_xml_helpers():
    virtsh = _virtsh()
    virtsh.add_pty({"target_port": 2})
    virtsh.add_vnc({"port": 5905, "password": "pw"})
    virtsh.add_disk({"file": "/disk.raw", "dev_id": "b"})
    virtsh.add_interface({"type": "user", "mac": {"address": "00:11:22:33:44:55"}})
    xml_str = virtsh.domain_xml_string()
    assert 'port="2"' in xml_str
    assert 'passwd="pw"' in xml_str
    assert 'source file="/var/lib/libvirt/images/disk.raw"' in xml_str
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
    assert '<memory unit="MiB">2048</memory>' in described_xml
    assert "<vcpu>2</vcpu>" in described_xml

    with pytest.raises(SshVirtshError, match="Need variable QEMURAM"):
        SshVirtsh("svirt", {"hostname": "vm-host"}).domain_xml_string()
    with pytest.raises(SshVirtshError, match="Need variable QEMUCPUS"):
        SshVirtsh("svirt", {"hostname": "vm-host"}, variables={"QEMURAM": 1024}).domain_xml_string()


def test_ssh_virtsh_add_pty_renders_all_perl_options():
    virtsh = _virtsh(VMWARE_SERIAL_PORT=10002)
    virtsh.add_pty({
        "pty_dev": "serial",
        "pty_dev_type": "tcp",
        "target_type": "xen",
        "target_port": 0,
        "protocol_type": "raw",
        "source": 1,
    })
    virtsh.add_pty({"target_port": 1})
    content = virtsh.domain_xml_string()
    assert '<serial type="tcp">' in content
    assert '<target type="xen" port="0"/>' in content
    assert '<protocol type="raw"/>' in content
    assert '<source mode="bind" host="0.0.0.0" service="10002"/>' in content
    assert '<console type="pty">' in content
    assert '<target port="1"/>' in content


def test_ssh_virtsh_add_usb_hub_and_input_devices():
    virtsh = _virtsh()
    virtsh.add_usb_hub()
    virtsh.add_input({"type": "tablet", "bus": "usb"})
    virtsh.add_input()
    content = virtsh.domain_xml_string()
    assert '<controller type="usb" index="0" ports="8"/>' in content
    assert '<input type="tablet" bus="usb"/>' in content
    assert '<input type="" bus=""/>' in content


def test_ssh_virtsh_add_vnc_uses_testapi_password_when_args_omit_it():
    set_password("testapi-secret")
    try:
        virtsh = _virtsh()
        virtsh.add_vnc({"port": 5901})
        assert 'passwd="testapi-secret"' in virtsh.domain_xml_string()
    finally:
        set_password(None)

    explicit = _virtsh()
    explicit.add_vnc({"port": 5902, "password": "explicit-secret"})
    assert 'passwd="explicit-secret"' in explicit.domain_xml_string()

    no_password = _virtsh()
    no_password.add_vnc({"port": 5903})
    assert "passwd=" not in no_password.domain_xml_string()


def test_ssh_virtsh_add_interface_renders_bridge_network_and_mac():
    bridge = _virtsh()
    bridge.add_interface({
        "type": "bridge",
        "source": {"bridge": "br0"},
        "mac": {"address": "00:16:3e:11:22:33"},
        "model": {"type": "netfront"},
    })
    content = bridge.domain_xml_string()
    assert '<interface type="bridge">' in content
    assert '<source bridge="br0"/>' in content
    assert '<mac address="00:16:3e:11:22:33"/>' in content
    assert '<model type="netfront"/>' in content

    network = _virtsh()
    network.add_interface({
        "type": "network",
        "source": {"network": "openqa"},
        "virtualport": {"type": "openvswitch"},
        "mac": {"address": "52:54:00:12:34:56"},
        "model": {"type": "virtio"},
    })
    content = network.domain_xml_string()
    assert '<source network="openqa"/>' in content
    assert '<virtualport type="openvswitch"/>' in content

    without_attributes = _virtsh()
    without_attributes.add_interface({"type": "user", "alias": "guest0"})
    assert "<alias/>" in without_attributes.domain_xml_string()


def test_ssh_virtsh_change_domain_element_adds_removes_and_sets_attributes():
    virtsh = _virtsh()
    virtsh.change_domain_element("funny", "guy", "hello")
    virtsh.change_domain_element("funny", "guy", " world")
    assert "<guy>hello world</guy>" in virtsh.domain_xml_string()

    virtsh.change_domain_element("funny", "guy", None)
    assert "hello world" not in virtsh.domain_xml_string()

    virtsh.change_domain_element("funny", "guy", {"hello": "world"})
    assert '<guy hello="world"/>' in virtsh.domain_xml_string()

    virtsh.change_domain_element("on_reboot", None)
    assert "<on_reboot>" not in virtsh.domain_xml_string()

    virtsh.change_domain_element("os", "boot", {"dev": "cdrom"})
    assert '<boot dev="cdrom"/>' in virtsh.domain_xml_string()

    with pytest.raises(SshVirtshError, match="needs a tag path and a value"):
        virtsh.change_domain_element("only-a-tag")


def test_ssh_virtsh_add_disk_renders_family_specific_devices():
    cases = (
        ("kvm", {"dev_id": "a", "file": "/img.qcow2"}, 'dev="vda" bus="virtio"', "qcow2", "unsafe"),
        ("kvm", {"cdrom": 1, "dev_id": "b", "file": "/iso/cd.iso"}, 'dev="hdb" bus="ide"', "raw", None),
        ("xen", {"dev_id": "c", "file": "/img.qcow2"}, 'dev="xvdc" bus="xen"', "qcow2", "unsafe"),
        ("xen", {"cdrom": 1, "dev_id": "d", "file": "/iso/cd.iso"}, 'dev="sdd" bus="scsi"', "raw", None),
        ("xen", {"dev_id": "e", "file": "/img.qcow2"}, 'dev="xvde" bus="xen"', "qcow2", "unsafe"),
        ("vmware", {"dev_id": "f", "file": "/img.qcow2"}, 'dev="hdf" bus="ide"', "", None),
    )
    for family, disk_args, target, driver_type, cache in cases:
        variables = VMWARE_VARIABLES if family == "vmware" else {}
        virtsh = _virtsh(family, **variables)
        if family == "xen" and disk_args["dev_id"] == "e":
            virtsh.vmm_type = "linux"
        virtsh.add_disk(disk_args)
        content = virtsh.domain_xml_string()
        assert target in content
        if family == "vmware":
            assert 'source file="[datastore1] openQA/img.qcow2"' in content
            assert "<driver" not in content
        else:
            assert f'<driver name="qemu" type="{driver_type}"' in content
            if cache:
                assert f'cache="{cache}"' in content
            else:
                assert "cache=" not in content
            assert 'source file="/var/lib/libvirt/images/' in content


def test_ssh_virtsh_add_disk_supports_bootorder():
    virtsh = _virtsh()
    virtsh.add_disk({"dev_id": "a", "file": "/img.qcow2", "bootorder": "1"})
    assert '<boot order="1"/>' in virtsh.domain_xml_string()


def test_ssh_virtsh_add_disk_rejects_missing_file_and_unsupported_family():
    with pytest.raises(SshVirtshError, match="No file given"):
        _virtsh().add_disk({"dev_id": "a"})
    with pytest.raises(SshVirtshError, match="Unsupported VMM family hyperv"):
        _virtsh("hyperv").add_disk({"dev_id": "a", "file": "/img.qcow2"})
