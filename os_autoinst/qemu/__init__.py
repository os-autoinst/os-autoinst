# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""QEMU building blocks for the Python os-autoinst backend."""

from os_autoinst.qemu.blockdev import BlockDev, BlockDevConf
from os_autoinst.qemu.builder import QemuBuilder
from os_autoinst.qemu.controller import ControllerConf, DriveController
from os_autoinst.qemu.drive import DriveDevice, DrivePath
from os_autoinst.qemu.pflash import PFlashDevice
from os_autoinst.qemu.proc import Proc
from os_autoinst.qemu.qmp import QmpClient
from os_autoinst.qemu.snapshot import Snapshot, SnapshotConf

__all__ = [
    "BlockDev",
    "BlockDevConf",
    "ControllerConf",
    "DriveController",
    "DriveDevice",
    "DrivePath",
    "PFlashDevice",
    "Proc",
    "QemuBuilder",
    "QmpClient",
    "Snapshot",
    "SnapshotConf",
]
