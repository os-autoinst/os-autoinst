# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use]

from pathlib import Path

import pytest
from qemu_backend_helpers import DummyConsole, FakeQmp, option_values

from os_autoinst.backend import qemu as qemu_module
from os_autoinst.backend.qemu import QemuBackend
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.qemu.builder import QemuBuilder
from os_autoinst.qemu.hw_profiles import SERIAL_ARGS, get_profile


def _registry() -> ConsoleRegistry:
    return ConsoleRegistry({}, env={"OS_AUTOINST_IMPL_CONSOLE_SUT": "python"}, classes={"vnc-base": DummyConsole})


def _start_qemu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variables: dict[str, object]):
    monkeypatch.chdir(tmp_path)
    backend = QemuBackend(variables, registry=_registry())
    captured: list[str] = []
    monkeypatch.setattr(backend, "_init_qemu_binaries", lambda: ("/usr/bin/qemu-system-x86_64", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(backend.proc, "exec_qemu", lambda cmdline: captured.extend(cmdline) or 42)
    monkeypatch.setattr(backend.proc, "connect_qmp", lambda: FakeQmp())
    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: (0, ""))
    backend.start_qemu()
    return backend, captured


def test_get_profile_builtin_external_and_missing() -> None:
    assert get_profile("default", "x86_64") == {"args": SERIAL_ARGS, "provides": ["serial"]}
    profile = get_profile("virt-manager-defaults", "x86_64")
    assert profile is not None
    assert ["machine", "q35"] in profile["args"]
    assert {"serial", "virtio-serial", "pci", "usb", "graphics", "balloon", "rng", "input"} <= set(profile["provides"])
    assert get_profile("default", "aarch64") == {"args": SERIAL_ARGS, "provides": ["serial"]}
    assert get_profile("virt-manager-defaults", "aarch64") is None
    assert get_profile("non-existent", "x86_64") is None


def test_custom_profile_files_and_invalid_profiles(tmp_path: Path) -> None:
    custom = tmp_path / "custom_profile.txt"
    custom.write_text("-machine q35\n-device my-custom-device\n-name ☺\n# comment\n\n", encoding="utf-8")
    backend = QemuBackend({"ARCH": "x86_64", "QEMU_HWPROFILE": str(custom), "CASEDIR": str(tmp_path)})
    builder = QemuBuilder()
    backend._apply_hwprofile(builder)
    assert builder.params == [
        "-machine",
        "q35",
        "-device",
        "my-custom-device",
        "-name",
        "☺",
    ]
    assert not backend._profile_has("serial")

    relative = tmp_path / "myprofile.args"
    relative.write_text("-device my-relative-device # inline comment\n", encoding="utf-8")
    backend = QemuBackend({"ARCH": "x86_64", "QEMU_HWPROFILE": "myprofile.args", "CASEDIR": str(tmp_path)})
    builder = QemuBuilder()
    backend._apply_hwprofile(builder)
    assert builder.params == ["-device", "my-relative-device"]

    with pytest.raises(
        RuntimeError, match="QEMU hardware profile 'virt-manager-defaults' not found for architecture 'aarch64'"
    ):
        QemuBackend({
            "ARCH": "aarch64",
            "QEMU_HWPROFILE": "virt-manager-defaults",
            "CASEDIR": str(tmp_path),
        })._apply_hwprofile(QemuBuilder())

    with pytest.raises(RuntimeError, match="QEMU hardware profile 'non-existent' not found for architecture 'x86_64'"):
        QemuBackend({"ARCH": "x86_64", "QEMU_HWPROFILE": "non-existent", "CASEDIR": str(tmp_path)})._apply_hwprofile(
            QemuBuilder()
        )


def test_default_profile_applies_without_casedir() -> None:
    backend = QemuBackend({"ARCH": "x86_64"})
    builder = QemuBuilder()
    backend._apply_hwprofile(builder)
    assert builder.params == [
        "-chardev",
        "ringbuf,id=serial0,logfile=serial0,logappend=on",
        "-serial",
        "chardev:serial0",
    ]
    assert backend._profile_has("serial")
    assert not backend._profile_has("virtio-serial")


def test_virt_manager_profile_gates_backend_devices(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend, captured = _start_qemu(
        tmp_path,
        monkeypatch,
        {
            "ARCH": "x86_64",
            "VNC": 1,
            "VIRTIO_CONSOLE": 1,
            "QEMU_VIRTIO_RNG": 1,
            "QEMU_VIRTIO_KEYBOARD": 1,
            "QEMU_HWPROFILE": "virt-manager-defaults",
            "QEMUMACHINE": "pc-q35-4.2",
            "CASEDIR": str(tmp_path),
        },
    )
    assert backend._profile_has("graphics")
    devices = option_values(captured, "-device")
    assert "virtio-serial" not in devices
    assert "virtio-rng-pci,rng=rng0" not in devices
    assert "VGA,edid=on,xres=1024,yres=768" not in devices
    assert "qemu-xhci" not in devices
    assert "usb-tablet" not in devices
    assert "virtio-keyboard" not in devices
    assert "pcie-root-port,id=root_port1,bus=pcie.0,chassis=1,slot=1,addr=0x1,multifunction=on" in devices
    assert "usb-tablet,bus=usb.0" in devices
    assert option_values(captured, "-machine")[-1] == "pc-q35-4.2"


def test_default_profile_adds_bus_and_input_devices(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend, captured = _start_qemu(
        tmp_path,
        monkeypatch,
        {
            "ARCH": "x86_64",
            "VNC": 1,
            "VIRTIO_CONSOLE": 1,
            "QEMU_VIRTIO_RNG": 1,
            "QEMU_VIRTIO_KEYBOARD": 1,
            "CASEDIR": str(tmp_path),
        },
    )
    devices = option_values(captured, "-device")
    assert "virtio-serial" in devices
    assert "qemu-xhci" in devices
    assert "usb-tablet" in devices
    assert "virtio-keyboard" in devices
    assert "virtio-rng-pci,rng=rng0" in devices
    assert not backend._profile_has("graphics")
