# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""libvirt domain XML builder mirroring consoles/sshVirtsh.pm."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET  # ruff: ignore[suspicious-xml-etree-import]

from os_autoinst.console.virsh_errors import SshVirtshError

DOMAIN_ID_PATTERN = re.compile(r"<domain\b[^>]*\bid=['\"]([^'\"]+)['\"]")
DEFAULT_PTY_DEVICE = "console"
MIN_CHANGE_ARGS = 2


def domain_id(config: object) -> str:
    """Return the id attribute of the libvirt domain in dumpxml output."""
    match = DOMAIN_ID_PATTERN.search(str(config))
    return match.group(1) if match else ""


def masked_xml(xml_data: str) -> str:
    """Return domain XML with graphics passwords masked for logging."""
    return re.sub(r"(passwd=['\"])[^'\"]*(['\"])", r"\1[masked]\2", xml_data)


def _text(value: object) -> str:
    """Return an XML attribute or text value, with missing values as empty strings."""
    return "" if value is None else str(value)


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
        self.root = self._build_root()
        self.devices = self.root.find("devices")

    def _build_root(self) -> ET.Element:
        """Build the non-device part of the domain XML."""
        root = ET.Element("domain", {"type": self.vmm_family})
        ET.SubElement(root, "name").text = self.name
        ET.SubElement(root, "description").text = self.description
        ET.SubElement(root, "memory", {"unit": "MiB"}).text = str(self.memory)
        ET.SubElement(root, "vcpu").text = str(self.vcpu)
        os_elem = ET.SubElement(root, "os", self._os_attributes())
        ET.SubElement(os_elem, "type", self._type_attributes()).text = self.vmm_type
        if self.vmm_family == "xen" and self.vmm_type == "linux":
            ET.SubElement(os_elem, "kernel").text = "/usr/lib/grub2/x86_64-xen/grub.xen"
        features = ET.SubElement(root, "features")
        for feature in self._features():
            ET.SubElement(features, feature)
        if self.vmm_family in {"xen", "kvm"}:
            ET.SubElement(root, "on_reboot").text = "destroy"
        ET.SubElement(root, "devices")
        if self.loader:
            ET.SubElement(os_elem, "loader").text = self.loader
        return root

    def _os_attributes(self) -> dict[str, str]:
        """Return the attributes of the os element."""
        return {"firmware": self.firmware} if self.uefi and self.vmm_family == "vmware" else {}

    def _type_attributes(self) -> dict[str, str]:
        """Return the attributes of the os type element."""
        return {"arch": self.arch} if self.vmm_family == "vmware" else {}

    def _features(self) -> list[str]:
        """Return the libvirt CPU features required for a clean guest shutdown."""
        if self.arch == "s390x":
            return ["apic", "pae"]
        return ["acpi", "apic", "pae"]

    def change_domain_element(self, *args: object) -> None:
        """Add, remove or change a domain element like the Perl change_domain_element."""
        if len(args) < MIN_CHANGE_ARGS:
            msg = "change_domain_element needs a tag path and a value"
            raise SshVirtshError(msg)
        parent = self.root
        elem_parent = self.root
        for tag_name in args[:-1]:
            elem = parent.find(f".//{tag_name}")
            if elem is None:
                elem = ET.SubElement(parent, str(tag_name))
            elem_parent = parent
            parent = elem
        self._change_element_value(parent, elem_parent, args[-1])

    @staticmethod
    def _change_element_value(elem: ET.Element, parent: ET.Element, value: object) -> None:
        """Remove an element, set its attributes or append text like the Perl helper."""
        if not value:
            parent.remove(elem)
        elif isinstance(value, dict):
            for key, attr_value in value.items():
                elem.set(str(key), _text(attr_value))
        else:
            elem.text = (elem.text or "") + _text(value)

    def add_pty(self, args: dict[str, object] | None = None, *, source_service: object = None) -> None:
        """Add a pty, tcp or xen console device like the Perl add_pty."""
        a = args or {}
        console = ET.SubElement(
            self.devices,
            _text(a.get("pty_dev")) or DEFAULT_PTY_DEVICE,
            {"type": _text(a.get("pty_dev_type")) or "pty"},
        )
        target_attributes = {}
        if a.get("target_type"):
            target_attributes["type"] = _text(a.get("target_type"))
        target_attributes["port"] = _text(a.get("target_port"))
        ET.SubElement(console, "target", target_attributes)
        if a.get("protocol_type"):
            ET.SubElement(console, "protocol", {"type": _text(a.get("protocol_type"))})
        if a.get("source"):
            ET.SubElement(
                console,
                "source",
                {"mode": "bind", "host": "0.0.0.0", "service": _text(source_service)},  # ruff: ignore[hardcoded-bind-all-interfaces]
            )

    def add_usb_hub(self) -> None:
        """Add the USB hub controller of Xen PV guests."""
        ET.SubElement(self.devices, "controller", {"type": "usb", "index": "0", "ports": "8"})

    def add_vnc(self, args: dict[str, object] | None = None) -> None:
        """Add a VNC graphics device like the Perl add_vnc."""
        a = args or {}
        attributes = {
            "type": "vnc",
            "port": _text(a.get("port")),
            "autoport": "no",
            "listen": "0.0.0.0",  # ruff: ignore[hardcoded-bind-all-interfaces]
            "sharePolicy": "force-shared",
        }
        if a.get("password"):
            attributes["passwd"] = _text(a.get("password"))
        graphics = ET.SubElement(self.devices, "graphics", attributes)
        ET.SubElement(graphics, "listen", {"type": "address", "address": "0.0.0.0"})  # ruff: ignore[hardcoded-bind-all-interfaces]

    def add_input(self, args: dict[str, object] | None = None) -> None:
        """Add an input device like the Perl add_input."""
        a = args or {}
        ET.SubElement(self.devices, "input", {"type": _text(a.get("type")), "bus": _text(a.get("bus"))})

    def add_interface(self, args: dict[str, object] | None = None) -> None:
        """Add an interface device like the Perl add_interface."""
        attributes = dict(args or {})
        iface_type = attributes.pop("type", "")
        interface = ET.SubElement(self.devices, "interface", {"type": _text(iface_type)})
        for tag_name, value in attributes.items():
            child = ET.SubElement(interface, str(tag_name))
            if isinstance(value, dict):
                for attr, attr_value in value.items():
                    child.set(str(attr), _text(attr_value))

    def add_disk(  # ruff: ignore[too-many-arguments]
        self,
        *,
        device: str,
        source_file: str,
        dev: str,
        bus: str,
        driver_type: str | None = None,
        driver_cache: str | None = None,
        bootorder: object = None,
    ) -> None:
        """Add a disk or cdrom device like the Perl add_disk."""
        disk = ET.SubElement(self.devices, "disk", {"type": "file", "device": device})
        if driver_type is not None:
            driver_attributes = {"name": "qemu", "type": driver_type}
            if driver_cache:
                driver_attributes["cache"] = driver_cache
            ET.SubElement(disk, "driver", driver_attributes)
        ET.SubElement(disk, "target", {"dev": dev, "bus": bus})
        ET.SubElement(disk, "source", {"file": source_file})
        if bootorder:
            ET.SubElement(disk, "boot", {"order": _text(bootorder)})

    def to_string(self) -> str:
        """Render the full XML string like XML::LibXML::Document::toString(2)."""
        ET.indent(self.root, space="  ")
        body = ET.tostring(self.root, encoding="unicode").replace(" />", "/>")
        return f'<?xml version="1.0"?>\n{body}'
