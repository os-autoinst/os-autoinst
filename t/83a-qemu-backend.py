# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-function, undocumented-public-class]
import tempfile
from pathlib import Path

import pytest

from os_autoinst.backend import qemu, qemu_params
from os_autoinst.backend import qemu as qemu_module
from os_autoinst.qemu.builder import QemuBuilder

TPM_PATH = str(Path(tempfile.gettempdir()) / "tpmX")


@pytest.fixture
def warnings(monkeypatch):
    collected = []
    monkeypatch.setattr(qemu_module.log, "fctwarn", lambda text, *rest: collected.append((text, *rest)))
    return collected


@pytest.fixture
def diagnostics(monkeypatch):
    collected = []
    monkeypatch.setattr(qemu_module.log, "diag", collected.append)
    return collected


def test_find_ovmf_returns_the_first_existing_image(tmp_path):
    missing = str(tmp_path / "missing.bin")
    present = tmp_path / "present.bin"
    present.write_text("ovmf")
    assert qemu.find_ovmf([missing, str(present)]) == str(present)
    assert qemu.find_ovmf([missing]) is None
    assert qemu.find_ovmf() in {None, *qemu.OVMF_LOCATIONS}


def test_version_helpers():
    assert qemu.version_key("QEMU emulator version 7.2.1") == (7, 2, 1)
    assert qemu.version_key("no digits here") == ()
    assert qemu.version_key("4.2") < qemu.version_key("4.10")
    assert qemu.requires_audiodev("4.2")
    assert not qemu.requires_audiodev("4.1.1")
    assert qemu.parse_qemu_version("QEMU emulator version 8.2.2 (openSUSE)") == "8.2.2"
    assert not qemu.parse_qemu_version("qemu without a version")


def test_audio_capture_payloads_carry_the_audiodev_id_qemu_requires():
    assert qemu.start_audiocapture_payload("out.wav", "7.0") == {
        "execute": "human-monitor-command",
        "arguments": {"command-line": "wavcapture out.wav snd0 44100 16 1"},
    }
    assert qemu.start_audiocapture_payload("out.wav", "4.1") == {
        "execute": "human-monitor-command",
        "arguments": {"command-line": "wavcapture out.wav  44100 16 1"},
    }
    assert qemu.stop_audiocapture_payload() == {
        "execute": "human-monitor-command",
        "arguments": {"command-line": "stopcapture 0"},
    }
    assert qemu.wrap_hmc("info status")["execute"] == "human-monitor-command"


def test_virtio_console_names_follow_the_variable(tmp_path, monkeypatch):
    assert qemu.virtio_console_names({}) == []
    assert qemu.virtio_console_fifo_names({}) == []
    assert qemu.virtio_console_names({"VIRTIO_CONSOLE": 1}) == ["virtio_console", "virtio_console_user"]
    variables = {"VIRTIO_CONSOLE": 1, "VIRTIO_CONSOLE_NUM": 3}
    assert qemu.virtio_console_names(variables) == [
        "virtio_console",
        "virtio_console_user",
        "virtio_console1",
        "virtio_console2",
    ]
    assert "virtio_console_user.out" in qemu.virtio_console_fifo_names(variables)

    monkeypatch.chdir(tmp_path)
    qemu.create_virtio_console_fifos(variables)
    created = sorted(path.name for path in tmp_path.iterdir())
    assert created == [
        "virtio_console.in",
        "virtio_console.out",
        "virtio_console1.in",
        "virtio_console1.out",
        "virtio_console2.in",
        "virtio_console2.out",
        "virtio_console_user.in",
        "virtio_console_user.out",
    ]
    qemu.delete_virtio_console_fifos(variables)
    assert list(tmp_path.iterdir()) == []
    qemu.delete_virtio_console_fifos(variables)
    assert list(tmp_path.iterdir()) == []


def test_console_fifo_creates_and_replaces(tmp_path, warnings):
    fifo = tmp_path / "serial.in"
    fifo.write_text("stale")
    qemu.console_fifo(str(fifo))
    assert fifo.exists()
    assert warnings == []
    qemu.delete_virtio_console_fifos({})
    (tmp_path / "broken.in").unlink(missing_ok=True)


def test_console_fifo_reports_failures(tmp_path, warnings, monkeypatch):
    directory = tmp_path / "a-directory"
    directory.mkdir()

    def failing_mkfifo(path, mode):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(qemu_params.os, "mkfifo", failing_mkfifo)
    qemu.console_fifo(str(directory))
    assert "Could not unlink existing pipe" in warnings[0][0]
    assert "Failed to create pipe" in warnings[1][0]

    for name in qemu.virtio_console_fifo_names({"VIRTIO_CONSOLE": 1}):
        (directory / name).mkdir()
    monkeypatch.chdir(directory)
    qemu.delete_virtio_console_fifos({"VIRTIO_CONSOLE": 1})
    assert all("Could not unlink " in warning[0] for warning in warnings[2:])


def test_qemu_params_ofw_sets_the_machine_and_resolution():
    builder = QemuBuilder()
    variables = {}
    assert qemu.qemu_params_ofw(builder, variables, 1024, 768)
    assert variables == {"QEMUMACHINE": "usb=off"}
    assert builder.params == ["-g", "1024x768"]
    qemu.qemu_params_ofw(builder, {"QEMUMACHINE": "q35"}, 800, 600)
    assert builder.params[-2:] == ["-g", "800x600"]


@pytest.mark.parametrize(
    ("variables", "expected", "expected_warning"),
    [
        (
            {"QEMU_VIDEO_DEVICE": "virtio-vga-gl", "QEMUVGA": "std"},
            ["device", "virtio-vga-gl,edid=on,xres=1024,yres=768"],
            "Both QEMUVGA and QEMU_VIDEO_DEVICE",
        ),
        ({"QEMUVGA": "virtio"}, ["device", "virtio-vga,edid=on,xres=1024,yres=768"], "QEMUVGA is deprecated"),
        ({"QEMUVGA": "qxl"}, ["device", "qxl-vga"], "QEMUVGA is deprecated"),
        ({"QEMUVGA": "cirrus"}, ["device", "cirrus-vga"], "QEMUVGA is deprecated"),
        ({"QEMUVGA": "std"}, ["device", "VGA,edid=on,xres=1024,yres=768"], "QEMUVGA is deprecated"),
        ({"QEMUVGA": "unknown"}, ["device", "VGA,edid=on,xres=1024,yres=768"], "QEMUVGA is deprecated"),
        (
            {"QEMU_OVERRIDE_VIDEO_DEVICE_AARCH64": 1},
            ["device", "VGA,edid=on,xres=1024,yres=768"],
            "QEMU_OVERRIDE_VIDEO_DEVICE_AARCH64 is deprecated",
        ),
        ({"ARCH": "aarch64"}, ["device", "virtio-gpu-pci,edid=on,xres=1024,yres=768"], None),
        ({"ARCH": "s390x"}, ["device", "virtio-gpu,edid=on,xres=1024,yres=768"], None),
        ({"ARCH": "x86_64"}, ["device", "VGA,edid=on,xres=1024,yres=768"], None),
        (
            {"ARCH": "x86_64", "QEMU_VIDEO_DEVICE": "bochs-display", "QEMU_VIDEO_DEVICE_OPTIONS": "vgamem_mb=16"},
            ["device", "bochs-display,edid=on,xres=1024,yres=768,vgamem_mb=16"],
            None,
        ),
    ],
)
def test_graphics_backend_matches_the_perl_selection(variables, expected, expected_warning, warnings):
    builder = QemuBuilder()
    qemu.add_graphics_backend(builder, variables, 1024, 768)
    assert builder.params[:2] == [f"-{expected[0]}", expected[1]]
    if expected_warning:
        assert any(expected_warning in warning[0] for warning in warnings)
    else:
        assert warnings == []


def test_graphics_backend_enables_egl_for_virtio_vga_gl():
    builder = QemuBuilder()
    qemu.add_graphics_backend(builder, {"QEMU_VIDEO_DEVICE": "virtio-vga-gl"}, 1024, 768)
    assert builder.params == ["-device", "virtio-vga-gl,edid=on,xres=1024,yres=768", "-display", "egl-headless,gl=on"]


def test_tpm_setup_creates_the_state_directory_and_the_device(tmp_path):
    commands = []
    builder = QemuBuilder()
    variables = {
        "QEMUTPM": "instance",
        "WORKER_INSTANCE": "3",
        "QEMUTPM_PATH_PREFIX": f"{tmp_path}/tpm",
        "ARCH": "x86_64",
    }
    (tmp_path / "tpm3").mkdir()
    (tmp_path / "tpm3" / "stale").write_text("old")
    assert qemu.tpm_setup(builder, variables, run=lambda *args: commands.append(args) or 0)
    socket = tmp_path / "tpm3" / "swtpm-sock"
    assert commands == [
        (
            "swtpm",
            "socket",
            "--tpmstate",
            f"dir={tmp_path}/tpm3",
            "--ctrl",
            f"type=unixio,path={socket}",
            "--log",
            "level=20",
            "-d",
            "--tpm2",
        )
    ]
    assert not (tmp_path / "tpm3" / "stale").exists()
    assert builder.params == [
        "-chardev",
        f"socket,id=chrtpm,path={socket}",
        "-tpmdev",
        "emulator,id=tpm0,chardev=chrtpm",
        "-device",
        "tpm-tis,tpmdev=tpm0",
    ]


@pytest.mark.parametrize(
    ("variables", "expected_device", "expected_tpm2"),
    [
        (
            {"QEMUTPM": TPM_PATH, "ARCH": "ppc64le"},
            ["-device", "tpm-spapr,tpmdev=tpm0", "-device", "spapr-vscsi,id=scsi9,reg=0x00002000"],
            True,
        ),
        (
            {"QEMUTPM": TPM_PATH, "ARCH": "riscv64", "QEMUTPM_VER": "1.2"},
            ["-device", "tpm-tis-device,tpmdev=tpm0"],
            False,
        ),
        ({"QEMUTPM": TPM_PATH, "QEMUTPM_VER": "not-a-version"}, ["-device", "tpm-tis-device,tpmdev=tpm0"], False),
    ],
)
def test_tpm_setup_selects_the_device_per_architecture(
    variables, expected_device, expected_tpm2, tmp_path, monkeypatch
):
    commands = []
    monkeypatch.setattr(
        qemu_module, "osutils", type("Osutils", (), {"runcmd": staticmethod(lambda *args: commands.append(args) or 0)})
    )
    builder = QemuBuilder()
    path = Path(variables["QEMUTPM"])

    def fake_run(*args):
        commands.append(args)
        return 0

    assert qemu.tpm_setup(builder, variables, run=fake_run)
    assert builder.params[-len(expected_device) :] == expected_device
    assert ("--tpm2" in commands[0]) is expected_tpm2
    path.mkdir(parents=True, exist_ok=True)


def test_tpm_setup_is_skipped_without_qemutpm(tmp_path):
    builder = QemuBuilder()
    assert not qemu.tpm_setup(builder, {})
    assert builder.params == []


def test_hostfwd_ports_are_extracted_from_the_netdev_argument():
    arguments = "-netdev user,id=qanet0,hostfwd=tcp::20003-:22,hostfwd=udp::20004-:123,hostfwd=tcp::20005-:80"
    assert qemu.extract_hostfwd_ports(arguments) == ["20003", "20004", "20005"]
    assert qemu.extract_hostfwd_ports("no forwarding here") == []


def test_qemu_output_is_routed_to_the_log(diagnostics, warnings):
    qemu.process_qemu_output("qemu-system-x86_64: -device foo: warning\nplain line\n")
    assert diagnostics == ["QEMU: plain line", "QEMU: "]
    assert warnings == [("qemu-system-x86_64: -device foo: warning", "")]

    qemu.process_qemu_output("qemu-system-x86_64: terminating on signal 15\n")
    assert diagnostics[-2:] == ["QEMU: qemu-system-x86_64: terminating on signal 15", "QEMU: "]


def test_a_full_key_event_queue_ends_the_job(diagnostics):
    with pytest.raises(qemu.BackendError) as error:
        qemu.process_qemu_output("input: key event queue full")
    assert str(error.value) == "QEMU: Shutting down the job"
    assert diagnostics == []
