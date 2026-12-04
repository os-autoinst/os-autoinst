# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Binary discovery, job variable normalization and storage setup."""

from __future__ import annotations

from typing import TYPE_CHECKING

from os_autoinst import log, osutils
from os_autoinst import vars as vars_mod
from os_autoinst.backend.qemu_params import check_firmware, check_laptop, find_qemu_binary, find_qemu_img
from os_autoinst.qemu.builder import QemuBuilder
from os_autoinst.qemu.network import DEFAULT_MAC, network_settings

if TYPE_CHECKING:
    from pathlib import Path


class QemuSetupMixin:
    """Find QEMU binaries, apply job defaults and prepare storage."""

    def _init_qemu_binaries(self) -> tuple[str, str]:
        """Find QEMU and qemu-img binaries, store them on the proc wrapper and return them."""
        qemubin = find_qemu_binary(self.variables)
        qemuimg = find_qemu_img()
        if not qemuimg:
            msg = "no kvm-img/qemu-img found\n"
            raise RuntimeError(msg)
        if not qemubin:
            msg = "no Qemu/KVM found\n"
            raise RuntimeError(msg)
        self.proc.qemu_bin = qemubin
        self.proc.qemu_img_bin = qemuimg
        self.determine_qemu_version(qemubin)
        return qemubin, qemuimg

    def _prepare_settings(self) -> tuple[str, dict[str, object]]:
        """Normalize job variables, boot settings, and network configuration."""
        check_firmware(self.variables)
        check_laptop(self.variables)

        virtio_console = self.variables.get("VIRTIO_CONSOLE")
        if str("" if virtio_console is None else virtio_console) != "0":
            self.variables["VIRTIO_CONSOLE"] = 1

        bootfrom = QemuBuilder._bootfrom(self.variables)  # ruff: ignore[private-member-access]

        if self.variables.get("MULTIPATH"):
            self.variables.setdefault("HDDMODEL", "scsi-hd")
            self.variables.setdefault("PATHCNT", 2)
        if self.variables.get("NUMDISKS") is None:
            self.variables["NUMDISKS"] = 4 if self.variables.get("RAIDLEVEL") is not None else 1
        self.variables.setdefault("HDDSIZEGB", 10)
        self.variables.setdefault("CDMODEL", "scsi-cd")
        self.variables.setdefault("HDDMODEL", "virtio-blk")

        self.variables.setdefault("NICMODEL", "virtio-net")
        self.variables.setdefault("NICTYPE", "user")
        if self.variables["NICTYPE"] == "user":
            self.variables.setdefault("NICMAC", DEFAULT_MAC)
        if self.variables["NICTYPE"] == "vde":
            self.variables.setdefault("VDE_SOCKETDIR", ".")
            worker_id = int(self.variables.get("WORKER_ID") or 0)
            self.variables.setdefault("VDE_PORT", worker_id * 2 + 2)

        settings = network_settings(self.variables)
        self.variables["NICMAC"] = ",".join(settings["nicmac"])
        self.variables["NICVLAN"] = ",".join(str(v) for v in settings["nicvlan"])
        if self.variables["NICTYPE"] == "tap":
            self.variables["TAPDEV"] = ",".join(settings["tapdev"])
            self.variables["TAPSCRIPT"] = ",".join(settings["tapscript"])
            self.variables["TAPDOWNSCRIPT"] = ",".join(settings["tapdownscript"])

        if self.variables["NICTYPE"] == "vde":
            self._setup_vde(settings)

        vars_mod.save_vars("vars.json", vars_dict=self.variables)
        return bootfrom, settings

    def _setup_vde(self, settings: dict[str, object]) -> None:
        """Run vdecmd and slirpvde setup for VDE networking."""
        mgmt_socket = f"{self.variables['VDE_SOCKETDIR']}/vde.mgmt"
        port = str(self.variables["VDE_PORT"])
        vlan = str(settings["nicvlan"][0]) if settings["nicvlan"] else "0"
        osutils.runcmd("vdecmd", "-s", mgmt_socket, "port/remove", port)
        osutils.runcmd("vdecmd", "-s", mgmt_socket, "port/create", port)
        if vlan != "0":
            osutils.runcmd("vdecmd", "-s", mgmt_socket, "vlan/create", vlan)
            osutils.runcmd("vdecmd", "-s", mgmt_socket, "port/setvlan", port, vlan)
        if self.variables.get("VDE_USE_SLIRP"):
            cmd = [
                "slirpvde",
                "--dhcp",
                "-s",
                f"{self.variables['VDE_SOCKETDIR']}/vde.ctl",
                "--port",
                str(int(port) + 1),
            ]
            child_pid = self._start_child_process(cmd)
            log.diag(f"{' '.join(cmd)} started with pid {child_pid}")
            if vlan != "0":
                osutils.runcmd("vdecmd", "-s", mgmt_socket, "port/setvlan", str(int(port) + 1), vlan)

    def _setup_storage(self, bootfrom: str, basedir: Path) -> None:
        """Initialise or restore block device state."""
        log.diag("Configuring storage controllers and block devices")
        if self.variables.get("KEEPHDDS") or self.variables.get("SKIPTO"):
            self.proc.load_state()
        else:
            self.proc.configure_controllers(self.variables)
            self.proc.configure_blockdevs(bootfrom, str(basedir), self.variables)
            self.proc.configure_pflash(self.variables)
        log.diag("Initializing block device images")
        self.proc.init_blockdev_images()
