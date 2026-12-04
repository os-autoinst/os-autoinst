# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Svirt backend mirroring backend/svirt.pm and backend/virt.pm."""

from __future__ import annotations

from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.svirt_commands import MASKED_ARG_VALUE, SERIAL_TERMINAL_LOG_PATH, CommandMixin
from os_autoinst.backend.svirt_ssh import (
    DEFAULT_SSH_PORT,
    SSH_COMMAND_TIMEOUT_S,
    SSH_CONNECT_RETRY,
    SSH_CONNECT_RETRY_INTERVAL,
    SSH_READ_BUFFER_SIZE,
    SshChannel,
    SshConnectionError,
    SshSession,
)
from os_autoinst.backend.svirt_vm import FREERDP_START_WAIT_S, MAX_FREERDP_ATTEMPTS, VmMixin
from os_autoinst.backend.virt import VirtBackend

if TYPE_CHECKING:
    from os_autoinst.console.registry import ConsoleRegistry

__all__ = [
    "DEFAULT_SSH_PORT",
    "FREERDP_START_WAIT_S",
    "MASKED_ARG_VALUE",
    "MAX_FREERDP_ATTEMPTS",
    "SERIAL_CONSOLE_DEFAULT_DEVICE",
    "SERIAL_CONSOLE_DEFAULT_PORT",
    "SERIAL_TERMINAL_DEFAULT_DEVICE",
    "SERIAL_TERMINAL_DEFAULT_PORT",
    "SERIAL_TERMINAL_LOG_PATH",
    "SERIAL_USER_TERMINAL_DEFAULT_DEVICE",
    "SERIAL_USER_TERMINAL_DEFAULT_PORT",
    "SSH_COMMAND_TIMEOUT_S",
    "SSH_CONNECT_RETRY",
    "SSH_CONNECT_RETRY_INTERVAL",
    "SSH_READ_BUFFER_SIZE",
    "SshChannel",
    "SshConnectionError",
    "SshSession",
    "SvirtBackend",
]

SERIAL_CONSOLE_DEFAULT_PORT = 0
SERIAL_CONSOLE_DEFAULT_DEVICE = "console"
SERIAL_TERMINAL_DEFAULT_PORT = 1
SERIAL_TERMINAL_DEFAULT_DEVICE = "console"
SERIAL_USER_TERMINAL_DEFAULT_PORT = 2
SERIAL_USER_TERMINAL_DEFAULT_DEVICE = "console"


class SvirtBackend(VmMixin, CommandMixin, VirtBackend):
    """Backend controlling libvirt (svirt) virtual machines over SSH."""

    def __init__(
        self,
        variables: dict[str, object] | None = None,
        *,
        registry: ConsoleRegistry | None = None,
    ) -> None:
        """Initialize the svirt backend with variables and console registry."""
        vars_dict = variables if variables is not None else {}
        if "WORKER_HOSTNAME" not in vars_dict:
            msg = "Need variable WORKER_HOSTNAME"
            raise BackendError(msg)
        super().__init__(vars_dict, registry=registry)
        self.need_delete_log = False
        self._ssh_credentials: dict[str, dict[str, object]] = {}
        self._cached_ssh_connections: dict[str, SshSession] = {}
        self._serial_ssh: SshSession | None = None
        self._serial_channel: SshChannel | None = None

    @property
    def vmm_family(self) -> str:
        """The configured hypervisor family."""
        return str(self.variables.get("VIRSH_VMM_FAMILY", "kvm"))

    @property
    def is_hyperv(self) -> bool:
        """Whether the hypervisor family is Hyper-V."""
        return self.vmm_family == "hyperv"

    @property
    def is_vmware(self) -> bool:
        """Whether the hypervisor family is VMware."""
        return self.vmm_family == "vmware"

    @property
    def vmname(self) -> str:
        """The virtual machine name from the svirt console or variable defaults."""
        try:
            return str(self.console("svirt").name)
        except Exception as err:  # ruff: ignore[blind-except]
            log.diag(f"vmname fallback: {err}")
            instance = self.variables.get("VIRSH_INSTANCE", 1)
            return f"openQA-SUT-{instance}"

    def virsh(self) -> str:
        """Return the virsh command line prefix."""
        cmd = "virsh"
        remote = self.variables.get("VMWARE_REMOTE_VMM")
        if remote:
            cmd = f"{cmd} {remote}"
        return cmd

    def get_cmdline(self) -> str:
        """Return the virsh command line for the domain."""
        return f"{self.virsh()} dominfo {self.vmname}"

    def get_ssh_credentials(self, domain: str = "default") -> dict[str, object]:
        """Return SSH credentials for target domain."""
        if not self._ssh_credentials:
            hostname = self.variables.get("VIRSH_HOSTNAME")
            if not hostname:
                msg = "Need variable VIRSH_HOSTNAME"
                raise BackendError(msg)
            password = self.variables.get("VIRSH_PASSWORD")
            if not password:
                msg = "Need variable VIRSH_PASSWORD"
                raise BackendError(msg)
            username = self.variables.get("VIRSH_USERNAME", "root")
            self._ssh_credentials = {
                "default": {
                    "hostname": str(hostname),
                    "username": str(username),
                    "password": str(password),
                }
            }
            if self.is_hyperv:
                guest = self.variables.get("VIRSH_GUEST")
                if not guest:
                    msg = "Need variable VIRSH_GUEST"
                    raise BackendError(msg)
                guest_pass = self.variables.get("VIRSH_GUEST_PASSWORD")
                if not guest_pass:
                    msg = "Need variable VIRSH_GUEST_PASSWORD"
                    raise BackendError(msg)
                self._ssh_credentials["hyperv"] = {
                    "hostname": str(guest),
                    "username": "root",
                    "password": str(guest_pass),
                }
        dom = domain or "default"
        if dom not in self._ssh_credentials:
            msg = f"Missing ssh credentials domain '{dom}'"
            raise BackendError(msg)
        return dict(self._ssh_credentials[dom])

    def get_wait_still_screen_on_here_doc_input(self, _args: dict[str, object] | None = None) -> int:
        """Return whether wait_still_screen is required for here-doc inputs."""
        return 1 if self.vmm_family in {"hyperv", "vmware"} else 0
