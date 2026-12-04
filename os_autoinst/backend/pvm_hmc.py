# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""PowerVM through the HMC over an ssh tunnel, mirroring backend/pvm_hmc.pm."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.svirt_commands import CommandMixin
from os_autoinst.backend.virt import VirtBackend
from os_autoinst.console.serial_terminal import LIBSSH2_ERROR_EAGAIN

if TYPE_CHECKING:
    from os_autoinst.backend.svirt_ssh import SshChannel, SshSession
    from os_autoinst.console.registry import ConsoleRegistry

__all__ = ["CONSOLE_CLASS", "CONSOLE_NAME", "DEFAULT_USERNAME", "PvmHmcBackend"]

CONSOLE_NAME = "powerhmc-ssh"
CONSOLE_CLASS = "consoles::sshXtermVt"
DEFAULT_USERNAME = "hscroot"
SSH_SERIAL_READ_BUFFER_SIZE = 4096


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
        self._cached_ssh_connections: dict[str, SshSession] = {}
        self._serial_ssh: SshSession | None = None
        self._serial_channel: SshChannel | None = None

    @staticmethod
    def get_ssh_credentials(_domain: str = "default") -> dict[str, object]:
        """Return no default credentials; run_cmd carries the HMC_* ones explicitly."""
        return {}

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

    def check_socket(self, handle: object, *, write: bool = False) -> bool:
        """Handle the ssh serial handle, otherwise the base command pipe."""
        return self.check_ssh_serial(handle, write=write) or super().check_socket(handle, write=write)

    def check_ssh_serial(self, handle: object, *, write: bool = False) -> bool:
        """Drain pending ssh serial data into stdout and the serial file."""
        ssh = self._serial_ssh
        channel = self._serial_channel
        if ssh is None or channel is None or handle is not channel:
            return False
        if write:
            log.fctwarn("SSH serial: setup error: socket has been wrongly selected for writing")
            return True
        while (chunk := channel.read(SSH_SERIAL_READ_BUFFER_SIZE)) is not None:
            if not chunk:
                return True
            sys.stdout.write(chunk)
            with Path(self.serialfile).open("a", encoding="utf-8") as serial:
                serial.write(chunk)
        error_code, _error_name, error_string = ssh.error()
        if error_code == LIBSSH2_ERROR_EAGAIN:
            return True
        log.fctwarn(f"ssh serial: unable to read: {error_string} (error code: {error_code}) - closing connection")
        self.stop_ssh_serial()
        return True
