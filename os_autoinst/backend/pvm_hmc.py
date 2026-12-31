# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""PowerVM through the HMC over an ssh tunnel, mirroring backend/pvm_hmc.pm."""

from __future__ import annotations

from typing import TYPE_CHECKING

from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.svirt_commands import CommandMixin
from os_autoinst.backend.virt import VirtBackend

if TYPE_CHECKING:
    from os_autoinst.console.registry import ConsoleRegistry

__all__ = ["CONSOLE_CLASS", "CONSOLE_NAME", "DEFAULT_USERNAME", "PvmHmcBackend"]

CONSOLE_NAME = "powerhmc-ssh"
CONSOLE_CLASS = "consoles::sshXtermVt"
DEFAULT_USERNAME = "hscroot"


class PvmHmcBackend(CommandMixin, VirtBackend):
    """The HMC through an ssh tunnel with the powerhmc-ssh console as its only console."""

    def __init__(
        self,
        variables: dict[str, object] | None = None,
        *,
        registry: ConsoleRegistry | None = None,
    ) -> None:
        """Initialise the backend and require the machine name."""
        vars_dict = variables if variables is not None else {}
        if "HMC_MACHINE_NAME" not in vars_dict:
            msg = "Need variable HMC_MACHINE_NAME"
            raise BackendError(msg)
        super().__init__(vars_dict, registry=registry)

    def do_start_vm(self, *_args: object) -> dict[str, object]:
        """Truncate the serial file and register the powerhmc-ssh console."""
        self.truncate_serial_file()
        hostname = self.variables.get("HMC_HOSTNAME")
        if not hostname:
            msg = "Need variable HMC_HOSTNAME"
            raise BackendError(msg)
        password = self.variables.get("HMC_PASSWORD")
        if not password:
            msg = "Need variable HMC_PASSWORD"
            raise BackendError(msg)
        username = self.variables.get("HMC_USERNAME")
        self.console_registry.add_console(
            CONSOLE_NAME,
            {
                "hostname": str(hostname),
                "password": str(password),
                "username": str(DEFAULT_USERNAME if username is None else username),
                "persistent": 1,
                "log": self.variables.get("HARDWARE_CONSOLE_LOG", 0),
            },
            CONSOLE_CLASS,
        )
        self.console_registry.attach(self)
        return {}

    def do_stop_vm(self, *_args: object) -> dict[str, object]:
        """Stop the serial grab and deactivate the powerhmc-ssh console."""
        self.stop_serial_grab()
        self.deactivate_console({"testapi_console": CONSOLE_NAME})
        return {}

    def run_cmd(
        self,
        cmd: str,
        hostname: str | None = None,
        password: str | None = None,
        *_args: object,
    ) -> object:
        """Run cmd on the HMC over ssh, closing the connection afterwards."""
        if hostname is None:
            hostname = self.variables.get("HMC_HOSTNAME")
        if not hostname:
            msg = "Need variable HMC_HOSTNAME"
            raise BackendError(msg)
        if password is None:
            password = self.variables.get("HMC_PASSWORD")
        if not password:
            msg = "Need variable HMC_PASSWORD"
            raise BackendError(msg)
        username = self.variables.get("HMC_USERNAME")
        return self.run_ssh_cmd(
            cmd,
            username=str(DEFAULT_USERNAME if username is None else username),
            password=str(password),
            hostname=str(hostname),
            keep_open=0,
        )

    def can_handle(self, _args: object = None) -> bool | None:  # ruff: ignore[no-self-use]
        """Return nothing: the HMC handles no optional backend feature."""
        return None

    def is_shutdown(self, *_args: object) -> object:
        """Return the exit code of the LPAR state probe run on the HMC."""
        lpar_id = self.variables.get("LPAR_ID")
        if not lpar_id:
            msg = "Need variable LPAR_ID"
            raise BackendError(msg)
        machine_name = self.variables.get("HMC_MACHINE_NAME")
        if not machine_name:
            msg = "Need variable HMC_MACHINE_NAME"
            raise BackendError(msg)
        return self.run_cmd(
            f"! lssyscfg -m {machine_name} -r lpar --filter 'lpar_ids={lpar_id}' -F state | grep -i 'not activated' -q"
        )
