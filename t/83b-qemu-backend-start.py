# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, float-equality-comparison, builtin-lambda-argument-shadowing, unnecessary-lambda]
import json
import os
import shutil
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import]
from pathlib import Path

import pytest
from qemu_backend_helpers import DummyConsole, FakeQmp, option_values

from os_autoinst.backend import qemu as qemu_module
from os_autoinst.backend import qemu_cmdline, qemu_setup
from os_autoinst.backend.base import Backend
from os_autoinst.backend.errors import LegacyConsoleError
from os_autoinst.backend.qemu import (
    QemuBackend,
)
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.qemu.builder import QemuBuilder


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


def test_backend_new_delegates_to_qemu():
    generic = Backend({})
    assert type(generic) is Backend

    qemu_instance = Backend({"BACKEND": "qemu"})
    assert isinstance(qemu_instance, QemuBackend)

    class CustomBackend(Backend):
        pass

    custom = CustomBackend({"BACKEND": "qemu"})
    assert type(custom) is CustomBackend


def test_start_qemu_minimal_execution(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    backend = QemuBackend(
        {
            "ARCH": "x86_64",
            "QEMU_NO_KVM": 1,
            "QEMU_NO_TABLET": 1,
            "QEMU_NO_FDC_SET": 1,
            "QEMU_VIRTIO_RNG": 0,
        },
        registry=_vnc_registry(),
    )

    fake_qmp = FakeQmp()
    monkeypatch.setattr(backend, "_init_qemu_binaries", lambda: ("/usr/bin/qemu-system-x86_64", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(backend.proc, "exec_qemu", lambda cmdline: 42)
    monkeypatch.setattr(backend.proc, "connect_qmp", lambda: fake_qmp)
    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: (0, ""))
    backend.start_qemu()

    assert backend.qemupipe == 42
    assert backend.qmpsocket is fake_qmp
    assert ("qmp_capabilities", None, False, None) in fake_qmp.calls
    assert ("cont", None, False, None) in fake_qmp.calls
    assert (tmp_path / "vars.json").exists()
    assert (tmp_path / "raid").is_dir()
    assert backend.select_read.get_name(42) == "qemu::start_qemu::qemu_pipe"
    assert backend.select_write.get_name(42) == "qemu::start_qemu::qemu_pipe"


def test_start_qemu_accepts_a_legacy_console_selection_error(tmp_path, monkeypatch):
    backend = QemuBackend(
        {
            "ARCH": "x86_64",
            "QEMU_NO_KVM": 1,
            "QEMU_NO_TABLET": 1,
            "QEMU_NO_FDC_SET": 1,
            "QEMU_VIRTIO_RNG": 0,
        },
        registry=_vnc_registry(),
    )
    monkeypatch.setattr(backend, "_init_qemu_binaries", lambda: ("/usr/bin/qemu-system-x86_64", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(backend.proc, "exec_qemu", lambda cmdline: 42)
    monkeypatch.setattr(backend.proc, "connect_qmp", lambda: FakeQmp())
    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: (0, ""))

    def reject_console(*_args, **_kwargs):
        raise LegacyConsoleError("legacy console unavailable")

    monkeypatch.setattr(backend, "select_console", reject_console)
    backend.start_qemu()
    assert backend.qemupipe == 42


def test_start_qemu_restart_command_keeps_the_qmp_socket(tmp_path, monkeypatch):
    backend = QemuBackend(
        {
            "ARCH": "x86_64",
            "QEMU_NO_KVM": 1,
            "QEMU_NO_TABLET": 1,
            "QEMU_NO_FDC_SET": 1,
            "QEMU_VIRTIO_RNG": 0,
        },
        registry=_vnc_registry(),
    )
    monkeypatch.setattr(backend, "_init_qemu_binaries", lambda: ("/usr/bin/qemu-system-x86_64", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend.proc, "init_blockdev_images", lambda: None)
    started: list[list[str]] = []
    monkeypatch.setattr(backend.proc, "exec_qemu", lambda cmdline: started.append(cmdline) or 42)
    monkeypatch.setattr(backend.proc, "connect_qmp", lambda: FakeQmp())
    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: (0, ""))

    backend.start_qemu()

    restart = backend.proc.gen_cmdline()
    assert restart == started[0]
    assert "-qmp" in restart
    assert restart[restart.index("-qmp") + 1] == "chardev:qmp_socket"


def test_start_qemu_tolerates_a_missing_chattr(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    backend = QemuBackend(
        {"ARCH": "x86_64", "QEMU_NO_KVM": 1, "QEMU_VIRTIO_RNG": 0},
        registry=_vnc_registry(),
    )
    monkeypatch.setattr(backend, "_init_qemu_binaries", lambda: ("/usr/bin/qemu-system-x86_64", "/usr/bin/qemu-img"))
    monkeypatch.setattr(backend.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(backend.proc, "exec_qemu", lambda cmdline: 43)
    monkeypatch.setattr(backend.proc, "connect_qmp", lambda: FakeQmp())

    def run(*args):
        if args[0] == "/usr/bin/chattr":
            raise FileNotFoundError("/usr/bin/chattr")
        return (0, "")

    monkeypatch.setattr(qemu_module.osutils, "run", run)
    backend.start_qemu()
    assert backend.qemupipe == 43


def test_start_qemu_argv_matches_the_perl_builder(tmp_path, monkeypatch):
    repo_root = Path(__file__).resolve().parents[1]
    if not (repo_root / "backend" / "qemu.pm").is_file():
        pytest.skip("Perl qemu builder oracle removed with the Perl implementation")
    fixture = {
        "ARCH": "x86_64",
        "QEMUCPUS": 2,
        "QEMURAM": 1024,
        "QEMU_NO_KVM": 1,
        "QEMU_NO_TABLET": 1,
        "QEMU_NO_FDC_SET": 1,
        "QEMU_VIRTIO_RNG": 0,
        "BOOTFROM": "d",
        "QEMU_APPEND": "version -M ?",
    }
    qemu_bin = "/usr/bin/qemu-system-x86_64"
    monkeypatch.setenv("QEMU", qemu_bin)

    workdir = tmp_path / "python"
    workdir.mkdir()
    monkeypatch.chdir(workdir)
    backend = QemuBackend(dict(fixture))
    captured: list[str] = []
    for name in ("configure_controllers", "configure_blockdevs", "configure_pflash", "init_blockdev_images"):
        monkeypatch.setattr(backend.proc, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(backend.proc, "exec_qemu", lambda cmdline: captured.extend(cmdline) or 42)
    monkeypatch.setattr(backend.proc, "connect_qmp", FakeQmp)

    backend.start_qemu()

    oracle_dir = tmp_path / "perl"
    oracle_dir.mkdir()
    (oracle_dir / "testresults").mkdir()
    vars_file = oracle_dir / "vars.json"
    vars_file.write_text(json.dumps(fixture), encoding="utf-8")
    script = oracle_dir / "oracle.pl"
    script.write_text(PERL_QEMU_ORACLE, encoding="utf-8")
    repo_root = Path(__file__).resolve().parents[1]
    perl = shutil.which("perl")
    assert perl is not None
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [
            perl,
            f"-I{repo_root}",
            f"-I{repo_root / 'external/os-autoinst-common/lib'}",
            str(script),
            str(vars_file),
            str(oracle_dir),
        ],
        cwd=repo_root,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    expected = result.stdout.split("\0")
    assert captured == expected
    assert captured[0] == qemu_bin


def test_start_qemu_defaults_follow_bmwqemu(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    default_disks = QemuBackend({"ARCH": "x86_64"})
    default_disks._prepare_settings()
    assert default_disks.variables["NUMDISKS"] == 1

    raid = QemuBackend({"ARCH": "x86_64", "RAIDLEVEL": 5})
    raid._prepare_settings()
    assert raid.variables["NUMDISKS"] == 4

    disabled = QemuBackend({"ARCH": "x86_64", "VIRTIO_CONSOLE": 0})
    disabled._prepare_settings()
    assert disabled.variables["VIRTIO_CONSOLE"] == 0

    enabled = QemuBackend({"ARCH": "x86_64", "VIRTIO_CONSOLE": 1})
    enabled._prepare_settings()
    assert enabled.variables["VIRTIO_CONSOLE"] == 1


def test_zero_ram_omits_the_memory_option_like_perl():
    builder = QemuBuilder()
    QemuBackend({"QEMURAM": 0})._add_base_hardware(builder)
    assert "-m" not in builder.params


def test_ppc_floppy_is_not_gated_by_qemu_no_fdc_set():
    backend = QemuBackend({"ARCH": "ppc64le", "QEMU_NO_FDC_SET": 1})
    builder = QemuBuilder()
    backend._add_audio_and_fdc(builder, "ppc64le")
    assert builder.params[-2:] == ["-global", "isa-fdc.fdtypeA=none"]

    x86 = QemuBuilder()
    QemuBackend({"ARCH": "x86_64", "QEMU_NO_FDC_SET": 1})._add_audio_and_fdc(x86, "x86_64")
    assert "-global" not in x86.params


def test_qemu_append_follows_perl_splitting():
    builder = QemuBuilder()
    QemuBackend._apply_qemu_append(builder, "-nographic -vga none")
    assert builder.params == ["--nographic", "-vga", "none"]

    builder = QemuBuilder()
    QemuBackend._apply_qemu_append(builder, "version -M ? - -chartest")
    assert builder.params == ["-version", "-M", "?", "-", "-chartest"]

    builder = QemuBuilder()
    QemuBackend._apply_qemu_append(builder, "append console=ttyS0")
    assert builder.params == ["-append", "console=ttyS0"]

    builder = QemuBuilder()
    QemuBackend._apply_qemu_append(builder, "append root=/dev/sda append=2")
    assert builder.params == ["-append", "root=/dev/sda append=2"]

    builder = QemuBuilder()
    QemuBackend._apply_qemu_append(builder, "append")
    assert builder.params == ["-append"]

    builder = QemuBuilder()
    QemuBackend._apply_qemu_append(builder, "append  console=ttyS0")
    assert builder.params == ["-append", "console=ttyS0"]

    builder = QemuBuilder()
    QemuBackend._apply_qemu_append(builder, "device virtio-blk,logappend=on -smp 2")
    assert builder.params == ["-device", "virtio-blk,logappend=on", "-smp", "2"]

    builder = QemuBuilder()
    QemuBackend._apply_qemu_append(builder, "append root=/dev/sda quiet -device virtio-blk,logappend=on")
    assert builder.params == ["-append", "root=/dev/sda quiet", "-device", "virtio-blk,logappend=on"]


def test_start_qemu_variants(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: (0, "version 8.0"))

    # 1. Missing binaries
    b_no_img = QemuBackend()
    monkeypatch.setattr(qemu_setup, "find_qemu_img", lambda: None)
    monkeypatch.setattr(qemu_setup, "find_qemu_binary", lambda vars: "/usr/bin/qemu")
    with pytest.raises(RuntimeError, match="no kvm-img/qemu-img found"):
        b_no_img.start_qemu()

    b_no_bin = QemuBackend()
    monkeypatch.setattr(qemu_setup, "find_qemu_img", lambda: "/usr/bin/qemu-img")
    monkeypatch.setattr(qemu_setup, "find_qemu_binary", lambda vars: None)
    with pytest.raises(RuntimeError, match="no Qemu/KVM found"):
        b_no_bin.start_qemu()

    # 2. QEMU_ONLY_EXEC
    monkeypatch.setattr(qemu_setup, "find_qemu_binary", lambda vars: "/usr/bin/qemu")
    b_only_exec = QemuBackend({"QEMU_ONLY_EXEC": 1, "ARCH": "x86_64", "VIRTIO_CONSOLE": 0})
    monkeypatch.setattr(b_only_exec.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(b_only_exec.proc, "exec_qemu", lambda cmd: 10)
    b_only_exec.start_qemu()
    assert b_only_exec.qemupipe == 10
    assert b_only_exec.qmpsocket is None

    # 3. KEEPHDDS / SKIPTO
    b_keep = QemuBackend({"KEEPHDDS": 1, "QEMU_ONLY_EXEC": 1})
    state_loaded = []
    monkeypatch.setattr(b_keep.proc, "load_state", lambda: state_loaded.append(True))
    monkeypatch.setattr(b_keep.proc, "init_blockdev_images", lambda: None)
    monkeypatch.setattr(b_keep.proc, "exec_qemu", lambda cmd: 11)
    b_keep.start_qemu()
    assert state_loaded == [True]


def test_start_qemu_comprehensive_builder_wiring(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    dmi_dir = tmp_path / "dmidata" / "my_laptop"
    dmi_dir.mkdir(parents=True)
    bin_file = dmi_dir / "smbios_type_1.bin"
    bin_file.write_text("bin")

    ipxe = tmp_path / "ipxe.lkrn"
    ipxe.write_text("ipxe")

    variables = {
        "ARCH": "aarch64",
        "QEMU_NO_KVM": 0,
        "QEMURAM": "2048",
        "QEMUMACHINE": "virt",
        "QEMUCPU": "cortex-a57",
        "OFFLINE_SUT": 1,
        "QEMU_HUGE_PAGES_PATH": "/dev/hugepages",
        "QEMU_BALLOON_TARGET": 512,
        "QEMU_VIRTIO_RNG": 1,
        "QEMU_SMBIOS": "type=1,serial=123",
        "LAPTOP": "my_laptop",
        "NBF": "storage_disk",
        "WORKER_HOSTNAME": "localhost",
        "BOOTFROM": "c",
        "BOOT_MENU_TIMEOUT": "3000",
        "FIDO2": 1,
        "QEMU_VIRTIO_KEYBOARD": 1,
        "VNC": 2,
        "VNC_EXTRA_VARS": "password=on",
        "VNCKB": "en-us",
        "VIRTIO_CONSOLE": 1,
        "QEMU_APPEND": "-nographic -vga none",
        "DELAYED_START": 1,
        "NICTYPE": "tap",
        "OVS_DEBUG": 1,
        "MULTIPATH": 1,
    }

    backend = QemuBackend(variables)
    fake_qmp = FakeQmp()

    monkeypatch.setattr(backend, "_init_qemu_binaries", lambda: ("/usr/bin/qemu-system-aarch64", "/usr/bin/qemu-img"))
    backend.qemu_version = "8.2.0"
    monkeypatch.setattr(backend.proc, "init_blockdev_images", lambda: None)
    captured_cmd = []
    monkeypatch.setattr(backend.proc, "exec_qemu", lambda cmdline: captured_cmd.extend(cmdline) or 77)
    monkeypatch.setattr(backend.proc, "connect_qmp", lambda: fake_qmp)
    monkeypatch.setattr(qemu_module.osutils, "run", lambda *args: (0, ""))
    monkeypatch.setattr(qemu_cmdline.os, "access", lambda path, mode: True)
    monkeypatch.setattr(backend, "_dbus_call", lambda fn, *args: (0, "ovs info"))
    monkeypatch.setattr(qemu_module.Path, "parents", [None, None, tmp_path])
    monkeypatch.setattr(
        qemu_module,
        "check_laptop",
        lambda vars, topdir=None: None,
    )

    def fake_socket_gethostbyname(name):
        return "127.0.0.1"

    monkeypatch.setattr(socket, "gethostbyname", fake_socket_gethostbyname)

    registry = ConsoleRegistry({}, env={"OS_AUTOINST_IMPL_CONSOLE_SUT": "python"}, classes={"vnc-base": DummyConsole})
    backend.console_registry = registry

    backend.start_qemu()

    assert backend.qemupipe == 77
    assert option_values(captured_cmd, "-m") == ["2048"]
    assert option_values(captured_cmd, "-machine") == ["virt"]
    assert option_values(captured_cmd, "-cpu") == ["cortex-a57"]
    assert option_values(captured_cmd, "-net") == ["none"]
    assert option_values(captured_cmd, "-mem-path") == ["/dev/hugepages"]
    devices = option_values(captured_cmd, "-device")
    assert "virtio-balloon,deflate-on-oom=on" in devices
    assert "virtio-rng-pci,rng=rng0" in devices
    assert "canokey,file=canokey" in devices
    assert "virtio-keyboard" in devices
    assert "virtio-serial" in devices
    assert "type=1,serial=123" in option_values(captured_cmd, "-smbios")
    assert any(
        value.startswith("file=") and "dmidata/my_laptop" in value for value in option_values(captured_cmd, "-smbios")
    )
    assert option_values(captured_cmd, "-append") == ["dhcp && sanhook iscsi:127.0.0.1::3260:1:storage_disk"]
    assert len(option_values(captured_cmd, "-vnc")) == 1
    assert option_values(captured_cmd, "-vnc") == [":2,share=force-shared,password=on"]
    assert option_values(captured_cmd, "-k") == ["en-us"]
    append_index = captured_cmd.index("--nographic")
    assert captured_cmd[append_index : append_index + 3] == ["--nographic", "-vga", "none"]
    assert "-nographic" not in captured_cmd
    assert "-enable-kvm" in captured_cmd
    assert ("cont", None, False, None) not in fake_qmp.calls
