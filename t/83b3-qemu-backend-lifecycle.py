# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, float-equality-comparison, builtin-lambda-argument-shadowing, unnecessary-lambda]
import socket

import pytest
from qemu_backend_helpers import DummyConsole, FakeQmp, option_values

from os_autoinst.backend import qemu as qemu_module
from os_autoinst.backend.qemu import (
    QemuBackend,
)
from os_autoinst.console.registry import ConsoleRegistry


@pytest.fixture(autouse=True)
def _isolated_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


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


def _vnc_registry():
    return ConsoleRegistry({}, env={"OS_AUTOINST_IMPL_CONSOLE_SUT": "python"}, classes={"vnc-base": DummyConsole})


def test_start_qemu_vde_and_ofw_and_s390x(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    commands = []
    monkeypatch.setattr(qemu_module.osutils, "runcmd", lambda *args: commands.append(args) or 0)

    # VDE setup
    backend_vde = QemuBackend({
        "ARCH": "s390x",
        "NICTYPE": "vde",
        "NICVLAN": "100",
        "VDE_USE_SLIRP": 1,
        "QEMU_ONLY_EXEC": 1,
        "OFW": 1,
        "PXEBOOT": 1,
        "BOOTFROM": "d",
    })
    monkeypatch.setattr(backend_vde, "_init_qemu_binaries", lambda: ("/usr/bin/qemu-system-s390x", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend_vde, "_start_child_process", lambda cmd: 123)
    monkeypatch.setattr(backend_vde.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(backend_vde.proc, "exec_qemu", lambda cmd: 55)
    backend_vde.start_qemu()

    assert any("port/create" in cmd for cmd in commands)
    assert any("vlan/create" in cmd for cmd in commands)


def test_start_qemu_nbf_errors(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    b1 = QemuBackend({"NBF": "target", "QEMU_ONLY_EXEC": 1})
    monkeypatch.setattr(b1, "_init_qemu_binaries", lambda: ("/usr/bin/qemu", "/usr/bin/qemu-img"))
    monkeypatch.setattr(b1.proc, "init_blockdev_images", lambda: None)
    with pytest.raises(RuntimeError, match="Need variable WORKER_HOSTNAME"):
        b1.start_qemu()

    b2 = QemuBackend({"NBF": "target", "WORKER_HOSTNAME": "badhost", "QEMU_ONLY_EXEC": 1})
    monkeypatch.setattr(b2, "_init_qemu_binaries", lambda: ("/usr/bin/qemu", "/usr/bin/qemu-img"))
    monkeypatch.setattr(b2.proc, "init_blockdev_images", lambda: None)

    def failing_gethostbyname(_name):
        raise OSError("DNS resolution failure")

    monkeypatch.setattr(socket, "gethostbyname", failing_gethostbyname)
    with pytest.raises(RuntimeError, match="Unable to determine worker IP"):
        b2.start_qemu()


def test_start_qemu_registers_and_selects_sut_without_vnc(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    backend = QemuBackend({"ARCH": "x86_64"})
    monkeypatch.setattr(backend, "_init_qemu_binaries", lambda: ("/usr/bin/qemu", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(backend.proc, "exec_qemu", lambda cmd: 100)
    monkeypatch.setattr(backend.proc, "connect_qmp", lambda: FakeQmp())
    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: (0, ""))

    class FailingConsole(DummyConsole):
        def select(self):
            raise RuntimeError("Connection to VNC failed")

    registry = ConsoleRegistry({}, env={"OS_AUTOINST_IMPL_CONSOLE_SUT": "python"}, classes={"vnc-base": DummyConsole})
    backend.console_registry = registry
    backend.start_qemu()
    assert registry.console("sut").args["port"] == 5900

    failing = QemuBackend({"ARCH": "x86_64"})
    monkeypatch.setattr(failing, "_init_qemu_binaries", lambda: ("/usr/bin/qemu", "/usr/bin/qemu-img"))
    monkeypatch.setattr(failing.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(failing.proc, "exec_qemu", lambda cmd: 100)
    monkeypatch.setattr(failing.proc, "connect_qmp", lambda: FakeQmp())
    failing.console_registry = ConsoleRegistry(
        {}, env={"OS_AUTOINST_IMPL_CONSOLE_SUT": "python"}, classes={"vnc-base": FailingConsole}
    )
    with pytest.raises(RuntimeError, match="Connection to VNC failed"):
        failing.start_qemu()


def test_do_start_vm_calls_start_qemu():
    backend = QemuBackend()
    called = []
    backend.start_qemu = lambda: called.append(True)
    res = backend.do_start_vm()
    assert res == {}
    assert called == [True]


def test_start_qemu_vnc_console_and_vde_vlan_zero(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    backend = QemuBackend(
        {
            "ARCH": "x86_64",
            "VNC": 1,
            "NUMDISKS": 1,
            "NICTYPE": "vde",
            "NICVLAN": "0",
            "VDE_USE_SLIRP": 1,
            "QEMU_APPEND": " -vga none - ",
        },
        registry=_vnc_registry(),
    )
    monkeypatch.setattr(backend, "_init_qemu_binaries", lambda: ("/usr/bin/qemu", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(backend.proc, "exec_qemu", lambda cmd: 101)
    fake_qmp = FakeQmp()
    monkeypatch.setattr(backend.proc, "connect_qmp", lambda: fake_qmp)
    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: (0, ""))
    monkeypatch.setattr(qemu_module.osutils, "runcmd", lambda *args: 0)
    monkeypatch.setattr(backend, "_start_child_process", lambda cmd: 99)

    backend.start_qemu()
    assert backend.qemupipe == 101


def test_start_qemu_tap_and_snapshots_branches(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    backend_tap = QemuBackend(
        {
            "ARCH": "x86_64",
            "NICTYPE": "tap",
            "OVS_DEBUG": 1,
            "BOOTFROM": "c",
            "QEMU_VIDEO_DEVICE": "virtio-vga-gl",
        },
        registry=_vnc_registry(),
    )
    monkeypatch.setattr(backend_tap, "_init_qemu_binaries", lambda: ("/usr/bin/qemu", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend_tap.proc, "init_blockdev_images", lambda: None)
    captured = []
    monkeypatch.setattr(backend_tap.proc, "exec_qemu", lambda cmd: captured.extend(cmd) or 88)
    monkeypatch.setattr(backend_tap.proc, "connect_qmp", lambda: FakeQmp())
    dbus_calls = []
    monkeypatch.setattr(backend_tap, "_dbus_call", lambda fn, *args: dbus_calls.append((fn, args)) or (0, "ovs info"))

    backend_tap.start_qemu()
    assert backend_tap.qemupipe == 88
    assert ("set_vlan", ("tap254", 0)) in dbus_calls
    assert ("show", ()) in dbus_calls
    assert option_values(captured, "-boot") == ["order=c"]
    assert "-only-migratable" not in captured

    backend_tap.proc.stop_qemu = lambda: None
    backend_tap.stop_qemu()
    assert ("unset_vlan", ("tap254", 0)) in dbus_calls
    assert backend_tap.allocated_networks == 0
    backend_tap.stop_qemu()
    assert [call for call in dbus_calls if call[0] == "unset_vlan"] == [("unset_vlan", ("tap254", 0))]

    backend_tap_nodebug = QemuBackend(
        {
            "ARCH": "x86_64",
            "NICTYPE": "tap",
            "BOOTFROM": "c",
        },
        registry=_vnc_registry(),
    )
    monkeypatch.setattr(backend_tap_nodebug, "_init_qemu_binaries", lambda: ("/usr/bin/qemu", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend_tap_nodebug.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(backend_tap_nodebug.proc, "exec_qemu", lambda cmd: 87)
    monkeypatch.setattr(backend_tap_nodebug.proc, "connect_qmp", lambda: FakeQmp())
    backend_tap_nodebug._dbus_call = lambda fn, *args: (0, "")
    backend_tap_nodebug.start_qemu()
    assert backend_tap_nodebug.qemupipe == 87

    backend_vde_no_slirp = QemuBackend({
        "NICTYPE": "vde",
        "QEMU_ONLY_EXEC": 1,
        "QEMU_DISABLE_SNAPSHOTS": 1,
    })
    monkeypatch.setattr(backend_vde_no_slirp, "_init_qemu_binaries", lambda: ("/usr/bin/qemu", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend_vde_no_slirp.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(backend_vde_no_slirp.proc, "exec_qemu", lambda cmd: 89)
    monkeypatch.setattr(qemu_module.osutils, "runcmd", lambda *args: 0)
    backend_vde_no_slirp.start_qemu()
    assert backend_vde_no_slirp.qemupipe == 89
