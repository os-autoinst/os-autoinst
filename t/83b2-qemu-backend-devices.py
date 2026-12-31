# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, float-equality-comparison, builtin-lambda-argument-shadowing, unnecessary-lambda]
import socket

import pytest
from qemu_backend_helpers import FakeQmp, option_values

from os_autoinst.backend import qemu as qemu_module
from os_autoinst.backend import qemu_params, qemu_process
from os_autoinst.backend.qemu import (
    QemuBackend,
    assert_port_availability,
    check_firmware,
    check_laptop,
    find_qemu_binary,
    find_qemu_img,
)
from os_autoinst.qemu.builder import QemuBuilder

# Runs the real `backend::qemu->start_qemu` with the same variable fixture and mocks the
# process, QMP, storage and console side effects, then prints the Perl builder's command
# line NUL-separated for a token-exact comparison.
PERL_QEMU_ORACLE = r"""
use backend::qemu;
use bmwqemu;
use distribution;
use Test::MockModule;
use Test::MockObject;
use Mojo::JSON qw(decode_json);

my ($vars_file, $workdir) = @ARGV;
open my $fh, '<', $vars_file or die "open $vars_file: $!";
my $json = do { local $/; <$fh> };
close $fh;
%bmwqemu::vars = %{decode_json($json)};
chdir $workdir or die "chdir $workdir: $!";
bmwqemu::init_logger();

my $proc = Test::MockModule->new('OpenQA::Qemu::Proc');
$proc->redefine(exec_qemu => sub { undef });
$proc->redefine(connect_qmp => sub { undef });
$proc->redefine(init_blockdev_images => sub { $_[0] });
$proc->redefine(configure_controllers => sub { $_[0] });
$proc->redefine(configure_blockdevs => sub { $_[0] });
$proc->redefine(configure_pflash => sub { $_[0] });
my $jsonrpc = Test::MockModule->new('myjsonrpc');
$jsonrpc->redefine(read_json => sub { undef });
my $backend_mock = Test::MockModule->new('backend::qemu', no_auto => 1);
$backend_mock->redefine(handle_qmp_command => sub { undef });
$backend_mock->mock(select_console => undef);
my $distri = Test::MockModule->new('distribution');
$distri->redefine(add_console => sub {
        my $console = Test::MockObject->new();
        $console->set_true('backend');
        return $console;
});
$testapi::distri = distribution->new;

my $backend = backend::qemu->new();
($backend->{"select_$_"} = Test::MockObject->new)->set_true('add') for qw(read write);
$backend->start_qemu() or die 'start_qemu failed';
print join("\0", $backend->{proc}->gen_cmdline);
"""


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


def test_find_qemu_helpers(monkeypatch, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    qemu_img = bin_dir / "qemu-img"
    qemu_img.write_text("dummy")
    qemu_img.chmod(0o755)
    qemu_system = bin_dir / "qemu-system-x86_64"
    qemu_system.write_text("dummy")
    qemu_system.chmod(0o755)

    assert find_qemu_img([str(tmp_path / "empty"), str(bin_dir)]) == str(qemu_img)
    assert find_qemu_img([str(tmp_path / "empty")]) is None

    assert find_qemu_binary({}, environ={"QEMU": "/custom/qemu"}) == "/custom/qemu"
    assert find_qemu_binary({"QEMU": "x86_64"}, environ={}, directories=[str(bin_dir)]) == str(qemu_system)
    assert find_qemu_binary({"WORKER_CLASS": "qemu_x86_64,other"}, environ={}, directories=[str(bin_dir)]) == str(
        qemu_system
    )
    assert find_qemu_binary({}, environ={}, directories=[str(bin_dir)]) == str(qemu_system)
    assert find_qemu_binary({}, environ={}, directories=[str(tmp_path / "empty")]) is None


def test_check_firmware_and_bios(tmp_path, monkeypatch):
    ovmf = tmp_path / "ovmf-x86_64-ms-4m-code.bin"
    ovmf.write_text("ovmf")
    monkeypatch.setattr(qemu_params, "find_ovmf", lambda: str(ovmf))

    uefi_vars = {"UEFI": 1, "ARCH": "x86_64"}
    check_firmware(uefi_vars)
    assert uefi_vars["UEFI_PFLASH_CODE"] == str(ovmf)
    assert uefi_vars["UEFI_PFLASH_VARS"] == str(tmp_path / "ovmf-x86_64-ms-4m-vars.bin")

    monkeypatch.setattr(qemu_params, "find_ovmf", lambda: None)
    with pytest.raises(RuntimeError, match="No UEFI firmware can be found"):
        check_firmware({"UEFI": 1, "ARCH": "x86_64"}, seabios_locations=[])

    check_firmware({"UEFI": 1, "ARCH": "aarch64"})

    seabios_dir = tmp_path / "seabios"
    seabios_dir.mkdir()
    bios_bin = seabios_dir / "bios-256k.bin"
    bios_bin.write_text("seabios")
    bios_vars = {"BIOS": "bios-256k.bin"}
    check_firmware(bios_vars, seabios_locations=[str(seabios_dir)])
    assert bios_vars["BIOS"] == str(bios_bin)

    with pytest.raises(RuntimeError, match="not found in any of"):
        check_firmware({"BIOS": "missing.bin"}, seabios_locations=[str(tmp_path / "empty")])

    kernel_bin = tmp_path / "vmlinuz"
    kernel_bin.write_text("kernel")
    kernel_vars = {"KERNEL": str(kernel_bin)}
    check_firmware(kernel_vars)
    assert kernel_vars["KERNEL"] == str(kernel_bin.resolve())

    with pytest.raises(RuntimeError, match="missing, check KERNEL"):
        check_firmware({"KERNEL": str(tmp_path / "nonexistent")})


def test_check_laptop(tmp_path):
    check_laptop({})
    with pytest.raises(ValueError, match="invalid characters in LAPTOP"):
        check_laptop({"LAPTOP": "foo/bar"})
    with pytest.raises(ValueError, match="invalid characters in LAPTOP"):
        check_laptop({"LAPTOP": "../foo"})

    with pytest.raises(RuntimeError, match="no dmi data for"):
        check_laptop({"LAPTOP": "1"}, topdir=tmp_path)

    dmi_dir = tmp_path / "dmidata" / "hp_elitebook_820g1"
    dmi_dir.mkdir(parents=True)
    check_laptop({"LAPTOP": "1"}, topdir=tmp_path)


def test_assert_port_availability(monkeypatch):
    def fake_connect_success(self, address):
        return None

    def fake_connect_fail(self, address):
        raise OSError("Connection refused")

    monkeypatch.setattr(socket.socket, "connect", fake_connect_fail)
    assert assert_port_availability(12345, "test-service") == 0

    monkeypatch.setattr(socket.socket, "connect", fake_connect_success)
    with pytest.raises(RuntimeError, match="is already in use"):
        assert_port_availability(12345, "test-service")


def test_qemu_backend_qmp_and_dbus_methods(monkeypatch):
    backend = QemuBackend()
    backend.qmpsocket = FakeQmp()
    res = backend.handle_qmp_command({"execute": "status"})
    assert res == {"return": {"status": "running"}}
    res2 = backend.execute_qmp_command({"query": {"execute": "status"}})
    assert res2 == {"return": {"status": "running"}}

    backend.variables["QEMU_ONLY_EXEC"] = 1
    assert backend.handle_qmp_command({"execute": "status"}) is None
    del backend.variables["QEMU_ONLY_EXEC"]

    backend.qmpsocket = None
    with pytest.raises(RuntimeError, match="QMP socket not connected"):
        backend.handle_qmp_command({"execute": "status"})

    backend.expected_shutdown = True
    assert backend.handle_qmp_command({"execute": "query-status"}) == {"return": {"status": "shutdown"}}
    with pytest.raises(RuntimeError, match="QMP socket not connected"):
        backend.handle_qmp_command({"execute": "quit"})

    backend.qmpsocket = FakeQmp()
    assert backend.handle_qmp_command({"execute": "fail query-status"}) == {"return": {"status": "shutdown"}}
    with pytest.raises(RuntimeError, match="simulated qmp error"):
        backend.handle_qmp_command({"execute": "fail"})

    backend.expected_shutdown = False
    with pytest.raises(RuntimeError, match="simulated qmp error"):
        backend.handle_qmp_command({"execute": "fail"})

    monkeypatch.setattr(backend, "_dbus_do_call", lambda fn, *args: (0, "ok result"))
    status, msg = backend._dbus_call("set_vlan", "tap0", 42)
    assert status == 0
    assert msg == "ok result"

    monkeypatch.setattr(backend, "_dbus_do_call", lambda fn, *args: (1, "dbus failure"))
    with pytest.raises(RuntimeError, match="dbus failure"):
        backend._dbus_call("set_vlan", "tap0", 42)

    backend.variables["QEMU_NON_FATAL_DBUS_CALL"] = 1
    status, msg = backend._dbus_call("set_vlan", "tap0", 42)
    assert status is None
    assert msg is None


def test_qemu_backend_can_handle(warnings):
    backend = QemuBackend()
    assert backend.can_handle({"function": "other"}) is None
    assert backend.can_handle({"function": "snapshots"}) == {"ret": 1}

    backend.variables["QEMU_DISABLE_SNAPSHOTS"] = 1
    assert backend.can_handle({"function": "snapshots"}) is None
    del backend.variables["QEMU_DISABLE_SNAPSHOTS"]

    backend.variables["HDDMODEL"] = "nvme"
    assert backend.can_handle({"function": "snapshots"}) is None
    assert len(warnings) == 1
    assert "NVMe drives can not be migrated" in warnings[0][0]

    assert backend.can_handle({"function": "snapshots", "no_warn": True}) is None
    assert len(warnings) == 1


def test_qemu_backend_children_and_version(monkeypatch):
    backend = QemuBackend()
    calls = []

    class DummyProc:
        def __init__(self, pid):
            self.pid = pid

        def terminate(self):
            calls.append(("terminate", self.pid))

        def wait(self, timeout=None):
            calls.append(("wait", self.pid, timeout))

    monkeypatch.setattr(qemu_process.subprocess, "Popen", lambda cmd: DummyProc(999))
    pid = backend._start_child_process(["dummy-cmd"])
    assert pid == 999
    backend._stop_children_processes()
    assert ("terminate", 999) in calls
    assert ("wait", 999, 5) in calls
    assert backend._children_processes == []

    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: (0, "QEMU emulator version 8.2.0"))
    assert backend.determine_qemu_version("qemu-system-x86_64") == "8.2.0"
    assert backend.qemu_version == "8.2.0"

    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: (1, ""))
    assert not backend.determine_qemu_version("qemu-system-x86_64")
    assert not backend.qemu_version


def test_dbus_do_call(monkeypatch):
    calls = []
    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: calls.append(args) or (0, "output"))
    status, out = QemuBackend._dbus_do_call("get_status", "arg1")
    assert status == 0
    assert out == "output"
    assert "busctl" in calls[0]


def test_find_qemu_binary_fallbacks(tmp_path):
    assert find_qemu_binary({"QEMU": "nonexistent"}, environ={}, directories=[str(tmp_path)]) is None
    assert (
        find_qemu_binary({"WORKER_CLASS": "qemu_x86_64,qemu_other"}, environ={}, directories=[str(tmp_path / "empty")])
        is None
    )


def test_check_uefi_and_laptop_variations(tmp_path):
    uefi_vars = {"UEFI": 1, "ARCH": "x86_64", "UEFI_PFLASH_CODE": "/path/to/CODE.fd"}
    check_firmware(uefi_vars)
    assert uefi_vars["UEFI_PFLASH_VARS"] == "/path/to/VARS.fd"

    dmi_dir = tmp_path / "dmidata" / "dell_e6330"
    dmi_dir.mkdir(parents=True)
    check_laptop({"LAPTOP": "dell_e6330"}, topdir=tmp_path)


def test_add_network_devices_branches(tmp_path):
    backend = QemuBackend({
        "NICTYPE": "user",
        "NICMODEL": "virtio-net",
        "NICTYPE_USER_OPTIONS": "hostfwd=tcp::20002-:22",
        "QEMU_ENABLE_SMBD": 1,
        "NICPCIADDR": 3,
        "PXEBOOT": 1,
    })
    builder = QemuBuilder()
    settings = {"count": 1, "nicmac": ["52:54:00:12:34:56"]}
    backend._add_network_devices(builder, tmp_path / "raid", settings)
    netdevs = option_values(builder.params, "-netdev")
    assert netdevs[0].split(",") == [
        "user",
        "id=qanet0",
        "hostfwd=tcp::20002-:22",
        f"smb={tmp_path}",
    ]
    assert option_values(builder.params, "-device") == [
        "virtio-net,netdev=qanet0,mac=52:54:00:12:34:56,bootindex=1,bus=pci.0,addr=0x3"
    ]

    backend_multi = QemuBackend({
        "NICTYPE": "user",
        "NICMODEL": "virtio-net",
        "NICPCIADDR": 3,
        "PXEBOOT": 1,
    })
    builder_multi = QemuBuilder()
    backend_multi._add_network_devices(
        builder_multi,
        tmp_path / "raid",
        {"count": 2, "nicmac": ["52:54:00:12:00:00", "52:54:00:12:00:01"]},
    )
    assert option_values(builder_multi.params, "-netdev") == ["user,id=qanet0", "user,id=qanet1"]
    assert option_values(builder_multi.params, "-device") == [
        "virtio-net,netdev=qanet0,mac=52:54:00:12:00:00,bootindex=1,bus=pci.0,addr=0x3",
        "virtio-net,netdev=qanet1,mac=52:54:00:12:00:01,bootindex=2,bus=pci.0,addr=0x4",
    ]

    backend_tap = QemuBackend({"NICTYPE": "tap", "NICMODEL": "virtio-net"})
    builder_tap = QemuBuilder()
    backend_tap._add_network_devices(
        builder_tap,
        tmp_path / "raid",
        {"count": 1, "tapdev": ["tap0"], "tapscript": ["no"], "tapdownscript": ["no"], "nicmac": ["52:54:00:12:34:56"]},
    )
    assert option_values(builder_tap.params, "-netdev") == ["tap,id=qanet0,ifname=tap0,script=no,downscript=no"]
    assert option_values(builder_tap.params, "-device") == ["virtio-net,netdev=qanet0,mac=52:54:00:12:34:56"]

    backend_vde = QemuBackend({"NICTYPE": "vde", "NICMODEL": "virtio-net", "VDE_PORT": 4})
    builder_vde = QemuBuilder()
    backend_vde._add_network_devices(
        builder_vde,
        tmp_path / "raid",
        {"count": 1, "nicmac": ["52:54:00:12:34:56"]},
    )
    assert option_values(builder_vde.params, "-netdev") == ["vde,id=qanet0,sock=./vde.ctl,port=4"]

    backend_bad = QemuBackend({"NICTYPE": "bad_type", "NICMODEL": "virtio-net"})
    with pytest.raises(ValueError, match="unknown NICTYPE"):
        backend_bad._add_network_devices(
            QemuBuilder(), tmp_path / "raid", {"count": 1, "nicmac": ["52:54:00:12:34:56"]}
        )


def test_add_boot_and_audio_and_input_branches(tmp_path):
    backend = QemuBackend({
        "ARCH": "x86_64",
        "PXEBOOT": "once",
        "BIOS": str(tmp_path / "bios.bin"),
        "KERNEL": str(tmp_path / "kernel"),
        "INITRD": str(tmp_path / "initrd"),
        "APPEND": "console=ttyS0",
        "QEMU_AUDIODEV": "ac97",
        "QEMU_AUDIOBACKEND": "alsa",
    })
    backend.qemu_version = "8.2.0"
    (tmp_path / "bios.bin").write_text("b")
    (tmp_path / "kernel").write_text("k")
    (tmp_path / "initrd").write_text("i")
    builder = QemuBuilder()
    backend._add_boot(builder, "x86_64")
    backend._add_audio_and_fdc(builder, "x86_64")
    backend._add_input(builder, "x86_64", use_usb_kbd=True)
    cmd = " ".join(builder.params)
    assert "once=n" in cmd
    assert "-bios" in cmd
    assert "-kernel" in cmd
    assert "-initrd" in cmd
    assert "-append console=ttyS0" in cmd
    assert "-audiodev alsa,id=snd0" in cmd
    assert "-device ac97,audiodev=snd0" in cmd
    assert "-device usb-kbd" in cmd

    backend_old = QemuBackend({"ARCH": "x86_64", "QEMU_SOUNDHW": "sb16"})
    backend_old.qemu_version = "4.0.0"
    builder_old = QemuBuilder()
    backend_old._add_audio_and_fdc(builder_old, "x86_64")
    assert "-soundhw sb16" in " ".join(builder_old.params)
