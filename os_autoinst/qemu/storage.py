# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""QEMU storage configuration and image lifecycle."""

from __future__ import annotations

import json
import os
import struct
from pathlib import Path
from typing import TYPE_CHECKING

from os_autoinst import log, osutils
from os_autoinst.qemu.drive import QEMU_IMAGE_FORMAT

if TYPE_CHECKING:
    from os_autoinst.qemu.proc import Proc


class StorageMixin:
    """Configure controllers, drives and firmware images."""

    def configure_controllers(self, variables: dict[str, object]) -> Proc:
        """Add SCSI, ATA and USB controllers as requested by variables."""
        for name in ("HDDMODEL", "CDMODEL"):
            model = str(variables.get(name) or "")
            if model.startswith("virtio-scsi"):
                short = name[0].lower()
                msg = f"Set {name} to scsi-{short}d and SCSICONTROLLER to {model}"
                raise ValueError(msg)
        if variables.get("CDMODEL") == "scsi-cd" or variables.get("HDDMODEL") == "scsi-hd":
            is_s390x = (variables.get("ARCH") or "") == "s390x"
            variables.setdefault("SCSICONTROLLER", "virtio-scsi" if is_s390x else "virtio-scsi-pci")
        scsi_controller = variables.get("SCSICONTROLLER")
        if scsi_controller:
            self.controller_conf.add_controller(str(scsi_controller), "scsi0")
            if variables.get("MULTIPATH"):
                self.controller_conf.add_controller(str(scsi_controller), "scsi1")
        if variables.get("ATACONTROLLER"):
            self.controller_conf.add_controller(str(variables["ATACONTROLLER"]), "ahci0")
        if variables.get("USBBOOT"):
            self.controller_conf.add_controller("qemu-xhci", "xhci0")
        return self

    def get_img_json_field(self, path: str, field: str) -> object:
        """Return one field of qemu-img info for an image."""
        _status, output = osutils.run(self.qemu_img_bin, "info", "--output=json", path)
        text = output.removeprefix("get_mempolicy: Operation not permitted")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as err:
            msg = f"{text}\n"
            raise ValueError(msg) from err
        else:
            if field not in data:
                msg = f"No {field} field in: {data}"
                raise ValueError(msg)
            return data[field]

    def get_img_size(self, path: str) -> object:
        """Return the virtual size of an image."""
        return self.get_img_json_field(path, "virtual-size")

    def get_img_format(self, path: str) -> object:
        """Return the format of an image."""
        return self.get_img_json_field(path, "format")

    def configure_blockdevs(  # ruff: ignore[complex-structure, too-many-locals, too-many-branches, too-many-statements]
        self,
        bootfrom: str,
        basedir: str,
        variables: dict[str, object],
    ) -> Proc:
        """Configure disk and ISO drives and their block device chains."""
        blockdev = self.blockdev_conf
        scsi_controllers = self.controller_conf.get_controllers("scsi")
        blockdev.basedir = basedir
        for index in range(1, int(variables.get("NUMDISKS") or 0) + 1):
            hdd_model = variables.get(f"HDDMODEL_{index}") or variables.get("HDDMODEL")
            backing_file = variables.get(f"HDD_{index}")
            node_id = f"hd{index - 1}"
            hdd_serial = variables.get(f"HDDSERIAL_{index}") or node_id
            size = variables.get(f"HDDSIZEGB_{index}")
            num_queues = variables.get(f"HDDNUMQUEUES_{index}") or -1
            sector_size = variables.get(f"HDDSECTORSIZE_{index}")
            if size is not None:
                size = f"{size}G"
            if backing_file is not None:
                backing_path = Path(backing_file).absolute()
                if backing_path.suffix == ".xz":
                    if osutils.find_bin("/usr/bin", "unxz") is None:
                        msg = "unxz was not found in PATH"
                        raise RuntimeError(msg)
                    log.diag("Extracting XZ compressed file")
                    osutils.runcmd("nice", "ionice", "unxz", "-k", "-f", str(backing_path))
                    backing_path = backing_path.with_suffix("")
                if size is None:
                    size = self.get_img_size(str(backing_path))
                drive = blockdev.add_existing_drive(
                    node_id,
                    str(backing_path),
                    str(hdd_model),
                    size,
                    num_queues=num_queues,
                    sector_size=sector_size,
                )
            else:
                if size is None:
                    size = f"{variables.get('HDDSIZEGB')}G"
                drive = blockdev.add_new_drive(node_id, str(hdd_model), size, num_queues, sector_size)
            if index == 1 and (bootfrom == "disk" or variables.get("PXEBOOT")):
                drive.bootindex = 0
            drive.serial = hdd_serial
            if variables.get("MULTIPATH"):
                for path_index in range(int(variables.get("PATHCNT") or 0)):
                    blockdev.add_path_to_drive(
                        f"path{path_index}",
                        drive,
                        scsi_controllers[path_index % 2],
                    )
        iso = variables.get("ISO")
        if iso:
            iso_path = Path(iso).absolute()
            iso_size = self.get_img_size(str(iso_path))
            if variables.get("USBBOOT"):
                if variables.get("USBSIZEGB"):
                    iso_size = f"{variables['USBSIZEGB']}G"
                usb_drive = blockdev.add_iso_drive("usbstick", str(iso_path), "usb-storage", iso_size)
                if bootfrom != "disk":
                    usb_drive.bootindex = 0
            else:
                cd_drive = blockdev.add_iso_drive("cd0", str(iso_path), str(variables.get("CDMODEL")), iso_size)
                cd_drive.serial = "cd0"
                if bootfrom == "cdrom":
                    cd_drive.bootindex = 0
        first = True
        for key in sorted(name for name in variables if name.startswith("ISO_") and name[4:].isdigit()):
            if not variables[key]:
                continue
            addon = Path(str(variables[key])).absolute()
            addon_index = key.removeprefix("ISO_")
            addon_size = self.get_img_size(str(addon))
            addon_drive = blockdev.add_iso_drive(
                f"cd{addon_index}", str(addon), str(variables.get("CDMODEL")), addon_size
            )
            addon_drive.serial = f"cd{addon_index}"
            if first and bootfrom == "cdrom" and not iso:
                addon_drive.bootindex = 0
                first = False
        return self

    @staticmethod
    def make_resolution_hex_data(width: int, height: int) -> str:
        """Return the packed little-endian resolution as hex."""
        return struct.pack("<II", width, height).hex()

    @classmethod
    def make_resolution_configuration(cls, resolution: str | None) -> tuple[str, ...]:
        """Return virt-fw-vars arguments for a UEFI_PFLASH_RESOLUTION."""
        if not resolution:
            return ()
        if "x" not in resolution.lower():
            msg = "Specified UEFI_PFLASH_RESOLUTION is invalid; it must be e.g. 800x600\n"
            raise ValueError(msg)
        width, height = resolution.lower().split("x", 1)
        data = cls.make_resolution_hex_data(int(width), int(height))
        variables = {"name": "PlatformConfig", "guid": "7235c51c-0c80-4cab-87ac-3b084a6304b1", "attr": 7, "data": data}
        document = {"version": 2, "variables": [variables]}
        json_path = Path("resolution-fw-conf.json")
        json_path.write_text(json.dumps(document), encoding="utf-8")
        return ("--set-json", str(json_path.absolute()))

    @staticmethod
    def make_secure_boot_configuration(*, enable: bool | None) -> tuple[str, ...]:
        """Return virt-fw-vars arguments for secure boot."""
        if enable is None:
            return ()
        return (
            "--set-true" if enable else "--set-false",
            "SecureBootEnable",
            "--set-true" if not enable else "--set-false",
            "CustomMode",
        )

    def configure_pflash(self, variables: dict[str, object]) -> Proc:
        """Configure the UEFI firmware and variable pflash drives."""
        if not variables.get("UEFI"):
            return self
        if variables.get("UEFI_PFLASH"):
            if variables.get("UEFI_PFLASH_CODE") or variables.get("UEFI_PFLASH_VARS"):
                msg = "Mixing old and new PFLASH variables"
                raise ValueError(msg)
            code = variables.get("BIOS")
            self.blockdev_conf.add_pflash_drive("pflash", code, self.get_img_size(code))
            return self
        code = variables.get("UEFI_PFLASH_CODE")
        if code:
            code_path = Path(code).absolute()
            self.blockdev_conf.add_pflash_drive(
                "pflash-code", str(code_path), self.get_img_size(str(code_path))
            ).unit = 0
            self.blockdev_conf.drives[-1].readonly = "on"
            variables_path = variables.get("UEFI_PFLASH_VARS")
            if not variables_path:
                msg = "Need UEFI_PFLASH_VARS with UEFI_PFLASH_CODE"
                raise ValueError(msg)
            vars_path = Path(variables_path).absolute()
            secure = self.make_secure_boot_configuration(enable=variables.get("UEFI_PFLASH_SECURE_BOOT"))
            certs = str(variables.get("UEFI_PFLASH_CERTS") or "").split(";")
            uuid = "37adf63d-93fb-4af5-9901-12f8767d3841"
            cert_args: tuple[str, ...] = ()
            if certs and certs[0]:
                first_cert, *rest = certs
                cert_args += (
                    "--enroll-cert",
                    first_cert,
                    "--no-microsoft",
                    "--microsoft-kek",
                    "none",
                    "--add-db",
                    uuid,
                    first_cert,
                )
                for cert in rest:
                    cert_args += ("--add-db", uuid, cert, "--add-kek", uuid, cert)
            resolution = self.make_resolution_configuration(variables.get("UEFI_PFLASH_RESOLUTION"))
            if secure or cert_args or resolution:
                adjusted = vars_path.with_name(f"{vars_path.stem}-adjusted.bin").absolute()
                osutils.runcmd(
                    "virt-fw-vars",
                    "-i",
                    str(vars_path),
                    "-o",
                    str(adjusted),
                    *secure,
                    *cert_args,
                    *resolution,
                )
                vars_path = adjusted
            self.blockdev_conf.add_pflash_drive(
                "pflash-vars", str(vars_path), self.get_img_size(str(vars_path))
            ).unit = 1
        elif variables.get("UEFI_PFLASH_VARS"):
            msg = "Need UEFI_PFLASH_CODE with UEFI_PFLASH_VARS"
            raise ValueError(msg)
        return self

    def _img_cmd_attempt(self, command: list[str], attempt: int, tries: int) -> Exception | None:
        """Run one qemu-img attempt and return its error instead of raising."""
        try:
            osutils.runcmd(self.qemu_img_bin, *command)
        except RuntimeError as err:
            log.diag(f"init_blockdev_images: '{' '.join(command)}' failed: {err}, try {attempt} out of {tries}")
            return err
        return None

    def run_img_cmd(self, command: list[str]) -> None:
        """Run one qemu-img command with the configured retry budget."""
        tries = int(os.environ.get("QEMU_IMG_CREATE_TRIES", "3"))
        error: Exception | None = None
        for attempt in range(1, tries + 1):
            error = self._img_cmd_attempt(command, attempt, tries)
            if error is None:
                return
        msg = f"init_blockdev_images: '{' '.join(command)}' failed after {tries} tries: {error}"
        raise RuntimeError(msg)

    def init_blockdev_images(self) -> None:
        """Create missing block device images and delete stale ones."""
        for file_name in self.blockdev_conf.gen_unlink_list():
            Path(file_name).unlink(missing_ok=True)
        for command in self.blockdev_conf.gen_qemu_img_cmdlines():
            self.run_img_cmd(command)
        log.diag("init_blockdev_images: Finished creating block devices")
        self.blockdev_conf.mark_all_created()

    def export_blockdev_images(
        self,
        filter_pattern: str,
        image_dir: str,
        name: str,
        *,
        compress: bool,
    ) -> int:
        """Convert matching drive chains into single qcow2 images."""
        count = 0
        for command in self.blockdev_conf.gen_qemu_img_convert(filter_pattern, image_dir, name, compress=compress):
            osutils.runcmd("nice", "ionice", self.qemu_img_bin, *command)
            image = f"{image_dir}/{name}"
            image_format = self.get_img_format(image)
            if image_format != QEMU_IMAGE_FORMAT:
                msg = (
                    f"'{image_format}': unexpected format for '{image}' "
                    f"(expected '{QEMU_IMAGE_FORMAT}'), maybe snapshotting failed"
                )
                raise RuntimeError(msg)
            count += 1
        return count
