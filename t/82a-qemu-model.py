# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]

import pytest

from os_autoinst.qemu.blockdev import BlockDev
from os_autoinst.qemu.controller import ControllerConf, DriveController
from os_autoinst.qemu.mutparams import MutParams
from os_autoinst.qemu.snapshot import Snapshot, SnapshotConf


def test_mutparams_abstract():

    params = MutParams()
    with pytest.raises(NotImplementedError):
        params.gen_cmdline()
    with pytest.raises(NotImplementedError):
        params.to_map()
    with pytest.raises(NotImplementedError):
        params.from_map({})
    with pytest.raises(NotImplementedError):
        params.has_state()
    target = []
    MutParams.push_ifdef(target, "x=", None)
    MutParams.push_ifdef(target, "x=", 1)
    assert target == ["x=1"]


def test_snapshot_model():
    first = Snapshot()
    assert first.sequence == -1
    assert first.equals(Snapshot(-1, "other"))
    assert first.to_map() == {"sequence": -1, "name": "none"}
    assert first.gen_cmdline() == []
    assert first.has_state() is False
    loaded = Snapshot().from_map({"sequence": 3, "name": "three"})
    assert loaded.sequence == 3

    conf = SnapshotConf()
    assert conf.gen_cmdline() == []
    assert conf.has_state() is False
    one = conf.add_snapshot("one")
    two = conf.add_snapshot("two")
    assert conf.gen_cmdline() == ["-incoming", "defer"]
    assert conf.get_snapshot(1) is one
    with pytest.raises(ValueError, match="Could not find snapshot"):
        conf.get_snapshot(99)
    assert conf.revert_to_snapshot("one") is one
    with pytest.raises(ValueError, match="Could not find snapshot 'missing'"):
        conf.revert_to_snapshot("missing")
    state = conf.to_map()
    assert state == {"snapshots": [{"sequence": 1, "name": "one"}]}
    restored = SnapshotConf().from_map({"snapshots": [{"sequence": 1, "name": "one"}]})
    assert restored.head.name == "one"
    with pytest.raises(ValueError, match="Sequence mismatch"):
        SnapshotConf().from_map({"snapshots": [{"sequence": 2, "name": "bad"}]})
    assert two.sequence == 2


def test_controller_conf():
    controller = DriveController("virtio-scsi-pci", "scsi0")
    assert controller.gen_cmdline() == ["-device", "virtio-scsi-pci,id=scsi0"]
    assert controller.to_map() == {"model": "virtio-scsi-pci", "id": "scsi0"}
    assert controller.has_state() is True
    assert DriveController().has_state() is False
    conf = ControllerConf()
    assert conf.gen_cmdline() == []
    assert conf.has_state() is False
    conf.add_controller("virtio-scsi-pci", "scsi0")
    conf.add_controller("qemu-xhci", "xhci0")
    assert conf.get_controller("scsi0").id == "scsi0"
    assert conf.get_controller("missing") is None
    assert [item.id for item in conf.get_controllers("scsi")] == ["scsi0"]
    assert conf.gen_cmdline() == [
        "-device",
        "virtio-scsi-pci,id=scsi0",
        "-device",
        "qemu-xhci,id=xhci0",
    ]
    restored = ControllerConf().from_map(conf.to_map())
    assert restored.has_state() is True
    assert restored.get_controller("xhci0").model == "qemu-xhci"


def test_blockdev_model(tmp_path):
    base = BlockDev().configure("hd0", "raid/hd0", "10G")
    assert base.node_name == "hd0"
    assert base.gen_cmdline() == [
        "-blockdev",
        "driver=file,node-name=hd0-file,filename=raid/hd0,cache.no-flush=on",
        "-blockdev",
        "driver=qcow2,node-name=hd0,file=hd0-file,cache.no-flush=on,discard=unmap",
    ]
    base.needs_creating = True
    assert base.gen_qemu_img_cmdlines() == [["create", "-f", "qcow2", "raid/hd0", "10G"]]
    assert base.gen_unlink_list() == ["raid/hd0"]
    base.needs_creating = False
    overlay = BlockDev().configure("hd0-overlay0", "raid/hd0-overlay0", "10G")
    overlay.backing_file = base
    base.overlay = overlay
    assert base.overlay is overlay
    assert overlay.gen_qemu_img_cmdlines() == []
    overlay.needs_creating = True
    assert overlay.gen_qemu_img_cmdlines() == [
        ["create", "-f", "qcow2", "-F", "qcow2", "-b", "raid/hd0", "raid/hd0-overlay0", "10G"]
    ]
    assert base.gen_unlink_list() == []
    state = overlay.to_map()
    assert state["snapshot"] == -1
    snapshot_conf = SnapshotConf()
    restored = BlockDev().from_map([state, base.to_map()], snapshot_conf)
    assert restored.file == "raid/hd0-overlay0"
    assert restored.backing_file.file == "raid/hd0"
    assert BlockDev().configure("x", "x.qcow2", 1).deduce_driver().driver == "qcow2"
    assert BlockDev().configure("x", "x.vmdk", 1).deduce_driver().driver == "vmdk"
    assert BlockDev().configure("x", "x.raw", 1).deduce_driver().driver == "raw"
    assert BlockDev().has_state() is False
