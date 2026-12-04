# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""QEMU command line builder for the portable subset used by the framework."""

from __future__ import annotations

from os_autoinst import osutils
from os_autoinst.qemu.proc import Proc


def is_arm(arch: str) -> bool:
    """Return whether an architecture is 32/64 bit ARM."""
    return any(token in arch for token in ("armv6", "armv7", "arm", "aarch64"))


def is_ppc(arch: str) -> bool:
    """Return whether an architecture is PowerPC."""
    return "ppc" in arch


def is_riscv(arch: str) -> bool:
    """Return whether an architecture is RISC-V 64."""
    return arch == "riscv64"


def is_s390x(arch: str) -> bool:
    """Return whether an architecture is s390x."""
    return arch == "s390x"


def is_x86(arch: str) -> bool:
    """Return whether an architecture is x86."""
    return arch in {"i586", "x86_64"}


_PARAM_WITH_VALUE = 2


class QemuBuilder:
    """Build the QEMU command line and its structured storage configuration."""

    def __init__(self, qemu_bin: str = "qemu-kvm", qemu_img_bin: str = "qemu-img") -> None:
        """Create a builder around a QEMU process."""
        self.proc = Proc(qemu_bin, qemu_img_bin)
        self.params: list[str] = []

    def static_param(self, *args: object, no_quotes: bool = False) -> QemuBuilder:
        """Append one plain QEMU parameter, mirroring Proc.static_param."""
        if not args:
            self.params.append("-")
        elif len(args) < _PARAM_WITH_VALUE:
            self.params.append(f"-{args[0]}")
        else:
            osutils.gen_params(self.params, str(args[0]), args[1], *args[2:], no_quotes=no_quotes)
        return self

    @staticmethod
    def _bootfrom(variables: dict[str, object]) -> str:
        if variables.get("BOOT_HDD_IMAGE") and not variables.get("BOOTFROM"):
            variables["BOOTFROM"] = "c"
        value = variables.get("BOOTFROM")
        if value in {"d", "cdrom"}:
            variables["BOOTFROM"] = "d"
            return "cdrom"
        if value in {"c", "disk"}:
            variables["BOOTFROM"] = "c"
            return "disk"
        if value in {"n", "net"}:
            variables["BOOTFROM"] = "n"
            return "net"
        if value:
            msg = f"unknown/unsupported boot order: {value}"
            raise ValueError(msg)
        return ""

    def with_smp(self, variables: dict[str, object]) -> QemuBuilder:
        """Add the SMP topology, keeping an unset CPU count as Perl's empty value."""
        cpus = variables.get("QEMUCPUS")
        smp: list[object] = ["" if cpus is None else cpus]
        for key, name in (
            ("QEMUSOCKETS", "sockets"),
            ("QEMUDIES", "dies"),
            ("QEMUCLUSTERS", "clusters"),
            ("QEMUCORES", "cores"),
            ("QEMUTHREADS", "threads"),
        ):
            if key in variables:
                smp.append(f"{name}={variables[key]}")
        self.static_param("smp", smp)
        return self

    def with_numa(self, variables: dict[str, object]) -> QemuBuilder:
        """Add one NUMA node per CPU when QEMU_NUMA is set."""
        if not variables.get("QEMU_NUMA"):
            return self
        cpus = int(variables["QEMUCPUS"])
        ram = int(variables["QEMURAM"])
        for index in range(cpus):
            memory = ram // cpus
            if index == 0:
                memory += ram % cpus
            self.static_param("object", f"memory-backend-ram,size={memory}m,id=m{index}")
            self.static_param("numa", [f"node,nodeid={index},memdev=m{index},cpus={index}"])
        return self

    def with_vnc(self, port: object, extra_vars: object = None) -> QemuBuilder:
        """Add the VNC display, comma-joining every whitespace-separated option like `qv`."""
        vncport = str(port) if ":" in str(port) else f":{port}"
        parts = [vncport, "share=force-shared"]
        if extra_vars is not None:
            parts.extend(str(extra_vars).split())
        self.static_param("vnc", parts)
        return self

    def with_qmp(self, socket_path: str = "qmp_socket") -> QemuBuilder:
        """Add the QMP socket chardev."""
        self.static_param(
            "chardev",
            [f"socket,path={socket_path},server=on,wait=off,id={socket_path},logfile={socket_path}.log,logappend=on"],
        )
        self.static_param("qmp", f"chardev:{socket_path}")
        return self

    def with_pci(self, controller_id: str, model: str = "pci-bridge") -> QemuBuilder:
        """Add a PCI controller."""
        self.proc.controller_conf.add_controller(model, controller_id)
        return self

    def with_nbd(
        self,
        node_name: str,
        host: str,
        port: int,
        export_name: str | None = None,
        *,
        tls: bool = False,
    ) -> QemuBuilder:
        """Add an NBD block device."""
        options = [
            "driver=nbd",
            f"node-name={node_name}",
            "server.type=inet",
            f"server.host={host}",
            f"server.port={port}",
        ]
        if export_name is not None:
            options.append(f"export={export_name}")
        if tls:
            options.append("tls-creds=tls0")
        self.static_param("blockdev", options)
        return self

    def add_controller(self, model: str, controller_id: str) -> QemuBuilder:
        """Add a controller to the structured configuration."""
        self.proc.controller_conf.add_controller(model, controller_id)
        return self

    def add_drive(self, *args: object, **kwargs: object) -> QemuBuilder:
        """Add a drive through the structured block device configuration."""
        self.proc.blockdev_conf.add_new_drive(*args, **kwargs)
        return self

    def cmdline(self) -> list[str]:
        """Return the complete QEMU command line."""
        return [
            self.proc.qemu_bin,
            *self.params,
            *self.proc.controller_conf.gen_cmdline(),
            *self.proc.blockdev_conf.gen_cmdline(),
        ]
