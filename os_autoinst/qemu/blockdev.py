# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Block device model mirroring OpenQA/Qemu/BlockDev.pm and BlockDevConf.pm."""

from __future__ import annotations

import re
import weakref
from typing import TYPE_CHECKING

from os_autoinst.qemu.drive import DriveDevice, DrivePath
from os_autoinst.qemu.mutparams import MutParams
from os_autoinst.qemu.pflash import PFlashDevice
from os_autoinst.qemu.snapshot import Snapshot

if TYPE_CHECKING:
    from os_autoinst.qemu.controller import ControllerConf
    from os_autoinst.qemu.snapshot import SnapshotConf

FILE_POSTFIX = "-file"
OVERLAY_POSTFIX = "-overlay"


class BlockDev(MutParams):
    """One layer in a QEMU block device chain."""

    def __init__(self) -> None:
        """Create an empty block device layer."""
        self.driver = "qcow2"
        self.file: str | None = None
        self.backing_file: BlockDev | None = None
        self.node_name_value: str | None = None
        self.size: object = None
        self.needs_creating = False
        self.implicit = False
        self.snapshot = Snapshot()
        self._overlay: weakref.ReferenceType[BlockDev] | None = None

    @property
    def node_name(self) -> str | None:
        """The QEMU node name of this layer."""
        return self.node_name_value

    @node_name.setter
    def node_name(self, value: str) -> None:
        self.node_name_value = value

    @property
    def overlay(self) -> BlockDev | None:
        """The layer written on top of this one, if alive."""
        return self._overlay() if self._overlay is not None else None

    @overlay.setter
    def overlay(self, value: BlockDev | None) -> None:
        self._overlay = weakref.ref(value) if value is not None else None

    def configure(self, node_name: str, file_name: str, size: object) -> BlockDev:
        """Set this layer's node name, file and size and return it."""
        self.node_name = node_name
        self.file = file_name
        self.size = size
        return self

    def gen_cmdline(self) -> list[str]:
        """Return the two -blockdev arguments for this layer."""
        return [
            "-blockdev",
            ",".join([
                "driver=file",
                f"node-name={self.node_name}{FILE_POSTFIX}",
                f"filename={self.file}",
                "cache.no-flush=on",
            ]),
            "-blockdev",
            ",".join([
                f"driver={self.driver}",
                f"node-name={self.node_name}",
                f"file={self.node_name}{FILE_POSTFIX}",
                "cache.no-flush=on",
                "discard=unmap",
            ]),
        ]

    def gen_qemu_img_cmdlines(self) -> list[list[str]]:
        """Return qemu-img create commands for this layer and its backing chain."""
        command_lines = self.backing_file.gen_qemu_img_cmdlines() if self.backing_file is not None else []
        if not self.needs_creating:
            return command_lines
        params = ["create", "-f", self.driver]
        if self.backing_file is not None:
            params.extend(["-F", self.backing_file.driver, "-b", str(self.backing_file.file)])
        params.extend([str(self.file), str(self.size)])
        return [*command_lines, params]

    def gen_unlink_list(self) -> list[str]:
        """Return this layer's file when it is about to be recreated."""
        if not self.needs_creating:
            return []
        return [str(self.file)]

    def to_map(self) -> dict[str, object]:
        """Serialise this layer."""
        return {
            "driver": self.driver,
            "file": self.file,
            "node_name": self.node_name,
            "size": self.size,
            "needs_creating": self.needs_creating,
            "implicit": self.implicit,
            "snapshot": self.snapshot.sequence,
        }

    def from_map(self, drives: list[dict[str, object]], snap_conf: SnapshotConf) -> BlockDev:
        """Load a chain from a list of serialised layers, active layer first."""
        this, *rest = drives
        if rest:
            self.backing_file = BlockDev().from_map(rest, snap_conf)
        self.driver = this["driver"]
        self.file = this["file"]
        self.node_name = this["node_name"]
        self.size = this["size"]
        self.needs_creating = this["needs_creating"]
        self.implicit = this["implicit"]
        self.snapshot = snap_conf.get_snapshot(this["snapshot"])
        return self

    def deduce_driver(self) -> BlockDev:
        """Set the driver from the file extension."""
        match = re.search(r"\.(qcow2|vmdk)", str(self.file))
        self.driver = match.group(1) if match else "raw"
        return self

    def has_state(self) -> bool:
        """Return whether this layer has a file."""
        return self.file is not None


class BlockDevConf(MutParams):
    """Collection of block device chains and drive devices."""

    def __init__(self) -> None:
        """Create an empty block device configuration."""
        self.basedir = "raid"
        self.drives: list[DriveDevice] = []

    def add_existing_base(self, drive_id: str, file_name: str | None, size: object) -> BlockDev:  # ruff: ignore[no-self-use]
        """Add an existing base image at the bottom of a chain."""
        return BlockDev().configure(drive_id, file_name or drive_id, size)

    def add_new_base(self, drive_id: str, file_name: str | None, size: object) -> BlockDev:
        """Add a base image that qemu-img will create."""
        base = self.add_existing_base(drive_id, f"{self.basedir}/{file_name or drive_id}", size)
        base.needs_creating = True
        return base

    def add_existing_overlay(self, overlay_id: str, backing_file: BlockDev) -> BlockDev:
        """Add an existing overlay on top of a backing file."""
        overlay = BlockDev()
        overlay.node_name = overlay_id
        overlay.backing_file = backing_file
        overlay.file = f"{self.basedir}/{overlay_id}"
        overlay.size = backing_file.size
        backing_file.overlay = overlay
        return overlay

    def add_new_overlay(self, overlay_id: str, backing_file: BlockDev) -> BlockDev:
        """Add an overlay that qemu-img will create."""
        overlay = self.add_existing_overlay(overlay_id, backing_file)
        overlay.needs_creating = True
        return overlay

    def push_new_drive_dev(
        self,
        drive_id: str,
        drive: BlockDev,
        model: str,
        num_queues: int | None = None,
        sector_size: int | None = None,
    ) -> DriveDevice:
        """Add a drive device for an existing block device chain."""
        if model == "pflash":
            msg = "PFlash drives are not supported by DriveDevice, use PFlashDevice"
            raise ValueError(msg)
        device = DriveDevice(drive, model, drive_id)
        device.num_queues = num_queues
        device.sector_size = sector_size
        self.drives.append(device)
        return device

    def add_new_drive(
        self,
        drive_id: str,
        model: str,
        size: object,
        num_queues: int | None = None,
        sector_size: int | None = None,
    ) -> DriveDevice:
        """Create a new drive device and qcow2 image."""
        base = self.add_new_base(drive_id, drive_id, size)
        return self.push_new_drive_dev(drive_id, base, model, num_queues, sector_size)

    def add_existing_drive(  # ruff: ignore[too-many-arguments]
        self,
        drive_id: str,
        file_name: str,
        model: str,
        size: object,
        *,
        num_queues: int | None = None,
        sector_size: int | None = None,
    ) -> DriveDevice:
        """Create a drive device with an existing image as backing store."""
        base = self.add_existing_base(drive_id, file_name, size)
        base.implicit = True
        base.deduce_driver()
        overlay = self.add_new_overlay(f"{drive_id}{OVERLAY_POSTFIX}0", base)
        return self.push_new_drive_dev(drive_id, overlay, model, num_queues, sector_size)

    def add_iso_drive(self, drive_id: str, file_name: str, model: str, size: object) -> DriveDevice:
        """Add an ISO or USB drive with a raw backing image."""
        base = self.add_existing_base(drive_id, file_name, size)
        base.implicit = True
        base.driver = "raw"
        overlay = self.add_new_overlay(f"{drive_id}{OVERLAY_POSTFIX}0", base)
        return self.push_new_drive_dev(drive_id, overlay, model)

    def add_pflash_drive(self, drive_id: str, file_name: str, size: object) -> PFlashDevice:
        """Add a pflash firmware drive."""
        base = self.add_existing_base(drive_id, file_name, size)
        base.implicit = True
        base.deduce_driver()
        overlay = self.add_new_overlay(f"{drive_id}{OVERLAY_POSTFIX}0", base)
        pflash = PFlashDevice()
        pflash.id = drive_id
        pflash.drive = overlay
        self.drives.append(pflash)
        return pflash

    def add_path_to_drive(self, path_id: str, drive: DriveDevice, controller: object) -> DrivePath:  # ruff: ignore[no-self-use]
        """Connect a drive to a controller through one path."""
        path = DrivePath(path_id, controller)
        drive.paths.append(path)
        return path

    def add_snapshot_to_drive(self, drive: DriveDevice, snapshot: Snapshot) -> BlockDev:
        """Add a snapshot overlay to a drive's chain."""
        overlay_id = f"{drive.id}{OVERLAY_POSTFIX}{drive.new_overlay_id()}"
        overlay = self.add_existing_overlay(overlay_id, drive.drive)
        overlay.snapshot = snapshot
        drive.drive = overlay
        return overlay

    def revert_to_snapshot(self, drive: DriveDevice, snapshot: Snapshot) -> list[str]:  # ruff: ignore[no-self-use]
        """Revert a drive to a snapshot and return overlays to delete."""
        deleted: list[str] = []
        current = drive.drive
        while current is not None and not current.snapshot.equals(snapshot):
            deleted.append(str(current.file))
            current = current.backing_file
            drive.drive = current
        if current is None:
            msg = f"Block dev chain for {drive.id} does not contain snapshot {snapshot.name}"
            raise ValueError(msg)
        if current.backing_file is None:
            msg = f"The last block device in {drive.id}'s block device chain is a snapshot"
            raise ValueError(msg)
        current.overlay = None
        current.needs_creating = True
        return deleted

    def for_each_drive(self, callback: object) -> BlockDevConf:
        """Call a callback for every drive device."""
        for drive in self.drives:
            callback(drive)
        return self

    def mark_all_created(self) -> None:
        """Clear the needs-creating flag on every overlay."""

        def mark(device: DriveDevice) -> None:
            device.for_each_overlay(lambda overlay: setattr(overlay, "needs_creating", False))

        self.for_each_drive(mark)

    def gen_cmdline(self) -> list[str]:
        """Return command line arguments for every drive."""
        result: list[str] = []
        for drive in self.drives:
            result.extend(drive.gen_cmdline())
        return result

    def gen_qemu_img_cmdlines(self) -> list[list[str]]:
        """Return qemu-img commands for every drive that needs creating."""
        result: list[list[str]] = []
        for drive in self.drives:
            result.extend(drive.gen_qemu_img_cmdlines())
        return result

    def gen_qemu_img_convert(
        self,
        filter_pattern: str,
        img_dir: str,
        name: str,
        *,
        compress: bool,
    ) -> list[list[str]]:
        """Return export commands for drives whose id matches a pattern."""
        return [
            drive.gen_qemu_img_convert(img_dir, name, compress=compress)
            for drive in self.drives
            if re.search(filter_pattern, str(drive.id))
        ]

    def gen_unlink_list(self) -> list[str]:
        """Return all files that must be removed before recreation."""
        result: list[str] = []
        for drive in self.drives:
            result.extend(drive.gen_unlink_list())
        return result

    def to_map(self) -> dict[str, object]:
        """Serialise every drive."""
        return {"basedir": self.basedir, "drives": [drive.to_map() for drive in self.drives]}

    def from_map(
        self,
        state_map: dict[str, object],
        controller_conf: ControllerConf,
        snapshot_conf: SnapshotConf,
    ) -> BlockDevConf:
        """Load drives from serialised state."""
        drives: list[DriveDevice] = []
        for entry in state_map["drives"]:
            device: DriveDevice = PFlashDevice() if entry["model"] == "pflash" else DriveDevice()
            drives.append(device.from_map(entry, controller_conf, snapshot_conf))
        self.basedir = state_map["basedir"]
        self.drives = drives
        return self

    def has_state(self) -> bool:
        """Return whether any drive exists."""
        return bool(self.drives)
