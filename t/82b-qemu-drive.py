# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]

import pytest
from qemu_helpers import drive_convert

from os_autoinst.qemu.blockdev import BlockDev, BlockDevConf
from os_autoinst.qemu.controller import ControllerConf, DriveController
from os_autoinst.qemu.drive import DriveDevice, DrivePath
from os_autoinst.qemu.pflash import PFlashDevice
from os_autoinst.qemu.snapshot import Snapshot, SnapshotConf


def test_drive_device():
    base = BlockDev().configure("hd0", "raid/hd0", "10G")
    device = DriveDevice(base, "virtio-blk", "hd0")
    assert device.node_name() == "hd0-device"
    assert device.generated_node_name(1, None) == "hd0-device"
    assert device.generated_node_name(2, "path0") == "hd0-device-path0"
    assert device.gen_cmdline() == [
        *base.gen_cmdline(),
        "-device",
        "virtio-blk,id=hd0-device,drive=hd0",
    ]
    assert device.gen_qemu_img_cmdlines() == []
    assert drive_convert(device) == ["convert", "-c", "-W", "-O", "qcow2", "raid/hd0", "out/hd0"]
    assert drive_convert(device, compress=False) == ["convert", "-O", "qcow2", "raid/hd0", "out/hd0"]
    assert device.gen_unlink_list() == []
    overlays = []
    device.for_each_overlay(overlays.append)
    assert overlays == [base]
    state = device.to_map()
    restored = DriveDevice().from_map(state, ControllerConf(), SnapshotConf())
    assert restored.id == "hd0"
    assert restored.has_state() is True

    path = DrivePath("path0", DriveController("virtio-scsi-pci", "scsi0"))
    device.paths = [path, DrivePath("path1", DriveController("virtio-scsi-pci", "scsi1"))]
    device.bootindex = 0
    device.serial = "serial"
    device.num_queues = 4
    device.sector_size = 512
    assert any("share-rw=true" in item for item in device.gen_cmdline())
    assert any("bootindex=0" in item for item in device.gen_cmdline())
    assert any("num_queues=4" in item for item in device.gen_cmdline())
    assert any("logical_block_size=512" in item for item in device.gen_cmdline())
    mapped = path.to_map()
    assert mapped == {"id": "path0", "controller": "scsi0"}
    assert DrivePath().gen_cmdline() == []
    assert DrivePath().has_state() is False
    assert DrivePath().from_map({"id": "path0", "controller": None}, ControllerConf()).controller is None

    empty = DriveDevice()
    assert empty.gen_cmdline() == ["-device", "None,id=None-device,drive="]
    assert empty.gen_qemu_img_cmdlines() == []
    assert empty.gen_unlink_list() == []

    pflash = PFlashDevice()
    pflash.drive = base
    pflash.id = "pflash"
    pflash.unit = 0
    pflash.readonly = "on"
    assert pflash.gen_cmdline() == [
        "-drive",
        "id=hd0,if=pflash,file=raid/hd0,unit=0,readonly=on",
    ]


def test_blockdev_conf(tmp_path):  # ruff: ignore[too-many-locals]
    conf = BlockDevConf()
    assert conf.has_state() is False
    with pytest.raises(ValueError, match="PFlash drives are not supported"):
        conf.push_new_drive_dev("p", BlockDev(), "pflash")
    drive = conf.add_new_drive("hd0", "virtio-blk", "10G")
    assert drive.drive.file == "raid/hd0"
    existing = conf.add_existing_drive("hd1", "base.qcow2", "virtio-blk", "20G", num_queues=2, sector_size=4096)
    assert existing.drive.backing_file.driver == "qcow2"
    iso = conf.add_iso_drive("cd0", "image.iso", "scsi-cd", "1G")
    assert iso.drive.backing_file.driver == "raw"
    pflash = conf.add_pflash_drive("pflash", "firmware.bin", "1M")
    assert pflash.drive.backing_file.driver == "raw"
    controller = ControllerConf().add_controller("virtio-scsi-pci", "scsi0")
    path = conf.add_path_to_drive("path0", drive, controller)
    assert path.controller is controller
    snapshots = SnapshotConf()
    snapshot = snapshots.add_snapshot("snap")
    overlay = conf.add_snapshot_to_drive(drive, snapshot)
    assert overlay.snapshot is snapshot
    state = conf.to_map()
    restored = BlockDevConf().from_map(state, ControllerConf(), snapshots)
    assert restored.has_state() is True
    assert any(isinstance(item, PFlashDevice) for item in restored.drives)
    assert conf.gen_cmdline()
    assert conf.gen_qemu_img_cmdlines()
    assert conf.gen_unlink_list()
    assert conf.gen_qemu_img_convert("hd1", "out", "name", compress=True)
    assert conf.for_each_drive(lambda item: item) is conf
    conf.mark_all_created()
    assert all(not item.needs_creating for item in overlay.gen_qemu_img_cmdlines())

    revert_conf = BlockDevConf()
    reverting = revert_conf.add_new_drive("hd0", "virtio-blk", "10G")
    revert_conf.mark_all_created()
    revert_snapshots = SnapshotConf()
    first = revert_snapshots.add_snapshot("first")
    second = revert_snapshots.add_snapshot("second")
    revert_conf.add_snapshot_to_drive(reverting, first)
    revert_conf.add_snapshot_to_drive(reverting, second)
    deleted = revert_conf.revert_to_snapshot(reverting, first)
    assert deleted
    with pytest.raises(ValueError, match="does not contain snapshot"):
        revert_conf.revert_to_snapshot(reverting, Snapshot(99, "missing"))
    only_snapshot = BlockDevConf().add_new_drive("hd0", "virtio-blk", "1G")
    snap_conf = SnapshotConf()
    snap = snap_conf.add_snapshot("only")
    only_snapshot.drive.snapshot = snap
    with pytest.raises(ValueError, match="is a snapshot"):
        BlockDevConf().revert_to_snapshot(only_snapshot, snap)
