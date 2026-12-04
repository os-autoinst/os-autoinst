# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import json

import pytest

from os_autoinst.qemu import proc as proc_module
from os_autoinst.qemu.proc import Proc


def test_proc_pflash(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    proc = Proc()
    monkeypatch.setattr(proc, "get_img_size", lambda _path: 1024)
    code = tmp_path / "code.bin"
    code.write_text("code", encoding="utf-8")
    assert proc.configure_pflash({}) is proc
    proc.configure_pflash({"UEFI": True, "UEFI_PFLASH": True, "BIOS": str(code)})
    assert proc.blockdev_conf.drives[0].id == "pflash"
    with pytest.raises(ValueError, match="Mixing old and new"):
        Proc().configure_pflash({"UEFI": True, "UEFI_PFLASH": True, "UEFI_PFLASH_CODE": "x", "BIOS": "b"})

    variables = tmp_path / "vars.bin"
    variables.write_text("vars", encoding="utf-8")
    proc = Proc()
    monkeypatch.setattr(proc, "get_img_size", lambda _path: 1024)
    proc.configure_pflash({"UEFI": True, "UEFI_PFLASH_CODE": str(code), "UEFI_PFLASH_VARS": str(variables)})
    assert proc.blockdev_conf.drives[0].readonly == "on"
    assert proc.blockdev_conf.drives[1].unit == 1
    with pytest.raises(ValueError, match="Need UEFI_PFLASH_VARS"):
        Proc().configure_pflash({"UEFI": True, "UEFI_PFLASH_CODE": str(code)})
    with pytest.raises(ValueError, match="Need UEFI_PFLASH_CODE"):
        Proc().configure_pflash({"UEFI": True, "UEFI_PFLASH_VARS": str(variables)})
    assert Proc().configure_pflash({"UEFI": True}) is not None

    calls = []
    monkeypatch.setattr(proc_module.osutils, "runcmd", lambda *_args: calls.append(_args))
    proc = Proc()
    monkeypatch.setattr(proc, "get_img_size", lambda _path: 1024)
    proc.configure_pflash({
        "UEFI": True,
        "UEFI_PFLASH_CODE": str(code),
        "UEFI_PFLASH_VARS": str(variables),
        "UEFI_PFLASH_SECURE_BOOT": True,
        "UEFI_PFLASH_CERTS": "a;b",
        "UEFI_PFLASH_RESOLUTION": "800x600",
    })
    assert calls
    assert (tmp_path / "resolution-fw-conf.json").exists()
    assert proc.blockdev_conf.drives[1].drive.backing_file.file.endswith("vars-adjusted.bin")
    assert Proc.make_secure_boot_configuration(enable=None) == ()
    assert Proc.make_secure_boot_configuration(enable=False) == (
        "--set-false",
        "SecureBootEnable",
        "--set-true",
        "CustomMode",
    )
    with pytest.raises(ValueError, match="invalid"):
        Proc.make_resolution_configuration("bad")


def test_proc_images_and_state(monkeypatch, tmp_path):  # ruff: ignore[too-many-statements]
    monkeypatch.chdir(tmp_path)
    proc = Proc()
    proc.blockdev_conf.add_new_drive("hd0", "virtio-blk", "10G")
    commands = []
    monkeypatch.setattr(proc_module.osutils, "runcmd", lambda *_args: commands.append(_args))
    stale = tmp_path / "raid" / "hd0"
    stale.parent.mkdir()
    stale.write_text("old")
    proc.init_blockdev_images()
    assert commands
    assert not stale.exists()

    proc = Proc()
    proc.static_param("m", "1024")
    proc.static_param("S")
    assert proc.gen_cmdline() == ["qemu-kvm", "-m", "1024", "-S"]

    proc = Proc()
    proc.blockdev_conf.add_new_drive("hd0", "virtio-blk", "10G")
    proc.controller_conf.add_controller("virtio-scsi-pci", "scsi0")
    proc.snapshot_conf.add_snapshot("snap")
    state = proc.serialise_state()
    assert json.loads(state)["snapshot_conf"]["snapshots"]
    proc.save_state()
    loaded = Proc().load_state()
    assert loaded.has_state() is True
    with pytest.raises(RuntimeError, match="on top of existing state"):
        loaded.load_state()
    empty = Proc()
    empty.save_state()
    assert empty.deserialise_state(state).has_state() is True

    proc = Proc()
    proc.blockdev_conf.add_new_drive("hd0", "virtio-blk", "10G")
    monkeypatch.setenv("QEMU_IMG_CREATE_TRIES", "3")
    attempts = []
    proc = Proc()
    proc.blockdev_conf.add_new_drive("hd0", "virtio-blk", "1G")

    def flaky(*args):
        attempts.append(args)
        if len(attempts) < 3:
            raise RuntimeError("fail")

    monkeypatch.setattr(proc_module.osutils, "runcmd", flaky)
    proc.run_img_cmd(["create"])
    assert len(attempts) == 3
    monkeypatch.setattr(proc_module.osutils, "runcmd", lambda *_args: (_ for _ in ()).throw(RuntimeError("always")))
    with pytest.raises(RuntimeError, match="failed after 3 tries"):
        proc.run_img_cmd(["create"])

    exporting = Proc()
    exporting.blockdev_conf.add_new_drive("hd0", "virtio-blk", "1G")
    monkeypatch.setattr(proc_module.osutils, "runcmd", lambda *_args: None)
    monkeypatch.setattr(exporting, "get_img_format", lambda _path: "qcow2")
    assert exporting.export_blockdev_images("hd0", "out", "name", compress=True) == 1
    monkeypatch.setattr(exporting, "get_img_format", lambda _path: "raw")
    with pytest.raises(RuntimeError, match="unexpected format"):
        exporting.export_blockdev_images("hd0", "out", "name", compress=True)


def test_proc_revert(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    proc = Proc()
    proc.blockdev_conf.add_new_drive("hd0", "virtio-blk", "1G")
    proc.blockdev_conf.mark_all_created()
    first = proc.snapshot_conf.add_snapshot("first")
    proc.blockdev_conf.add_snapshot_to_drive(proc.blockdev_conf.drives[0], first)
    second = proc.snapshot_conf.add_snapshot("second")
    overlay = proc.blockdev_conf.add_snapshot_to_drive(proc.blockdev_conf.drives[0], second)
    overlay.needs_creating = False
    monkeypatch.setattr(proc_module.osutils, "runcmd", lambda *_args: None)
    reverted = proc.revert_to_snapshot("first")
    assert reverted is first
