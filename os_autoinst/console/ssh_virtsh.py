# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH virsh console and SUT serial console mirroring consoles/sshVirtsh.pm and sshVirtshSUT.pm."""

from __future__ import annotations

from typing import override

from os_autoinst import log
from os_autoinst import vars as runtime_vars
from os_autoinst.backend.qemu_params import OVMF_LOCATIONS
from os_autoinst.console.base import Console
from os_autoinst.console.ssh_screen import SshScreen
from os_autoinst.console.ssh_xterm_vt import SshXtermVt
from os_autoinst.console.virsh_commands import MIN_CMD_OUTPUT_PARTS, VirshCommandMixin
from os_autoinst.console.virsh_disks import DiskMixin
from os_autoinst.console.virsh_domain_xml import DomainXml, domain_id, masked_xml
from os_autoinst.console.virsh_errors import SshVirtshError
from os_autoinst.console.virsh_lifecycle import VirshLifecycleMixin
from os_autoinst.testapi_vars import get_password

__all__ = [
    "DEFAULT_HYPERVISOR_SSH_TIMEOUT",
    "DEFAULT_SERIAL_DEVICE",
    "DEFAULT_SERIAL_PORT",
    "DEFAULT_SSH_PORT",
    "MIN_CMD_OUTPUT_PARTS",
    "DomainXml",
    "SshVirtsh",
    "SshVirtshError",
    "SshVirtshSUT",
]

DEFAULT_SSH_PORT = 22
DEFAULT_SERIAL_PORT = 1
DEFAULT_SERIAL_DEVICE = "console"
DEFAULT_HYPERVISOR_SSH_TIMEOUT = 1800
UEFI_FIRMWARE_LOCATIONS_NO_SECURE_BOOT = [
    "/usr/share/qemu/ovmf-x86_64-4m-code.bin",
    "/usr/share/qemu/ovmf-x86_64-ms-code.bin",
]


class SshVirtsh(VirshLifecycleMixin, VirshCommandMixin, DiskMixin, SshXtermVt):
    """Hypervisor virsh console management object."""

    def __init__(
        self,
        testapi_console: str = "svirt",
        args: dict[str, object] | None = None,
        *,
        backend: object = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create an SshVirtsh console."""
        vars_dict = variables or {}
        super().__init__(testapi_console, args, backend=backend, variables=vars_dict)
        self.variables = vars_dict
        raw_instance = vars_dict.get("VIRSH_INSTANCE", 1)
        self.instance = int(raw_instance) if raw_instance is not None else 1
        self.name = str(self.args.get("name") or f"openQA-SUT-{self.instance}")
        self.vmm_family = str(vars_dict.get("VIRSH_VMM_FAMILY", "kvm"))
        self.vmm_type = str(vars_dict.get("VIRSH_VMM_TYPE", "hvm"))
        self.vmm_firmware = str(vars_dict.get("VIRSH_VMM_FIRMWARE", "efi"))
        self.ssh_credentials: dict[str, dict[str, object]] = {}
        self.domainxml: DomainXml | None = None
        self._init_ssh(self.args)

    @staticmethod
    def ssh_port(args: dict[str, object]) -> int:
        """Return SSH port from args defaulting to 22, ignoring SUT_SSH_PORT."""
        port = args.get("port", DEFAULT_SSH_PORT)
        return int(port) if port is not None else DEFAULT_SSH_PORT

    @override
    def activate(self) -> None:
        """Wait for the hypervisor SSH port, start Xvnc and the xterm, then build the domain XML."""
        hostname = str(self.get_ssh_credentials()["hostname"])
        timeout = runtime_vars.get_var("SVIRT_HYPERVISOR_SSH_TIMEOUT")
        if timeout is None:
            timeout = DEFAULT_HYPERVISOR_SSH_TIMEOUT
        if not self.wait_for_ssh_port(hostname, timeout=timeout, port=self.ssh_port(self.args)):
            msg = f"backend died: hypervisor host {hostname} is not reachable after {timeout} seconds"
            raise SshVirtshError(msg)
        super().activate()
        self._init_xml()

    def _init_ssh(self, args: dict[str, object]) -> None:
        """Initialize SSH credentials for the hypervisor host."""
        hostname = args.get("hostname") or self.variables.get("VIRSH_HOSTNAME")
        if not hostname:
            msg = "we need a hostname to ssh to"
            raise SshVirtshError(msg)
        username = args.get("username") or self.variables.get("VIRSH_USERNAME", "root")
        password = args.get("password") or self.variables.get("VIRSH_PASSWORD")
        self.ssh_credentials = {
            "default": {
                "hostname": str(hostname),
                "username": str(username),
                "password": str(password) if password is not None else "",
            }
        }
        if self.vmm_family == "vmware":
            vm_host = self.variables.get("VMWARE_HOST")
            vm_pass = self.variables.get("VMWARE_PASSWORD")
            if not vm_host:
                msg = "Need variable VMWARE_HOST"
                raise SshVirtshError(msg)
            if not vm_pass:
                msg = "Need variable VMWARE_PASSWORD"
                raise SshVirtshError(msg)
            self.ssh_credentials["sshVMwareServer"] = {
                "hostname": str(vm_host),
                "username": "root",
                "password": str(vm_pass),
            }

    def get_ssh_credentials(self, domain: str = "default") -> dict[str, object]:
        """Return credentials for given domain."""
        dom = domain or "default"
        if dom not in self.ssh_credentials:
            msg = f"Unknown ssh credentials domain {dom}"
            raise SshVirtshError(msg)
        return dict(self.ssh_credentials[dom])

    def ovmf_locations(self) -> list[str]:
        """Return the UEFI firmware candidates for the configured secure boot setting."""
        if self.variables.get("UEFI_SECURE_BOOT", 1):
            return list(OVMF_LOCATIONS)
        return UEFI_FIRMWARE_LOCATIONS_NO_SECURE_BOOT

    def _uefi_loader(self) -> str:
        """Return the first UEFI firmware file present on the hypervisor."""
        for firmware in self.ovmf_locations():
            if not self.run_cmd(f"test -e {firmware}"):
                return firmware
        hostname = self.variables.get("VIRSH_HOSTNAME", "")
        msg = (
            f"No UEFI firmware can be found on hypervisor '{hostname}'. "
            "Please specify UEFI or install an appropriate package."
        )
        raise SshVirtshError(msg)

    def _init_xml(self) -> DomainXml:
        """Initialize domain XML configuration."""
        openqa_hostname = self.variables.get("OPENQA_HOSTNAME", "no-webui-set")
        scenario = self.variables.get("NAME", "0-no-scenario")
        arch = str(self.variables.get("ARCH", ""))
        loader = ""
        if self.variables.get("UEFI") and arch == "x86_64" and self.vmm_family not in {"hyperv", "vmware"}:
            loader = self._uefi_loader()
        xml_builder = DomainXml(
            self.name,
            {
                "vmm_family": self.vmm_family,
                "vmm_type": self.vmm_type,
                "arch": arch,
                "firmware": self.vmm_firmware,
                "uefi": bool(self.variables.get("UEFI")),
                "loader": loader,
                "description": f"openQA WebUI: {openqa_hostname} ({self.instance}): {scenario}",
                "memory": self.variables.get("QEMURAM"),
                "vcpu": self.variables.get("QEMUCPUS"),
            },
        )
        self.domainxml = xml_builder
        return xml_builder

    def _get_xml(self) -> DomainXml:
        if self.domainxml is None:
            self._init_xml()
        return self.domainxml

    def change_domain_element(self, *args: object) -> None:
        """Add, remove or change a domain element like consoles/sshVirtsh.pm does."""
        self._get_xml().change_domain_element(*args)

    def add_pty(self, args: dict[str, object] | None = None) -> None:
        """Add a pty, tcp or xen console device like consoles/sshVirtsh.pm does."""
        self._get_xml().add_pty(args, source_service=self.variables.get("VMWARE_SERIAL_PORT"))

    def add_usb_hub(self) -> None:
        """Add the USB hub controller used by Xen PV guests."""
        self._get_xml().add_usb_hub()

    def add_vnc(self, args: dict[str, object] | None = None) -> None:
        """Add a VNC graphics device like consoles/sshVirtsh.pm does."""
        a = args or {}
        password = a.get("password") or get_password()
        self._get_xml().add_vnc({"port": a.get("port"), "password": password})

    def add_input(self, args: dict[str, object] | None = None) -> None:
        """Add an input device like consoles/sshVirtsh.pm does."""
        self._get_xml().add_input(args)

    def add_interface(self, args: dict[str, object] | None = None) -> None:
        """Add a network interface like consoles/sshVirtsh.pm does."""
        self._get_xml().add_interface(args)

    def suspend(self) -> None:
        """Suspend the VM through virsh."""
        if self.run_cmd(f"{self.virsh()} suspend {self.name}"):
            msg = "Can't suspend VM"
            raise SshVirtshError(msg)
        log.diag(f"VM {self.name} suspended")

    def resume(self) -> None:
        """Resume the VM through virsh."""
        if self.run_cmd(f"{self.virsh()} resume {self.name}"):
            msg = "Can't resume VM"
            raise SshVirtshError(msg)
        log.diag(f"VM {self.name} resumed")

    def get_remote_vmm(self) -> str:
        """Return the remote libvirt connection URL set during VMware provisioning."""
        return str(self.variables.get("VMWARE_REMOTE_VMM") or "")

    def domain_xml_string(self) -> str:
        """Return the current domain XML rendered as a string."""
        return self._get_xml().to_string()

    @staticmethod
    def _domain_id(config: object) -> str:
        """Return the id attribute of the libvirt domain in dumpxml output."""
        return domain_id(config)

    @staticmethod
    def _masked_xml(xml_data: str) -> str:
        """Return domain XML with graphics passwords masked for logging."""
        return masked_xml(xml_data)


class SshVirtshSUT(Console):
    """SUT serial console connected over SSH."""

    def __init__(
        self,
        testapi_console: str = "root-sut-serial",
        args: dict[str, object] | None = None,
        *,
        backend: object = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create an SUT serial console."""
        vars_dict = variables or {}
        super().__init__(testapi_console, args, backend=backend, variables=vars_dict)
        raw_instance = vars_dict.get("VIRSH_INSTANCE", 1)
        self.instance = int(raw_instance) if raw_instance is not None else 1
        self.libvirt_domain = str(self.args.get("libvirt_domain") or f"openQA-SUT-{self.instance}")
        self.serial_port_no = int(self.args.get("serial_port_no", DEFAULT_SERIAL_PORT))
        self.pty_dev = str(self.args.get("pty_dev", DEFAULT_SERIAL_DEVICE))
        self._screen: SshScreen | None = None
        self._ssh: object = None
        self._chan: object = None

    @override
    def is_serial_terminal(self) -> bool:
        """Return True as this is a serial terminal console."""
        return True

    def screen(self) -> object:
        """Return the active screen for this console."""
        return self._screen

    def activate(self) -> object:
        """Open serial console via SSH and initialize SshScreen."""
        backend = self.backend
        if backend is None or not hasattr(backend, "open_serial_console_via_ssh"):
            msg = "Backend does not support open_serial_console_via_ssh"
            raise SshVirtshError(msg)
        domain = self.libvirt_domain
        dev = self.pty_dev
        port = self.serial_port_no
        log.diag(f"Activate console on libvirt_domain:{domain} devname:{dev} port:{port}")
        ssh, chan = backend.open_serial_console_via_ssh(
            domain,
            devname=dev,
            port=port,
            blocking=False,
        )
        self._ssh = ssh
        self._chan = chan
        self._screen = SshScreen(ssh_connection=ssh, ssh_channel=chan)
        return None

    def disable(self) -> None:
        """Disconnect SSH and clear screen."""
        if self._ssh is not None:
            disconnect_fn = getattr(self._ssh, "disconnect", None)
            if callable(disconnect_fn):
                disconnect_fn()
            self._ssh = None
            self._chan = None
            self._screen = None

    def open_serial_console_via_ssh(
        self,
        domain: str | None = None,
        *,
        devname: str | None = None,
        port: int | None = None,
    ) -> tuple[object, object]:
        """Delegate serial console opening to backend."""
        dom = domain or self.libvirt_domain
        dev = devname if devname is not None else self.pty_dev
        p = port if port is not None else self.serial_port_no
        backend = self.backend
        if backend is not None and hasattr(backend, "open_serial_console_via_ssh"):
            return backend.open_serial_console_via_ssh(dom, devname=dev, port=p, blocking=False)
        msg = "No backend available to open serial console via ssh"
        raise SshVirtshError(msg)
