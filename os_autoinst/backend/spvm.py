# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""NovaLink (spvm) backend mirroring backend/spvm.pm."""

from __future__ import annotations

from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.svirt_commands import CommandMixin
from os_autoinst.backend.virt import VirtBackend

if TYPE_CHECKING:
    from os_autoinst.backend.svirt_ssh import SshChannel, SshSession
    from os_autoinst.console.registry import ConsoleRegistry

__all__ = ["SPVM_CONSOLE", "SPVM_CONSOLE_CLASS", "SpvmBackend"]

SPVM_CONSOLE = "novalink-ssh"
SPVM_CONSOLE_CLASS = "consoles::sshXtermVt"
DEFAULT_USERNAME = "root"
_MISSING = object()


def _variable(variables: dict[str, object], name: str, default: object = _MISSING) -> object:
    """Return a variable with Perl's '//' semantics, dying when it has no default."""
    value = variables.get(name)
    if value is not None:
        return value
    if default is not _MISSING:
        return default
    msg = f"Need variable '{name}'"
    raise BackendError(msg)


class SpvmBackend(CommandMixin, VirtBackend):
    """Backend that drives a NovaLink LPAR through the ssh-xterm console."""

    def __init__(
        self,
        variables: dict[str, object] | None = None,
        *,
        registry: ConsoleRegistry | None = None,
    ) -> None:
        """Initialise the backend and require WORKER_HOSTNAME like the Perl constructor."""
        vars_dict = variables if variables is not None else {}
        _variable(vars_dict, "WORKER_HOSTNAME")
        super().__init__(vars_dict, registry=registry)
        self._cached_ssh_connections: dict[str, SshSession] = {}
        self._serial_ssh: SshSession | None = None
        self._serial_channel: SshChannel | None = None

    @staticmethod
    def get_ssh_credentials(*_args: object) -> dict[str, object]:
        """Return no implicit credentials; run_cmd passes them explicitly."""
        return {}

    def do_start_vm(self, *_args: object) -> dict[str, object]:
        """Truncate the serial file and register the only console, as the Perl does."""
        self.truncate_serial_file()
        hostname = _variable(self.variables, "NOVALINK_HOSTNAME")
        password = _variable(self.variables, "NOVALINK_PASSWORD")
        self.console_registry.add_console(
            SPVM_CONSOLE,
            {
                "hostname": hostname,
                "password": password,
                "username": _variable(self.variables, "NOVALINK_USERNAME", DEFAULT_USERNAME),
                "persistent": 1,
                "log": _variable(self.variables, "HARDWARE_CONSOLE_LOG", 0),
            },
            SPVM_CONSOLE_CLASS,
        )
        self.console_registry.attach(self)
        return {}

    def do_stop_vm(self, *_args: object) -> dict[str, object]:
        """Stop the serial grab and deactivate the NovaLink console."""
        self.stop_serial_grab()
        self.deactivate_console({"testapi_console": SPVM_CONSOLE})
        return {}

    def run_cmd(self, cmd: str, hostname: str | None = None, password: str | None = None) -> int:
        """Run cmd on the NovaLink host over ssh, defaulting to the configured credentials."""
        host = hostname if hostname is not None else self.variables.get("NOVALINK_HOSTNAME")
        secret = password if password is not None else self.variables.get("NOVALINK_PASSWORD")
        username = _variable(self.variables, "NOVALINK_USERNAME", DEFAULT_USERNAME)
        log.log_call(
            "cmd",
            cmd,
            "username",
            username,
            "password",
            secret,
            "hostname",
            host,
            "keep_open",
            0,
            masked=[secret] if secret else [],
        )
        return self.run_ssh_cmd(cmd, username=username, password=secret, hostname=host, keep_open=False)

    def can_handle(self, _args: object = None) -> None:
        """Return nothing; the Perl backend claims no optional feature."""

    def is_shutdown(self, *_args: object) -> int:
        """Return the exit status of the pvmctl query that proves the LPAR is not running."""
        lpar_id = _variable(self.variables, "NOVALINK_LPAR_ID")
        return self.run_cmd(f"! pvmctl  lpar list -i id={lpar_id} | grep  'not a'")

    def power(self, args: dict[str, object]) -> int:
        """Power the LPAR on, off or reset, rejecting any other action."""
        action = args.get("action")
        lpar_id = _variable(self.variables, "NOVALINK_LPAR_ID")
        commands = {
            "on": f"pvmctl lpar power-on -i id={lpar_id} --bootmode norm",
            "off": f"pvmctl lpar power-off -i id={lpar_id} --hard",
            "reset": f"pvmctl lpar restart -i id={lpar_id}",
        }
        command = commands.get(action) if isinstance(action, str) else None
        if command is None:
            msg = f"Unknown power action {action}"
            raise BackendError(msg)
        return self.run_cmd(command)
