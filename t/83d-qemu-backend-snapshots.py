# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, float-equality-comparison]
from types import SimpleNamespace

import pytest
from qemu_backend_helpers import no_sleep

from os_autoinst.backend import qemu as qemu_module
from os_autoinst.backend import qemu_migration, qemu_snapshot
from os_autoinst.backend.qemu import QemuBackend
from os_autoinst.console.base import Console
from os_autoinst.console.registry import ConsoleRegistry


class DummyConsole(Console):
    def activate(self):
        return None

    def screen(self):
        return None


class FakeQmpRouter:
    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []

    def qmp_cmd(self, command: str, arguments=None, *, fatal=False, send_fd=None):
        self.calls.append((command, arguments, fatal, send_fd))
        if command in self.responses:
            val = self.responses[command]
            if callable(val):
                return val(arguments)
            return val
        return {"return": {}}

    def close(self):
        pass


@pytest.fixture
def diagnostics(monkeypatch):
    collected = []
    monkeypatch.setattr(qemu_module.log, "diag", collected.append)
    return collected


def test_save_storage_success_and_timeout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    backend = QemuBackend({"NAME": "testjob", "SAVE_STORAGE_TIMEOUT": 5})
    commands = []
    monkeypatch.setattr(qemu_module.osutils, "runcmd", lambda *args: commands.append(args) or 0)
    monkeypatch.setattr(qemu_snapshot, "_sleep", no_sleep)

    job_replies = [[{"id": "job1"}], []]
    qmp = FakeQmpRouter({
        "query-status": {"return": {"status": "running"}},
        "query-jobs": lambda _args: {"return": job_replies.pop(0) if job_replies else []},
        "query-balloon": {"return": {"actual": 1000}},
    })
    backend.qmpsocket = qmp

    drive1 = SimpleNamespace(
        id="drive0",
        drive=SimpleNamespace(size="10G", node_name="hd0"),
    )
    drive_cd = SimpleNamespace(
        id="cdrom",
        drive=SimpleNamespace(size="1G", node_name="cd0-overlay"),
    )
    backend.proc.blockdev_conf.for_each_drive = lambda fn: [fn(drive_cd), fn(drive1)]

    backend.save_storage({"filename": "snap1"})

    assert any("qemu-img" in cmd[0] for cmd in commands)
    assert any(call[0] == "blockdev-add" for call in qmp.calls)
    assert any(call[0] == "blockdev-backup" for call in qmp.calls)

    # Test not running
    qmp.responses["query-status"] = {"return": {"status": "paused"}}
    backend.save_storage({"filename": "snap_paused"})

    # Test timeout
    qmp_timeout = FakeQmpRouter({
        "query-status": {"return": {"status": "paused"}},
        "query-jobs": {"return": [{"id": "infinite-job"}]},
    })
    backend.qmpsocket = qmp_timeout
    backend.proc.blockdev_conf.for_each_drive = lambda fn: [fn(drive1)]
    backend.variables["SAVE_STORAGE_TIMEOUT"] = 1
    with pytest.raises(RuntimeError, match="exceeded the timeout"):
        backend.save_storage({"filename": "snap2"})


def test_save_snapshot_and_fallback(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    backend = QemuBackend()
    monkeypatch.setattr(qemu_migration, "_sleep", no_sleep)

    snapshot_sync_calls = []

    def fake_snapshot_sync(args):
        snapshot_sync_calls.append(dict(args))
        if "node-name" in args and args["node-name"] == "pflash-node":
            return {"error": {"desc": "Device not found"}}
        return {"return": {}}

    qmp = FakeQmpRouter({
        "query-status": {"return": {"status": "running"}},
        "blockdev-snapshot-sync": fake_snapshot_sync,
        "query-migrate": {"return": {"status": "completed", "ram": {}}},
        "query-balloon": {"return": {"actual": 1000}},
    })
    backend.qmpsocket = qmp

    overlay_normal = SimpleNamespace(
        backing_file=SimpleNamespace(node_name="hd0"),
        node_name="hd0-snap",
        file="hd0-snap.qcow2",
        driver="qcow2",
    )
    overlay_pflash = SimpleNamespace(
        backing_file=SimpleNamespace(node_name="pflash-node"),
        node_name="pflash-snap",
        file="pflash-snap.qcow2",
        driver="qcow2",
    )

    drives = ["drive0", "drive1"]
    overlays = [overlay_normal, overlay_pflash]
    backend.proc.blockdev_conf.for_each_drive = lambda fn: [fn(d) for d in drives]
    backend.proc.blockdev_conf.add_snapshot_to_drive = lambda d, s: overlays.pop(0) if overlays else overlay_normal

    console_snaps = []
    backend.save_console_snapshots = console_snaps.append

    backend.save_snapshot({"name": "snap1"})

    assert console_snaps == ["snap1"]
    assert any("device" in call and call["device"] == "pflash-node" for call in snapshot_sync_calls)
    assert any(call[0] == "migrate" for call in qmp.calls)

    # Test not running
    paused_statuses = [{"return": {"status": "paused"}}, {"return": {"status": "running"}}]
    qmp.responses["query-status"] = lambda _args: (
        paused_statuses.pop(0) if paused_statuses else {"return": {"status": "running"}}
    )
    backend.save_snapshot({"name": "snap2"})


def test_load_snapshot_variants(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(qemu_migration, "_sleep", no_sleep)

    # 1. Multifd (QEMU 9.1+)
    backend_multi = QemuBackend()
    backend_multi.qemu_version = "9.1.0"
    qmp_multi = FakeQmpRouter({
        "query-status": {"return": {"status": "running"}},
        "query-balloon": {"return": {"actual": 1000}},
    })
    backend_multi.qmpsocket = qmp_multi
    backend_multi.proc.exec_qemu = lambda params=None: 66
    backend_multi.proc.connect_qmp = lambda: qmp_multi
    backend_multi.proc.revert_to_snapshot = lambda name: SimpleNamespace(name="snap_multi")
    backend_multi.open_file_and_send_fd_to_qemu = lambda path, fdname: None
    disabled = []
    backend_multi.disable_consoles = lambda: disabled.append(True)
    reenabled = []
    backend_multi.reenable_consoles = lambda: reenabled.append(True)
    loaded_snaps = []
    backend_multi.load_console_snapshots = loaded_snaps.append

    backend_multi.load_snapshot({"name": "snap_multi"})

    assert disabled == [True]
    assert reenabled == [True]
    assert loaded_snaps == ["snap_multi"]
    assert any(call[0] == "migrate-incoming" and call[1] == {"uri": "file:dumpfd"} for call in qmp_multi.calls)

    # 1b. Multifd without mapped-ram (QEMU < 9.0)
    backend_multi_old = QemuBackend()
    backend_multi_old.qemu_version = "8.9.0"
    qmp_multi_old = FakeQmpRouter({"query-status": {"return": {"status": "paused"}}})
    backend_multi_old.qmpsocket = qmp_multi_old
    backend_multi_old.proc.exec_qemu = lambda params=None: 68
    backend_multi_old.proc.connect_qmp = lambda: qmp_multi_old
    backend_multi_old.proc.revert_to_snapshot = lambda name: SimpleNamespace(name="snap_multi_old")
    backend_multi_old.open_file_and_send_fd_to_qemu = lambda path, fdname: None
    backend_multi_old.console_registry = ConsoleRegistry(
        {"sut": {"class": "vnc-base", "args": {}}},
        env={"OS_AUTOINST_IMPL_CONSOLE_SUT": "python"},
        classes={"vnc-base": DummyConsole},
    )
    backend_multi_old.load_snapshot({"name": "snap_multi_old"})

    # 2. Legacy compress (QEMU 8.2)
    backend_legacy = QemuBackend()
    backend_legacy.qemu_version = "8.2.0"
    qmp_legacy = FakeQmpRouter({
        "query-status": {"return": {"status": "paused"}},
        "query-balloon": {"return": {"actual": 1000}},
    })
    backend_legacy.qmpsocket = qmp_legacy
    backend_legacy.proc.exec_qemu = lambda params=None: 67
    backend_legacy.proc.connect_qmp = lambda: qmp_legacy
    backend_legacy.proc.revert_to_snapshot = lambda name: SimpleNamespace(name="snap_legacy")
    backend_legacy.load_snapshot({"name": "snap_legacy"})

    assert any("exec:cat" in call[1].get("uri", "") for call in qmp_legacy.calls if call[0] == "migrate-incoming")


def test_do_extract_assets(tmp_path):
    backend = QemuBackend()
    backend.proc.has_state = lambda: False
    state_loaded = []
    backend.proc.load_state = lambda: state_loaded.append(True)

    backend.proc.export_blockdev_images = lambda pattern, img_dir, name, compress: 1

    backend.do_extract_assets({"name": "asset1", "dir": str(tmp_path / "out"), "hdd_num": 1})
    assert state_loaded == [True]
    assert (tmp_path / "out").is_dir()

    backend.proc.has_state = lambda: True
    backend.do_extract_assets({"name": "asset_pflash", "dir": str(tmp_path / "out"), "pflash_vars": True})

    backend.proc.export_blockdev_images = lambda pattern, img_dir, name, compress: 0
    with pytest.raises(RuntimeError, match="Expected one drive to be exported"):
        backend.do_extract_assets({"name": "asset_fail", "dir": str(tmp_path / "out")})


def test_tap_vlans_are_released_unless_stop_only_qemu():
    backend = QemuBackend({"NICTYPE": "tap"})
    calls = []
    backend._dbus_call = lambda fn, *args: calls.append((fn, args))
    backend.allocated_networks = 1
    backend.allocated_tap_devices = ["tap0"]
    backend.allocated_vlan_tags = ["0"]

    backend.stop_only_qemu = True
    backend._release_tap_networks()
    assert calls == []
    assert backend.allocated_networks == 1

    backend.stop_only_qemu = False
    backend._release_tap_networks()
    assert calls == [("unset_vlan", ("tap0", "0"))]
    assert backend.allocated_networks == 0

    backend.allocated_networks = 1
    backend.allocated_tap_devices = ["tap0"]
    backend.allocated_vlan_tags = ["0"]

    def failing_dbus(_fn, *_args):
        raise RuntimeError("Open vSwitch unavailable")

    backend._dbus_call = failing_dbus
    backend._release_tap_networks()
    assert backend.allocated_networks == 0

    backend.allocated_networks = 1
    backend.allocated_tap_devices = ["tap0"]
    backend.allocated_vlan_tags = ["0"]

    def missing_busctl(_fn, *_args):
        raise FileNotFoundError(2, "No such file or directory", "busctl")

    backend._dbus_call = missing_busctl
    backend._release_tap_networks()
    assert backend.allocated_networks == 0


def test_close_pipes():
    backend = QemuBackend()
    backend.started = True
    stopped = []
    backend.do_stop_vm = lambda: stopped.append(True)

    backend.qemupipe = 999
    backend.select_read.add(999, "pipe")
    backend.select_write.add(999, "pipe")

    fake_qmp = SimpleNamespace(closed=False)

    def fake_close():
        fake_qmp.closed = True

    fake_qmp.close = fake_close
    backend.qmpsocket = fake_qmp

    backend.close_pipes()
    assert stopped == [True]
    assert backend.qemupipe is None
    assert fake_qmp.closed is True
    assert backend.qmpsocket is None

    backend.started = False
    backend.close_pipes()
