# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""libvirt domain XML builder mirroring consoles/sshVirtsh.pm."""

from __future__ import annotations

import re

from os_autoinst.console.virsh_errors import SshVirtshError

DOMAIN_ID_PATTERN = re.compile(r"<domain\b[^>]*\bid=['\"]([^'\"]+)['\"]")


def domain_id(config: object) -> str:
    """Return the id attribute of the libvirt domain in dumpxml output."""
    match = DOMAIN_ID_PATTERN.search(str(config))
    return match.group(1) if match else ""


def masked_xml(xml_data: str) -> str:
    """Return domain XML with graphics passwords masked for logging."""
    return re.sub(r"(passwd=')[^']*(')", r"\1[masked]\2", xml_data)


class DomainXml:
    """Builder for libvirt domain XML configurations mirroring consoles/sshVirtsh.pm."""

    def __init__(
        self,
        name: str,
        params: dict[str, object] | None = None,
    ) -> None:
        """Initialize domain XML with core parameters."""
        p = params or {}
        self.name = name
        self.vmm_family = str(p.get("vmm_family", "kvm"))
        self.vmm_type = str(p.get("vmm_type", "hvm"))
        self.arch = str(p.get("arch", ""))
        self.firmware = str(p.get("firmware", "efi"))
        self.uefi = bool(p.get("uefi"))
        self.loader = str(p.get("loader", ""))
        self.description = str(p.get("description", ""))
        raw_mem = p.get("memory")
        if not raw_mem:
            msg = "Need variable QEMURAM"
            raise SshVirtshError(msg)
        self.memory = int(raw_mem)
        raw_vcpu = p.get("vcpu")
        if not raw_vcpu:
            msg = "Need variable QEMUCPUS"
            raise SshVirtshError(msg)
        self.vcpu = int(raw_vcpu)
        self.devices: list[str] = []

    def add_pty(self, port: int = 0) -> None:
        """Add PTY console device."""
        self.devices.append(f"<console type='pty'><target type='serial' port='{port}'/></console>")

    def add_vnc(self, password: str | None = None) -> None:
        """Add VNC graphics device."""
        pw_attr = f" passwd='{password}'" if password else ""
        self.devices.append(f"<graphics type='vnc' port='-1' autoport='yes'{pw_attr}/>")

    def add_disk(
        self,
        file_path: str = "/var/lib/libvirt/images/disk.qcow2",
        dev: str = "vda",
    ) -> None:
        """Add disk device."""
        self.devices.append(
            f"<disk type='file' device='disk'><driver name='qemu' type='qcow2'/>"
            f"<source file='{file_path}'/><target dev='{dev}' bus='virtio'/></disk>"
        )

    def add_interface(self, mac: str | None = None) -> None:
        """Add user network interface."""
        mac_tag = f"<mac address='{mac}'/>" if mac else ""
        self.devices.append(f"<interface type='user'>{mac_tag}<model type='virtio'/></interface>")

    def to_string(self) -> str:
        """Render the full XML string."""
        os_attrs = f" firmware='{self.firmware}'" if self.uefi and self.vmm_family == "vmware" else ""
        arch_attr = f" arch='{self.arch}'" if self.vmm_family == "vmware" else ""
        kernel = (
            "<kernel>/usr/lib/grub2/x86_64-xen/grub.xen</kernel>"
            if self.vmm_family == "xen" and self.vmm_type == "linux"
            else ""
        )
        features = "".join(f"<{feature}/>" for feature in self._features())
        on_reboot = "  <on_reboot>destroy</on_reboot>\n" if self.vmm_family in {"xen", "kvm"} else ""
        devs = "\n    ".join(self.devices)
        return (
            f"<domain type='{self.vmm_family}'>\n"
            f"  <name>{self.name}</name>\n"
            f"  <description>{self.description}</description>\n"
            f"  <memory unit='MiB'>{self.memory}</memory>\n"
            f"  <vcpu>{self.vcpu}</vcpu>\n"
            f"  <os{os_attrs}><type{arch_attr}>{self.vmm_type}</type>{kernel}{self._loader_element()}</os>\n"
            f"  <features>{features}</features>\n"
            f"{on_reboot}"
            f"  <devices>\n    {devs}\n  </devices>\n"
            f"</domain>"
        )

    def _loader_element(self) -> str:
        """Return the UEFI loader element, or an empty string without one."""
        if not self.loader:
            return ""
        return f"<loader>{self.loader}</loader>"

    def _features(self) -> list[str]:
        """Return the libvirt CPU features required for a clean guest shutdown."""
        if self.arch == "s390x":
            return ["apic", "pae"]
        return ["acpi", "apic", "pae"]
