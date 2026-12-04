# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH serial console mirroring consoles/sshSerial.pm."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from os_autoinst import log
from os_autoinst.console.network_console import NetworkConsole
from os_autoinst.console.ssh_screen import SshScreen
from os_autoinst.testapi_vars import get_password

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend

DEFAULT_LOG_FILE = "serial_terminal.txt"
DEFAULT_PTY_COLS = 2048


class SSHSerial(NetworkConsole):
    """Simple serial terminal reached over SSH."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create an SSH serial console without an open connection."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self._ssh: object = None
        self._screen: SshScreen | None = None

    def screen(self) -> object:
        """Return the active SSH screen."""
        return self._screen

    def disable(self) -> None:
        """Close the SSH connection and forget its screen."""
        if self._ssh is None:
            return
        log.diag(f"Closing SSH connection with {self._ssh.hostname}")
        self._ssh.disconnect()
        self._ssh = None
        self._screen = None

    def activate(self) -> None:
        """Open the SSH channel, request a pty and start the remote shell."""
        hostname = self.args.get("hostname")
        if not hostname:
            msg = "we need a hostname to ssh to"
            raise RuntimeError(msg)
        password = self.args["password"] if self.args.get("password") is not None else get_password()
        username = self.args.get("username")
        if username is None:
            username = "root"
        use_ssh_agent = self.args.get("use_ssh_agent")
        if use_ssh_agent is None:
            use_ssh_agent = 0
        pty_cols = self.args.get("pty_cols")
        if pty_cols is None:
            pty_cols = DEFAULT_PTY_COLS
        port = self.ssh_port(self.args)

        log.diag(f"Connecting SSH serial console for {username}@{hostname} port {port}")

        ssh = self.backend.new_ssh_connection(
            hostname=hostname,
            password=password,
            username=username,
            use_ssh_agent=use_ssh_agent,
            port=port,
        )
        chan = ssh.channel() or ssh.die_with_error("Cannot open SSH channel")
        chan.pty("dumb", {"echo": 1}, pty_cols) or ssh.die_with_error("PTY request failed")
        chan.ext_data("merge")
        chan.shell() or ssh.die_with_error("Failed to start remote shell")
        chan.blocking(0)

        logfile = self.args.get("logfile")
        if logfile is None:
            logfile = DEFAULT_LOG_FILE
        self._screen = SshScreen(ssh_connection=ssh, ssh_channel=chan, logfile=logfile)
        self._ssh = ssh

    @override
    def is_serial_terminal(self) -> bool:
        """Return True as this console is a serial terminal."""
        return True
