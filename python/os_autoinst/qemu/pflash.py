# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pflash drive model mirroring OpenQA/Qemu/PFlashDevice.pm."""

from __future__ import annotations

from os_autoinst.qemu.drive import DriveDevice


class PFlashDevice(DriveDevice):
    """A firmware drive that QEMU only supports through -drive."""

    def __init__(self) -> None:
        """Create a pflash device."""
        super().__init__(model="pflash")
        self.unit: int | None = None
        self.readonly: str | None = None

    def gen_cmdline(self) -> list[str]:
        """Return the -drive arguments for this pflash device."""
        params = [f"id={self.drive.node_name}", "if=pflash", f"file={self.drive.file}"]
        self.push_ifdef(params, "unit=", self.unit)
        self.push_ifdef(params, "readonly=", self.readonly)
        return ["-drive", ",".join(params)]
