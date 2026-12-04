# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
from pathlib import Path

import pytest

from os_autoinst.qemu import proc as proc_module
from os_autoinst.qemu.proc import Proc


def test_proc_img_fields(monkeypatch):
    proc = Proc()
    monkeypatch.setattr(proc_module.osutils, "run", lambda *_args: (0, '{"virtual-size": 42, "format": "qcow2"}'))
    assert proc.get_img_size("image") == 42
    assert proc.get_img_format("image") == "qcow2"
    monkeypatch.setattr(
        proc_module.osutils, "run", lambda *_args: (0, 'get_mempolicy: Operation not permitted{"virtual-size": 1}')
    )
    assert proc.get_img_size("image") == 1
    monkeypatch.setattr(proc_module.osutils, "run", lambda *_args: (0, "not json"))
    with pytest.raises(ValueError, match="not json"):
        proc.get_img_json_field("image", "format")
    monkeypatch.setattr(proc_module.osutils, "run", lambda *_args: (0, '{"other": 1}'))
    with pytest.raises(ValueError, match="No format field"):
        proc.get_img_json_field("image", "format")


def test_proc_controllers():
    proc = Proc()
    variables = {
        "HDDMODEL": "scsi-hd",
        "CDMODEL": "scsi-cd",
        "ARCH": "x86_64",
        "MULTIPATH": True,
        "ATACONTROLLER": "ich9-ahci",
        "USBBOOT": True,
    }
    proc.configure_controllers(variables)
    assert variables["SCSICONTROLLER"] == "virtio-scsi-pci"
    assert [item.id for item in proc.controller_conf.controllers] == ["scsi0", "scsi1", "ahci0", "xhci0"]
    with pytest.raises(ValueError, match="Set HDDMODEL"):
        Proc().configure_controllers({"HDDMODEL": "virtio-scsi-pci", "CDMODEL": ""})
    s390 = {}
    Proc().configure_controllers({"HDDMODEL": "scsi-hd", "CDMODEL": "", "ARCH": "s390x"})
    assert "SCSICONTROLLER" not in s390
    default = {}
    Proc().configure_controllers({"HDDMODEL": "", "CDMODEL": ""})
    assert default == {}


def test_proc_blockdevs(monkeypatch, tmp_path):  # ruff: ignore[too-many-statements]
    proc = Proc()
    variables = {
        "NUMDISKS": 2,
        "HDDMODEL": "virtio-blk",
        "HDDSIZEGB": "5",
        "HDDSERIAL_2": "serial2",
        "HDDNUMQUEUES_2": 4,
        "HDDSECTORSIZE_1": 512,
        "MULTIPATH": True,
        "PATHCNT": 2,
    }
    proc.configure_controllers({"HDDMODEL": "scsi-hd", "CDMODEL": "", "MULTIPATH": True})
    proc.configure_blockdevs("disk", str(tmp_path / "raid"), variables)
    assert len(proc.blockdev_conf.drives) == 2
    assert proc.blockdev_conf.drives[0].bootindex == 0
    assert proc.blockdev_conf.drives[1].serial == "serial2"
    assert proc.blockdev_conf.drives[0].paths

    proc = Proc()
    monkeypatch.setattr(proc, "get_img_size", lambda _path: 1024)
    variables = {"NUMDISKS": 1, "HDD_1": str(tmp_path / "base.qcow2"), "HDDMODEL": "virtio-blk"}
    (tmp_path / "base.qcow2").write_text("x", encoding="utf-8")
    proc.configure_blockdevs("disk", str(tmp_path / "raid"), variables)
    assert proc.blockdev_conf.drives[0].drive.backing_file.implicit is True

    sized = {"NUMDISKS": 1, "HDD_1": str(tmp_path / "base.qcow2"), "HDDSIZEGB_1": "7", "HDDMODEL": "virtio-blk"}
    proc = Proc()
    proc.configure_blockdevs("disk", str(tmp_path / "raid"), sized)
    assert proc.blockdev_conf.drives[0].drive.backing_file.size == "7G"
    sized_new = {"NUMDISKS": 1, "HDDSIZEGB_1": "7", "HDDMODEL": "virtio-blk"}
    proc = Proc()
    proc.configure_blockdevs("disk", str(tmp_path / "raid"), sized_new)
    assert proc.blockdev_conf.drives[0].drive.size == "7G"

    proc = Proc()
    monkeypatch.setattr(proc, "get_img_size", lambda _path: 1024)
    iso = tmp_path / "image.iso"
    iso.write_text("x", encoding="utf-8")
    variables = {"NUMDISKS": 0, "ISO": str(iso), "CDMODEL": "scsi-cd", "USBBOOT": True, "USBSIZEGB": "3"}
    proc.configure_blockdevs("cdrom", str(tmp_path / "raid"), variables)
    usb = proc.blockdev_conf.drives[0]
    assert usb.bootindex == 0
    assert usb.drive.backing_file.size == "3G"
    variables = {"NUMDISKS": 0, "ISO": str(iso), "CDMODEL": "scsi-cd", "USBBOOT": True}
    proc = Proc()
    proc.get_img_size = lambda _path: 1024
    proc.configure_blockdevs("disk", str(tmp_path / "raid"), variables)
    assert proc.blockdev_conf.drives[0].bootindex is None
    variables = {"NUMDISKS": 0, "ISO": str(iso), "CDMODEL": "scsi-cd"}
    proc = Proc()
    proc.get_img_size = lambda _path: 1024
    proc.configure_blockdevs("disk", str(tmp_path / "raid"), variables)
    assert proc.blockdev_conf.drives[0].bootindex is None

    proc = Proc()
    monkeypatch.setattr(proc, "get_img_size", lambda _path: 1024)
    variables = {
        "NUMDISKS": 0,
        "ISO": str(iso),
        "CDMODEL": "scsi-cd",
        "ISO_1": str(iso),
    }
    (tmp_path / "image.iso").write_text("x", encoding="utf-8")
    proc.configure_blockdevs("cdrom", str(tmp_path / "raid"), variables)
    assert proc.blockdev_conf.drives[0].bootindex == 0
    proc = Proc()
    monkeypatch.setattr(proc, "get_img_size", lambda _path: 1024)
    variables = {"NUMDISKS": 0, "ISO_1": str(iso), "CDMODEL": "scsi-cd", "ISO_2": ""}
    proc.configure_blockdevs("cdrom", str(tmp_path / "raid"), variables)
    assert proc.blockdev_conf.drives[0].bootindex == 0


def test_proc_xz(monkeypatch, tmp_path):
    proc = Proc()
    archive = tmp_path / "foo.xz"
    archive.write_text("data", encoding="utf-8")

    def fake_runcmd(*args):
        Path(args[-1]).unlink()
        Path(args[-1][:-3]).write_text("data", encoding="utf-8")

    monkeypatch.setattr(proc, "get_img_size", lambda _path: 4)
    monkeypatch.setattr(proc_module.osutils, "runcmd", fake_runcmd)
    monkeypatch.setattr(proc_module.osutils, "find_bin", lambda *_args: Path("/usr/bin/unxz"))
    variables = {"NUMDISKS": 1, "HDD_1": str(archive), "HDDMODEL": "virtio-blk"}
    proc.configure_blockdevs("disk", str(tmp_path / "raid"), variables)
    assert proc.blockdev_conf.drives[0].drive.backing_file.file == str(tmp_path / "foo")
    monkeypatch.setattr(proc_module.osutils, "find_bin", lambda *_args: None)
    with pytest.raises(RuntimeError, match="unxz was not found"):
        Proc().configure_blockdevs(
            "disk", str(tmp_path / "raid"), {"NUMDISKS": 1, "HDD_1": str(archive), "HDDMODEL": "x"}
        )
