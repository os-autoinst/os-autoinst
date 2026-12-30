# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""QEMU command line assembly and process wiring for the QEMU backend."""

from __future__ import annotations

import os
import re
import socket
from pathlib import Path

from os_autoinst import log, osutils
from os_autoinst.backend.errors import LegacyConsoleError
from os_autoinst.backend.qemu_params import (
    add_graphics_backend,
    assert_port_availability,
    create_virtio_console_fifos,
    extract_hostfwd_ports,
    requires_audiodev,
    tpm_setup,
    virtio_console_names,
)
from os_autoinst.qemu.builder import QemuBuilder, is_arm, is_ppc, is_riscv, is_s390x, is_x86


class CmdlineMixin:
    """Normalize job variables, build the argv and wire the running process."""

    def _add_network_devices(self, builder: QemuBuilder, basedir: Path, settings: dict[str, object]) -> None:
        num_networks = settings["count"]
        for i in range(num_networks):
            nictype = self.variables.get("NICTYPE")
            if nictype == "user":
                options = str(self.variables.get("NICTYPE_USER_OPTIONS") or "")
                for port in extract_hostfwd_ports(options):
                    assert_port_availability(int(port), "hostfwd")
                nictype_user_options = f",{options}" if options else ""
                if self.variables.get("QEMU_ENABLE_SMBD"):
                    nictype_user_options += f",smb={basedir.parent}"
                builder.static_param("netdev", [f"user,id=qanet{i}{nictype_user_options}"])
            elif nictype == "tap":
                netdev = (
                    f"tap,id=qanet{i},ifname={settings['tapdev'][i]},"
                    f"script={settings['tapscript'][i]},downscript={settings['tapdownscript'][i]}"
                )
                builder.static_param("netdev", [netdev])
            elif nictype == "vde":
                netdev = (
                    f"vde,id=qanet0,sock={self.variables.get('VDE_SOCKETDIR', '.')}/vde.ctl,"
                    f"port={self.variables.get('VDE_PORT')}"
                )
                builder.static_param("netdev", [netdev])
            else:
                msg = f"unknown NICTYPE {nictype}\n"
                raise ValueError(msg)

            device_parts = [str(self.variables["NICMODEL"]), f"netdev=qanet{i}", f"mac={settings['nicmac'][i]}"]
            if self.variables.get("PXEBOOT"):
                device_parts.append(f"bootindex={i + 1}")
            if self.variables.get("NICPCIADDR") and nictype == "user":
                device_parts.extend(("bus=pci.0", f"addr=0x{int(self.variables['NICPCIADDR']) + i:x}"))
            builder.static_param("device", ",".join(device_parts))

    def _add_boot(self, builder: QemuBuilder, arch: str) -> None:
        boot_args: list[str] = []
        if self.variables.get("BOOT_MENU") is None and self.variables.get("BOOTFROM") and arch == "aarch64":
            self.variables["BOOT_MENU"] = 1
        if self.variables.get("BOOT_MENU"):
            boot_args.append(f"menu=on,splash-time={self.variables.get('BOOT_MENU_TIMEOUT', '5000')}")
        arch_supports_boot_order = (
            0 if self.variables.get("UEFI") or is_arm(arch) or is_riscv(arch) or is_s390x(arch) else 1
        )
        if arch_supports_boot_order:
            if self.variables.get("PXEBOOT"):
                boot_args.append("once=n" if self.variables["PXEBOOT"] == "once" else "n")
            elif self.variables.get("BOOTFROM"):
                boot_args.append(f"order={self.variables['BOOTFROM']}")
            else:
                boot_args.append("once=d")
        if boot_args:
            builder.static_param("boot", ",".join(boot_args))

        if not self.variables.get("UEFI") and self.variables.get("BIOS"):
            builder.static_param("bios", self.variables["BIOS"])

        for attr in ("KERNEL", "INITRD", "APPEND"):
            if self.variables.get(attr):
                builder.static_param(attr.lower(), self.variables[attr])

    def _add_input(self, builder: QemuBuilder, arch: str, *, use_usb_kbd: bool) -> None:
        if not self.variables.get("QEMU_NO_TABLET") and not self._profile_has("usb"):
            tablet_dev = (
                "nec-usb-xhci"
                if (self.variables.get("OFW") or arch == "aarch64")
                else ("virtio-tablet" if is_s390x(arch) else "qemu-xhci")
            )
            builder.static_param("device", tablet_dev)
            if not is_s390x(arch):
                builder.static_param("device", "usb-tablet")

        if use_usb_kbd:
            builder.static_param("device", "usb-kbd")
        keyboard_default = (
            self.variables.get("QEMU_VIRTIO_KEYBOARD") if "QEMU_VIRTIO_KEYBOARD" in self.variables else is_s390x(arch)
        )
        if keyboard_default and not self._profile_has("input"):
            builder.static_param("device", "virtio-keyboard")
        if self.variables.get("FIDO2"):
            builder.static_param("device", "canokey,file=canokey")

    def _add_audio_and_fdc(self, builder: QemuBuilder, arch: str) -> None:
        if not is_s390x(arch):
            if requires_audiodev(self.qemu_version):
                audiodev = str(self.variables.get("QEMU_AUDIODEV") or "intel-hda")
                audiobackend = str(self.variables.get("QEMU_AUDIOBACKEND") or "none")
                builder.static_param("audiodev", f"{audiobackend},id=snd0")
                if audiodev == "intel-hda":
                    builder.static_param("device", audiodev)
                    audiodev = "hda-output"
                builder.static_param("device", f"{audiodev},audiodev=snd0")
            else:
                soundhw = str(self.variables.get("QEMU_SOUNDHW") or "hda")
                builder.static_param("soundhw", soundhw)

        if is_ppc(arch) or (is_x86(arch) and not self.variables.get("QEMU_NO_FDC_SET")):
            builder.static_param("global", "isa-fdc.fdtypeA=none")

    def _add_base_hardware(self, builder: QemuBuilder) -> None:
        if self.variables.get("QEMURAM"):
            builder.static_param("m", self.variables["QEMURAM"])
        if self.variables.get("QEMUMACHINE"):
            builder.static_param("machine", self.variables["QEMUMACHINE"])
        if self.variables.get("QEMUCPU"):
            builder.static_param("cpu", self.variables["QEMUCPU"])
        if self.variables.get("OFFLINE_SUT"):
            builder.static_param("net", "none")
        if self.variables.get("QEMU_HUGE_PAGES_PATH"):
            builder.static_param("mem-prealloc")
            builder.static_param("mem-path", self.variables["QEMU_HUGE_PAGES_PATH"])
        if self.variables.get("QEMU_BALLOON_TARGET"):
            builder.static_param("device", "virtio-balloon,deflate-on-oom=on")

    def _add_smbios_and_nbf(self, builder: QemuBuilder) -> None:
        if self.variables.get("QEMU_SMBIOS"):
            builder.static_param("smbios", self.variables["QEMU_SMBIOS"])

        if self.variables.get("LAPTOP"):
            topdir = Path(__file__).resolve().parents[2]
            laptop_path = topdir / "dmidata" / str(self.variables["LAPTOP"])
            for f in sorted(laptop_path.glob("*.bin")):
                builder.static_param("smbios", f"file={f}")

        if self.variables.get("NBF"):
            if not self.variables.get("WORKER_HOSTNAME"):
                msg = "Need variable WORKER_HOSTNAME\n"
                raise RuntimeError(msg)
            ipxe_binary = "ipxe-x86_64.efi" if self.variables.get("UEFI") else "ipxe.lkrn"
            ipxe_path = Path(f"/usr/share/ipxe/{ipxe_binary}")
            kernel_path = str(ipxe_path) if ipxe_path.exists() else f"/usr/share/qemu/{ipxe_binary}"
            builder.static_param("kernel", kernel_path)
            try:
                worker_ip = socket.gethostbyname(str(self.variables["WORKER_HOSTNAME"]))
            except OSError as err:
                msg = "Unable to determine worker IP from WORKER_HOSTNAME\n"
                raise RuntimeError(msg) from err
            builder.static_param(
                "append",
                f"dhcp && sanhook iscsi:{worker_ip}::3260:1:{self.variables['NBF']}",
                no_quotes=True,
            )

    def _add_display_and_consoles(self, builder: QemuBuilder) -> None:
        if self.variables.get("VNC"):
            builder.with_vnc(self.variables["VNC"], self.variables.get("VNC_EXTRA_VARS"))
            if self.variables.get("VNCKB"):
                builder.static_param("k", self.variables["VNCKB"])

        virtio_consoles = virtio_console_names(self.variables)
        if virtio_consoles:
            if not self._profile_has("virtio-serial"):
                builder.static_param("device", "virtio-serial")
            for name in virtio_consoles:
                builder.static_param("chardev", [f"pipe,id={name},path={name},logfile={name}.log,logappend=on"])
                builder.static_param("device", [f"virtconsole,chardev={name},name=org.openqa.console.{name}"])

        builder.with_qmp("qmp_socket")
        builder.static_param("S")

        if self.variables.get("QEMU_APPEND"):
            self._apply_qemu_append(builder, self.variables["QEMU_APPEND"])

    @staticmethod
    def _apply_qemu_append(builder: QemuBuilder, qemu_append: object) -> None:
        """Append extra QEMU options, keeping a multi-word append value as one argument."""
        for chunk in str(qemu_append).split(" -"):
            part = chunk.rstrip()
            match = re.match(r"append\s+(.*)\Z", part, re.DOTALL)
            if match:
                builder.static_param("append", match.group(1), no_quotes=True)
                continue
            parts = part.split()
            if parts:
                builder.static_param(*parts)
            else:
                builder.static_param()

    def _build_cmdline(
        self,
        builder: QemuBuilder,
        basedir: Path,
        settings: dict[str, object],
        *,
        use_usb_kbd: bool,
    ) -> list[str]:
        """Assemble all QEMU parameters and generate the final command line."""
        arch = str(self.variables.get("ARCH") or "")
        if (
            self.can_handle({"function": "snapshots", "no_warn": True})
            and str(self.variables.get("QEMU_VIDEO_DEVICE") or "") != "virtio-vga-gl"
        ):
            builder.static_param("only-migratable")
        self._apply_hwprofile(builder)
        if not self._profile_has("graphics"):
            add_graphics_backend(builder, self.variables, int(self.xres), int(self.yres))

        self._add_audio_and_fdc(builder, arch)
        self._add_base_hardware(builder)
        self._add_network_devices(builder, basedir, settings)

        if self.variables.get("QEMU_VIRTIO_RNG", 1) and not self._profile_has("rng"):
            rngdev = "virtio-rng" if is_s390x(arch) else "virtio-rng-pci"
            builder.static_param("object", "rng-random,filename=/dev/urandom,id=rng0")
            builder.static_param("device", f"{rngdev},rng=rng0")

        self._add_smbios_and_nbf(builder)
        tpm_setup(builder, self.variables)
        self._add_boot(builder, arch)
        self._add_input(builder, arch, use_usb_kbd=use_usb_kbd)

        builder.with_smp(self.variables)
        builder.with_numa(self.variables)

        if os.access("/dev/kvm", os.R_OK) and not self.variables.get("QEMU_NO_KVM"):
            builder.static_param("enable-kvm")
        builder.static_param("no-shutdown")
        self._add_display_and_consoles(builder)
        return builder.cmdline()

    def _start_process_and_wiring(self, cmdline: list[str], settings: dict[str, object]) -> None:
        """Spawn the QEMU process, connect QMP, and set up consoles and networking."""
        create_virtio_console_fifos(self.variables)
        self.qemupipe = self.proc.exec_qemu(cmdline)
        if self.variables.get("QEMU_ONLY_EXEC"):
            log.fctinfo("Not connecting to QEMU as requested by QEMU_ONLY_EXEC")
            return
        self.qmpsocket = self.proc.connect_qmp()
        self.handle_qmp_command({"execute": "qmp_capabilities"})

        vncport = 5900 + int(self.variables.get("VNC") or 0)
        self.console_registry.add_console(
            "sut",
            {
                "hostname": "localhost",
                "connect_timeout": 3,
                "port": vncport,
                "description": "QEMU's VNC",
            },
            class_name="vnc-base",
        )
        self.console_registry.attach(self)
        try:
            ret = self.select_console({"testapi_console": "sut"})
            if isinstance(ret, dict) and ret.get("error"):
                log.fctinfo(f"VNC port details:\n{osutils.port_details(vncport)}")
                msg = str(ret["error"])
                raise RuntimeError(msg)
        except LegacyConsoleError:
            pass

        if self.variables.get("NICTYPE") == "tap":
            num_networks = settings["count"]
            self.allocated_networks = num_networks
            self.allocated_tap_devices = list(settings["tapdev"])
            self.allocated_vlan_tags = list(settings["nicvlan"])
            for i in range(num_networks):
                self._dbus_call("set_vlan", settings["tapdev"][i], settings["nicvlan"][i])
            if self.variables.get("OVS_DEBUG") == 1:
                _status, output = self._dbus_call("show")
                log.diag("Open vSwitch networking status:")
                log.diag(output or "")

        if self.variables.get("DELAYED_START"):
            log.diag("DELAYED_START set, not starting CPU, waiting for resume_vm()")
        else:
            log.diag("Start CPU")
            self.handle_qmp_command({"execute": "cont"})

        self.select_read.add(self.qemupipe, "qemu::start_qemu::qemu_pipe")
        self.select_write.add(self.qemupipe, "qemu::start_qemu::qemu_pipe")
