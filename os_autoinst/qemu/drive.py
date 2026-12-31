# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Drive device model mirroring OpenQA/Qemu/DriveDevice.pm and DrivePath.pm."""

from __future__ import annotations

from typing import TYPE_CHECKING

from os_autoinst.qemu.mutparams import MutParams

if TYPE_CHECKING:
    from os_autoinst.qemu.blockdev import BlockDev
    from os_autoinst.qemu.controller import ControllerConf, DriveController
    from os_autoinst.qemu.snapshot import SnapshotConf

DEVICE_POSTFIX = "-device"
QEMU_IMAGE_FORMAT = "qcow2"


class DrivePath(MutParams):
    """One connection from a drive device to a controller."""

    def __init__(self, path_id: str | None = None, controller: DriveController | None = None) -> None:
        """Create a drive path."""
        self.id = path_id
        self.controller = controller

    def to_map(self) -> dict[str, object]:
        """Serialise the path and its controller id."""
        return {"id": self.id, "controller": self.controller.id if self.controller is not None else None}

    def from_map(self, state_map: dict[str, object], controller_conf: ControllerConf) -> DrivePath:
        """Load a path from serialised state."""
        self.id = state_map["id"]
        controller_id = state_map["controller"]
        self.controller = controller_conf.get_controller(controller_id) if controller_id is not None else None
        return self

    def gen_cmdline(self) -> list[str]:  # ruff: ignore[no-self-use]
        """Paths add no standalone command line arguments."""
        return []

    def has_state(self) -> bool:
        """Return whether this path has an id."""
        return self.id is not None


class DriveDevice(MutParams):
    """The device the SUT sees, backed by a block device chain."""

    def __init__(
        self,
        drive: BlockDev | None = None,
        model: str | None = None,
        drive_id: str | None = None,
    ) -> None:
        """Create a drive device."""
        self.drive = drive
        self.model = model
        self.id = drive_id
        self.paths: list[DrivePath] = []
        self.bootindex: int | None = None
        self.serial: str | None = None
        self.num_queues: int | None = None
        self.sector_size: int | None = None
        self.last_overlay_id = 0

    def new_overlay_id(self) -> int:
        """Increment and return the last overlay id."""
        self.last_overlay_id += 1
        return self.last_overlay_id

    def node_name(self) -> str:
        """Return the QEMU node name of the device."""
        return f"{self.id}{DEVICE_POSTFIX}"

    def generated_node_name(self, path_count: int, path_id: str | None) -> str:
        """Return the node name used for a multipath connection."""
        return f"{self.node_name()}-{path_id}" if path_count > 1 else self.node_name()

    def gen_cmdline(self) -> list[str]:
        """Return the block device and -device arguments."""
        result: list[str] = []
        paths = self.paths or [DrivePath()]
        path_count = len(paths)
        if self.drive is not None:
            result.extend(self.drive.gen_cmdline())
        for path in paths:
            params = [
                str(self.model),
                f"id={self.generated_node_name(path_count, path.id)}",
                f"drive={self.drive.node_name if self.drive is not None else ''}",
            ]
            if path_count > 1:
                params.append("share-rw=true")
            if path.controller is not None:
                params.append(f"bus={path.controller.id}.0")
            if not path.id or path.id == "path0":
                self.push_ifdef(params, "bootindex=", self.bootindex)
            self.push_ifdef(params, "serial=", self.serial)
            if (self.num_queues if self.num_queues is not None else -1) != -1:
                self.push_ifdef(params, "num_queues=", self.num_queues)
            if self.sector_size:
                params.append(f"logical_block_size={self.sector_size},physical_block_size={self.sector_size}")
            result.extend(["-device", ",".join(params)])
        return result

    def gen_qemu_img_cmdlines(self) -> list[list[str]]:
        """Return qemu-img commands for this device's chain."""
        return self.drive.gen_qemu_img_cmdlines() if self.drive is not None else []

    def gen_qemu_img_convert(self, img_dir: str, name: str, *, compress: bool) -> list[str]:
        """Return the qemu-img convert command exporting this drive."""
        command = ["convert"]
        if compress:
            command.extend(["-c", "-W"])
        command.extend([
            "-O",
            QEMU_IMAGE_FORMAT,
            self.drive.file if self.drive is not None else "",
            f"{img_dir}/{name}",
        ])
        return command

    def gen_unlink_list(self) -> list[str]:
        """Return image files that must be removed before recreation."""
        return self.drive.gen_unlink_list() if self.drive is not None else []

    def for_each_overlay(self, callback: object) -> None:
        """Walk the overlay chain from this device down to the base image."""
        overlay = self.drive
        while overlay is not None:
            callback(overlay)
            overlay = overlay.backing_file

    def to_map(self) -> dict[str, object]:
        """Serialise the device and its whole overlay chain."""
        overlays: list[dict[str, object]] = []
        self.for_each_overlay(lambda overlay: overlays.append(overlay.to_map()))
        return {
            "drives": overlays,
            "model": self.model,
            "paths": [path.to_map() for path in self.paths],
            "bootindex": self.bootindex,
            "serial": self.serial,
            "id": self.id,
            "num_queues": self.num_queues,
            "last_overlay_id": self.last_overlay_id,
        }

    def from_map(
        self,
        state_map: dict[str, object],
        controller_conf: ControllerConf,
        snapshot_conf: SnapshotConf,
    ) -> DriveDevice:
        """Load a drive device from serialised state."""
        from os_autoinst.qemu.blockdev import BlockDev  # ruff: ignore[import-outside-top-level]

        drive = BlockDev().from_map(state_map["drives"], snapshot_conf)
        self.drive = drive
        self.model = state_map["model"]
        self.paths = [DrivePath().from_map(path, controller_conf) for path in state_map["paths"]]
        self.bootindex = state_map["bootindex"]
        self.serial = state_map["serial"]
        self.id = state_map["id"]
        self.num_queues = state_map["num_queues"]
        self.last_overlay_id = state_map.get("last_overlay_id") or 0
        return self

    def has_state(self) -> bool:
        """Return whether the drive device has an id."""
        return self.id is not None
