# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest

from os_autoinst.backend.base import Backend
from os_autoinst.backend.qemu import QemuBackend
from os_autoinst.qemu import network
from os_autoinst.qemu.builder import QemuBuilder, is_arm, is_ppc, is_riscv, is_s390x, is_x86


def test_architecture_helpers():
    assert is_arm("aarch64")
    assert is_arm("armv7l")
    assert not is_arm("x86_64")
    assert is_ppc("ppc64le")
    assert not is_ppc("x86_64")
    assert is_riscv("riscv64")
    assert not is_riscv("x86_64")
    assert is_s390x("s390x")
    assert not is_s390x("x86_64")
    assert is_x86("i586")
    assert is_x86("x86_64")
    assert not is_x86("aarch64")


def test_builder():  # ruff: ignore[too-many-statements]
    builder = QemuBuilder()
    builder.static_param("S")
    builder.static_param("m", "1024")
    builder.static_param()
    builder.static_param("device", ["a", "b"])
    assert builder.params == ["-S", "-m", "1024", "-", "-device", "a,b"]
    assert builder.cmdline()[0] == "qemu-kvm"

    numa = QemuBuilder()
    numa.with_numa({"QEMU_NUMA": True, "QEMUCPUS": 2, "QEMURAM": 1025})
    assert "memory-backend-ram,size=513m,id=m0" in numa.params
    assert QemuBuilder().with_numa({}).params == []

    assert QemuBuilder().with_vnc(1).params[-1] == ":1,share=force-shared"
    assert QemuBuilder().with_vnc(2, "extra").params[-1] == ":2,share=force-shared,extra"
    assert QemuBuilder().with_vnc(3, "").params[-1] == ":3,share=force-shared"
    assert QemuBuilder().with_qmp().params
    pci = QemuBuilder().with_pci("pci.0")
    assert pci.proc.controller_conf.get_controller("pci.0").model == "pci-bridge"
    assert QemuBuilder().with_nbd("nbd0", "localhost", 10809).params
    assert any(
        "export=disk" in item for item in QemuBuilder().with_nbd("nbd0", "localhost", 10809, "disk", tls=True).params
    )
    drive_builder = QemuBuilder().add_controller("virtio-scsi-pci", "scsi0").add_drive("hd0", "virtio-blk", "1G")
    assert any("scsi0" in item for item in drive_builder.cmdline())

    assert QemuBuilder()._bootfrom({"BOOTFROM": "disk"}) == "disk"
    assert QemuBuilder()._bootfrom({"BOOTFROM": "cdrom"}) == "cdrom"
    assert QemuBuilder()._bootfrom({"BOOTFROM": "net"}) == "net"
    assert not QemuBuilder()._bootfrom({})
    hdd_only: dict[str, object] = {"BOOT_HDD_IMAGE": True}
    assert QemuBuilder()._bootfrom(hdd_only) == "disk"
    assert hdd_only["BOOTFROM"] == "c"
    with pytest.raises(ValueError, match="unknown/unsupported boot order"):
        QemuBuilder()._bootfrom({"BOOTFROM": "bad"})

    smp = QemuBuilder().with_smp({
        "QEMUCPUS": 2,
        "QEMUSOCKETS": 1,
        "QEMUDIES": 1,
        "QEMUCLUSTERS": 1,
        "QEMUCORES": 1,
        "QEMUTHREADS": 1,
    })
    assert "sockets=1" in smp.params[-1]
    assert QemuBuilder().with_smp({"QEMUCPUS": 2}).params == ["-smp", "2"]
    assert QemuBuilder().with_smp({}).params == ["-smp", ""]


def test_network_helpers(monkeypatch):
    assert network.generate_mac(0, 0) == "52:54:00:12:00:00"
    assert network.generate_mac(511, 3) == "52:54:00:12:c1:ff"
    assert network.tap_device_name(None, 0) == "tap254"
    assert network.tap_device_name("manual", 1) == "tap318"
    assert network.tap_device_name(3, 1) == "tap66"
    settings = network.network_settings({"NICMAC": "a,b", "NICVLAN": "1,2", "TAPDEV": "tap0,auto"})
    assert settings["count"] == 2
    assert settings["tapdev"][1].startswith("tap")
    offline = network.network_settings({"OFFLINE_SUT": True})
    assert offline["count"] == 0
    existing = network.network_settings({"TAPDEV": "tap0"})
    assert existing["tapdev"] == ["tap0"]
    auto_tap = network.network_settings({"NICMAC": "a,b", "TAPDEV": "tap0"})
    assert auto_tap["count"] == 2
    assert auto_tap["tapdev"][1].startswith("tap")

    calls = []
    monkeypatch.setattr(network.osutils, "run", lambda *_args: (0, ""))
    monkeypatch.setattr(network.osutils, "run", lambda *_args: calls.append(_args) or (0, ""))
    network.tap_create("tap0")
    network.tap_delete("tap0")
    network.ovs_add_port("br0", "tap0")
    network.ovs_delete_port("br0", "tap0")
    assert len(calls) == 4
    monkeypatch.setattr(network.osutils, "run", lambda *_args: (1, "error"))
    for function, args in (
        (network.tap_create, ("tap0",)),
        (network.tap_delete, ("tap0",)),
        (network.ovs_add_port, ("br0", "tap0")),
        (network.ovs_delete_port, ("br0", "tap0")),
    ):
        with pytest.raises(RuntimeError, match="error"):
            function(*args)


def test_backend_delegates_to_qemu():
    assert type(Backend({})) is Backend
    assert isinstance(Backend({"BACKEND": "qemu"}), QemuBackend)
