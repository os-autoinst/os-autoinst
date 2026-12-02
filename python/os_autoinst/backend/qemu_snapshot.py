# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Snapshots, storage backups and asset extraction for the QEMU backend."""

from __future__ import annotations

import contextlib
import re
import time
from pathlib import Path

from os_autoinst import log, osutils
from os_autoinst.backend.errors import LegacyConsoleError
from os_autoinst.backend.qemu_params import VM_SNAPSHOTS_DIR, create_virtio_console_fifos, version_key

_sleep = time.sleep


class SnapshotMixin:
    """Save and restore VM state and drive images."""

    def save_storage(self, args: dict[str, object] | None = None) -> None:
        """Save storage devices to assets_public."""
        arguments = args or {}
        fname = str(arguments.get("filename") or "")
        rsp = self.handle_qmp_command({"execute": "query-status"}, fatal=True) or {}
        ret = rsp.get("return") if isinstance(rsp.get("return"), dict) else {}
        current_status = str(ret.get("status") or "")
        log.diag(f"Saving storage devices (current VM state is {current_status})")
        was_running = current_status == "running"
        if was_running:
            self.inflate_balloon()
            self.freeze_vm()

        Path("assets_public").mkdir(parents=True, exist_ok=True)
        name = self.variables.get("NAME")

        def backup_drive(drive: object) -> None:
            drive_obj = getattr(drive, "drive", None)
            size = getattr(drive_obj, "size", None)
            node = str(getattr(drive_obj, "node_name", "") or "")
            if re.search(r"cd[0-9]-overlay", node) or not name:
                return
            drive_id = getattr(drive, "id", node)
            backup_id = f"{drive_id}-backup-{fname}"
            my_node = f"{node}-{fname}"
            bck_file = f"assets_public/{my_node}-{name}.qcow2"
            osutils.runcmd("qemu-img", "create", "-f", "qcow2", bck_file, str(size))
            self.handle_qmp_command(
                {
                    "execute": "blockdev-add",
                    "arguments": {
                        "driver": "qcow2",
                        "node-name": my_node,
                        "file": {"driver": "file", "filename": bck_file},
                    },
                },
                fatal=True,
            )
            self.handle_qmp_command(
                {
                    "execute": "blockdev-backup",
                    "arguments": {"device": node, "target": my_node, "sync": "full", "job-id": backup_id},
                },
                fatal=True,
            )
            timeout = int(self.variables.get("SAVE_STORAGE_TIMEOUT") or 900)
            while timeout > 0:
                jobs_rsp = self.handle_qmp_command({"execute": "query-jobs"}, fatal=True) or {}
                jobs = jobs_rsp.get("return")
                if not jobs:
                    break
                _sleep(1)
                timeout -= 1
            if timeout == 0:
                msg = f"Saving volume {node} exceeded the timeout"
                raise RuntimeError(msg)

        self.proc.blockdev_conf.for_each_drive(backup_drive)
        log.diag("Saving storage complete")
        if was_running:
            self.cont_vm()
            self.deflate_balloon()

    def save_snapshot(self, args: dict[str, object]) -> None:
        """Create a VM snapshot including block devices and migration state."""
        vmname = str(args.get("name") or "")
        rsp = self.handle_qmp_command({"execute": "query-status"}, fatal=True) or {}
        ret = rsp.get("return") if isinstance(rsp.get("return"), dict) else {}
        current_status = str(ret.get("status") or "")
        log.diag(f"Saving snapshot (Current VM state is {current_status})")
        was_running = current_status == "running"
        if was_running:
            self.inflate_balloon()
            self.freeze_vm()

        self.save_console_snapshots(vmname)
        snapshot = self.proc.snapshot_conf.add_snapshot(vmname)

        def snapshot_drive(drive: object) -> None:
            overlay = self.proc.blockdev_conf.add_snapshot_to_drive(drive, snapshot)
            req = {
                "execute": "blockdev-snapshot-sync",
                "arguments": {
                    "node-name": overlay.backing_file.node_name,
                    "snapshot-node-name": overlay.node_name,
                    "snapshot-file": overlay.file,
                    "format": overlay.driver,
                },
            }
            res = self.handle_qmp_command(req) or {}
            if res.get("error"):
                arguments = req.get("arguments", {})
                arguments.pop("node-name", None)
                arguments["device"] = overlay.backing_file.node_name
                self.handle_qmp_command(req)

        self.proc.blockdev_conf.for_each_drive(snapshot_drive)
        snapshot_dir = Path(VM_SNAPSHOTS_DIR)
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        self._migrate_to_file(
            filename=snapshot_dir / snapshot.name,
            compress_level=int(self.variables.get("QEMU_COMPRESS_LEVEL") or 6),
            compress_threads=int(self.variables.get("QEMU_COMPRESS_THREADS") or self.variables.get("QEMUCPUS") or 2),
            multifd_channels=int(self.variables.get("QEMU_MULTIFD_CHANNELS") or 2),
            migration_use_multifd=version_key(self.qemu_version) >= version_key("9.1"),
            max_bandwidth=int(self.variables["QEMU_MAX_BANDWIDTH"]) if "QEMU_MAX_BANDWIDTH" in self.variables else None,
        )
        log.diag("Snapshot complete")
        if was_running:
            self.cont_vm()
            self.deflate_balloon()

    def load_snapshot(self, args: dict[str, object]) -> None:
        """Restore a previously saved snapshot."""
        vmname = str(args.get("name") or "")
        migration_use_multifd = version_key(self.qemu_version) >= version_key("9.1")
        fdname = "dumpfd"

        rsp = self.handle_qmp_command({"execute": "query-status"}, fatal=True) or {}
        ret = rsp.get("return") if isinstance(rsp.get("return"), dict) else {}
        current_status = str(ret.get("status") or "")
        log.diag(f"Loading snapshot (Current VM state is {current_status})")
        was_running = current_status == "running"
        if was_running:
            self.freeze_vm()

        self.disable_consoles()
        self.stop_only_qemu = True
        self.close_pipes()
        self.stop_only_qemu = False

        snapshot = self.proc.revert_to_snapshot(vmname)
        create_virtio_console_fifos(self.variables)
        qemu_pipe = self.proc.exec_qemu()
        self.qemupipe = qemu_pipe
        self.qmpsocket = self.proc.connect_qmp()
        self.handle_qmp_command({"execute": "qmp_capabilities"})
        self.select_read.add(qemu_pipe, "qemu::load_snapshot::qemu_pipe")
        self.select_write.add(qemu_pipe, "qemu::load_snapshot::qemu_pipe")

        self.set_migrate_capability("events", state=True)

        snapshot_path = f"{VM_SNAPSHOTS_DIR}/{snapshot.name}"
        if migration_use_multifd:
            self.set_migrate_capability("multifd", state=True)
            self.set_migrate_capability("mapped-ram", state=True)
            self.open_file_and_send_fd_to_qemu(snapshot_path, fdname)
            self.handle_qmp_command({"execute": "migrate-incoming", "arguments": {"uri": f"file:{fdname}"}}, fatal=True)
        else:
            self.set_migrate_capability("compress", state=True)
            self.handle_qmp_command(
                {"execute": "migrate-incoming", "arguments": {"uri": f"exec:cat {snapshot_path}"}}, fatal=True
            )

        self.load_console_snapshots(vmname)
        self._wait_while_status_is("migrate", 300, "Timed out while loading snapshot")
        self.reenable_consoles()
        if "sut" in self.console_registry.names():
            with contextlib.suppress(LegacyConsoleError):
                self.select_console({"testapi_console": "sut"})
        log.diag("Restored snapshot")
        self.cont_vm()
        self.deflate_balloon()

    def do_extract_assets(self, args: dict[str, object]) -> None:
        """Extract block device or pflash images to a directory."""
        name = str(args.get("name") or "")
        img_dir = str(args.get("dir") or "")
        hdd_num = int(args.get("hdd_num") or 0) - 1
        pattern = "^pflash-vars$" if args.get("pflash_vars") else f"^hd{hdd_num}$"
        if not self.proc.has_state():
            self.proc.load_state()
        Path(img_dir).mkdir(parents=True, exist_ok=True)
        log.fctinfo(f"Extracting {pattern}")
        compress = bool(self.variables.get("QEMU_COMPRESS_QCOW2", 1))
        res = self.proc.export_blockdev_images(pattern, img_dir, name, compress=compress)
        if res != 1:
            msg = f"Expected one drive to be exported, not {res}"
            raise RuntimeError(msg)
