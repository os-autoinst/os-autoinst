# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, float-equality-comparison]

import pytest
from qemu_backend_helpers import no_sleep

from os_autoinst.backend import qemu as qemu_module
from os_autoinst.backend import qemu_migration, qemu_qmp
from os_autoinst.backend.qemu import QemuBackend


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


def test_cpu_stat(tmp_path):
    backend = QemuBackend()
    assert backend.cpu_stat() == []

    stat_file = tmp_path / "stat"
    data = ["0"] * 20
    data[13] = "150"
    data[14] = "250"
    stat_file.write_text(" ".join(data))

    backend.proc.process = type("Proc", (), {"pid": 12345})()
    assert backend.cpu_stat() == []

    backend.proc.process.pid = 99999
    original_path = qemu_qmp.Path

    def fake_path(p):
        if p == "/proc/99999/stat":
            return stat_file
        return original_path(p)

    qemu_qmp.Path = fake_path
    try:
        assert backend.cpu_stat() == ["150", "250"]
    finally:
        qemu_qmp.Path = original_path


def test_power(diagnostics):
    backend = QemuBackend()
    qmp = FakeQmpRouter()
    backend.qmpsocket = qmp

    backend.power({"action": "acpi"})
    assert qmp.calls[-1][0] == "system_powerdown"
    assert not backend.expected_shutdown

    backend.power({"action": "reset"})
    assert qmp.calls[-1][0] == "system_reset"

    disabled = []
    backend.disable_consoles = lambda: disabled.append(True)
    backend.power({"action": "off"})
    assert qmp.calls[-1][0] == "quit"
    assert backend.expected_shutdown is True
    assert disabled == [True]

    backend.power({"action": "unknown"})
    backend.power(None)


def test_eject_cd_and_disconnect_usb():
    backend = QemuBackend()
    qmp = FakeQmpRouter()
    backend.qmpsocket = qmp

    with pytest.raises(RuntimeError, match="'device' parameter is not supported anymore"):
        backend.eject_cd({"device": "old"})

    backend.eject_cd({"id": "cd1-device", "force": False})
    assert qmp.calls[-2] == ("eject", {"id": "cd1-device", "force": False}, False, None)
    assert qmp.calls[-1] == ("blockdev-remove-medium", {"id": "cd1-device"}, False, None)

    backend.eject_cd()
    assert qmp.calls[-2] == ("eject", {"id": "cd0-device", "force": True}, False, None)
    assert qmp.calls[-1] == ("blockdev-remove-medium", {"id": "cd0-device"}, False, None)

    backend.disconnect_usb({"id": "usb1"})
    assert qmp.calls[-1] == ("device_del", {"id": "usb1"}, False, None)

    backend.disconnect_usb()
    assert qmp.calls[-1] == ("device_del", {"id": "usbstick-device"}, False, None)


def test_freeze_vm_and_cont_vm_and_stop_cont():
    backend = QemuBackend()
    qmp = FakeQmpRouter({"stop": {"return": {}}, "cont": {"return": {}}})
    backend.qmpsocket = qmp
    backend.update_request_interval = 0.25

    backend.freeze_vm()
    assert qmp.calls[-1][0] == "stop"
    assert backend.update_request_interval == 1000.0
    assert backend._qemu_saved_request_interval == 0.25

    backend.freeze_vm()
    assert backend._qemu_saved_request_interval == 0.25

    backend.cont_vm()
    assert qmp.calls[-1][0] == "cont"
    assert backend.update_request_interval == 0.25
    assert backend._qemu_saved_request_interval is None

    backend.cont_vm()

    backend.stop()
    assert backend.update_request_interval == 1000.0
    backend.cont()
    assert backend.update_request_interval == 0.25


def test_switch_network():
    backend = QemuBackend()
    qmp = FakeQmpRouter()
    backend.qmpsocket = qmp

    backend.switch_network({"network_link_name": "qanet1", "network_enabled": False})
    assert qmp.calls[-1] == ("set_link", {"name": "qanet1", "up": False}, True, None)

    backend.switch_network()
    assert qmp.calls[-1] == ("set_link", {"name": "qanet0", "up": True}, True, None)


def test_balloon(monkeypatch):
    backend = QemuBackend({"QEMU_BALLOON_TARGET": 512, "QEMURAM": 1024, "QEMU_BALLOON_TIMEOUT": 2})
    balloon_states = [
        {"return": {"actual": 5000}},
        {"return": {"actual": 4000}},
        {"return": {"actual": 3000}},
    ]
    qmp = FakeQmpRouter({
        "balloon": {"return": {}},
        "query-balloon": lambda _args: balloon_states.pop(0) if balloon_states else {"return": {"actual": 2000}},
    })
    backend.qmpsocket = qmp
    monkeypatch.setattr(qemu_qmp, "_sleep", no_sleep)

    backend.inflate_balloon()
    assert any(call[0] == "balloon" and call[1] == {"value": 512 * 1048576} for call in qmp.calls)

    balloon_break = [
        {"return": {"actual": 1000}},
        {"return": {"actual": 2000}},
    ]
    qmp.responses["query-balloon"] = lambda _args: balloon_break.pop(0)
    backend.inflate_balloon()

    backend.deflate_balloon()
    assert any(call[0] == "balloon" and call[1] == {"value": 1024 * 1048576} for call in qmp.calls)

    backend_no_target = QemuBackend({})
    backend_no_target.qmpsocket = qmp
    backend_no_target.inflate_balloon()
    backend_no_target.deflate_balloon()


def test_migration_capabilities_and_wait(monkeypatch):
    backend = QemuBackend({"QEMU_MAX_MIGRATION_TIME": 10})
    qmp = FakeQmpRouter()
    backend.qmpsocket = qmp

    backend.set_migrate_capability("events", state=True)
    assert qmp.calls[-1] == (
        "migrate-set-capabilities",
        {"capabilities": [{"capability": "events", "state": True}]},
        True,
        None,
    )

    statuses = [
        {"return": {"status": "paused"}},
        {"return": {"status": "finish-migrate"}},
        {"return": {"status": "running"}},
    ]
    qmp.responses["query-status"] = lambda args: statuses.pop(0) if statuses else {"return": {"status": "running"}}
    monkeypatch.setattr(qemu_migration, "_sleep", no_sleep)
    backend._wait_while_status_is("paused|finish-migrate", 5, "timed out")

    qmp.responses["query-status"] = {"return": {"status": "paused"}}
    with pytest.raises(RuntimeError, match="timed out; QEMU status is paused"):
        backend._wait_while_status_is("paused", 1, "timed out")


def test_wait_for_migrate_paths(monkeypatch, diagnostics):
    backend = QemuBackend({"QEMU_MAX_MIGRATION_TIME": 100})
    monkeypatch.setattr(qemu_migration, "_sleep", no_sleep)

    # 1. Success path
    migrate_replies = [
        {"return": {"status": "active", "ram": {"total": 1000, "remaining": 500}}},
        {"return": {"status": "completed", "ram": {"total": 1000, "remaining": 0}}},
    ]
    status_replies = [{"return": {"status": "running"}}]
    qmp = FakeQmpRouter({
        "query-migrate": lambda args: migrate_replies.pop(0),
        "query-status": lambda args: status_replies.pop(0) if status_replies else {"return": {"status": "running"}},
    })
    backend.qmpsocket = qmp
    backend._wait_for_migrate()
    assert any("Migrating total bytes:" in diag for diag in diagnostics)

    # 2. Failed migration
    qmp_fail = FakeQmpRouter({"query-migrate": {"return": {"status": "failed", "ram": {}}}})
    backend.qmpsocket = qmp_fail
    with pytest.raises(RuntimeError, match="Migrate to file failed"):
        backend._wait_for_migrate()

    # 3. Timeout migration
    times = [0, 50]
    monkeypatch.setattr(qemu_migration, "_now", lambda: times.pop(0) if times else 100)
    backend.variables["QEMU_MAX_MIGRATION_TIME"] = 10
    qmp_timeout = FakeQmpRouter({"query-migrate": {"return": {"status": "active", "ram": {}}}})
    backend.qmpsocket = qmp_timeout
    with pytest.raises(RuntimeError, match="it has been running for more than"):
        backend._wait_for_migrate()


def test_open_file_and_send_fd_to_qemu(tmp_path):
    backend = QemuBackend()
    qmp = FakeQmpRouter()
    backend.qmpsocket = qmp

    target_file = tmp_path / "dump" / "file.dump"
    backend.open_file_and_send_fd_to_qemu(target_file, "dumpfd")
    assert target_file.exists()
    assert qmp.calls[-1][0] == "getfd"
    assert qmp.calls[-1][1] == {"fdname": "dumpfd"}
    assert isinstance(qmp.calls[-1][3], int)


def test_migrate_to_file_variants(tmp_path, monkeypatch):
    backend = QemuBackend()
    backend.qemu_version = "9.1.0"
    qmp = FakeQmpRouter({
        "query-migrate": {"return": {"status": "completed", "ram": {}}},
        "query-status": {"return": {"status": "running"}},
    })
    backend.qmpsocket = qmp
    monkeypatch.setattr(qemu_migration, "_sleep", no_sleep)

    # 1. multifd (QEMU >= 9.1)
    backend._migrate_to_file(filename=tmp_path / "dump1.bin", multifd_channels=4, max_bandwidth=1000)
    assert any(call[0] == "migrate" and "file:dumpfd" in call[1]["uri"] for call in qmp.calls)

    # 2. compress (legacy QEMU < 9.1)
    backend.qemu_version = "8.2.0"
    backend._migrate_to_file(
        filename=tmp_path / "dump2.bin", compress_level=6, compress_threads=4, migration_use_multifd=False
    )
    assert any(call[0] == "migrate" and "fd:dumpfd" in call[1]["uri"] for call in qmp.calls)

    # 3. compress level 0
    backend._migrate_to_file(filename=tmp_path / "dump3.bin", compress_level=0, migration_use_multifd=False)


def test_save_memory_dump(tmp_path, monkeypatch, warnings):
    monkeypatch.chdir(tmp_path)
    backend = QemuBackend({
        "QEMUCPUS": 4,
        "QEMU_MAX_BANDWIDTH": 5000000,
    })
    backend.qemu_version = "9.1.0"
    qmp = FakeQmpRouter({
        "query-status": {"return": {"status": "running"}},
        "query-migrate": {"return": {"status": "completed", "ram": {}}},
    })
    backend.qmpsocket = qmp
    monkeypatch.setattr(qemu_migration, "_sleep", no_sleep)

    runs = []
    monkeypatch.setattr(qemu_module.osutils, "runcmd", lambda *args: runs.append(args) or 0)
    monkeypatch.setattr(qemu_qmp.shutil, "which", lambda cmd: "/usr/bin/xz")

    # 1. xz compression with running VM
    backend.save_memory_dump({"filename": "testdump"})
    assert (tmp_path / "ulogs" / "testdump-vm-memory-dump").exists()
    assert any("xz" in cmd[0] for cmd in runs)
    assert ("cont", None, False, None) in qmp.calls

    # 2. fallback to bzip2 when xz missing
    monkeypatch.setattr(qemu_qmp.shutil, "which", lambda cmd: None)
    backend.variables["QEMU_DUMP_COMPRESS_METHOD"] = "xz"
    paused_statuses = [{"return": {"status": "paused"}}, {"return": {"status": "running"}}]
    qmp.responses["query-status"] = lambda _args: (
        paused_statuses.pop(0) if paused_statuses else {"return": {"status": "running"}}
    )
    backend.save_memory_dump({"filename": "testdump2"})
    assert any("bzip2" in cmd[0] for cmd in runs)
    assert any("falling back to bzip2" in w[0] for w in warnings)

    # 3. direct bzip2
    backend.variables["QEMU_DUMP_COMPRESS_METHOD"] = "bzip2"
    backend.save_memory_dump({"filename": "testdump3"})

    # 4. no compression method
    backend.variables["QEMU_DUMP_COMPRESS_METHOD"] = ""
    backend.save_memory_dump({"filename": "testdump4"})
