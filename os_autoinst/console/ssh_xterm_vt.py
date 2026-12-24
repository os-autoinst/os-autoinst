# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH xterm console mirroring consoles/sshXtermVt.pm."""

from __future__ import annotations

import socket
import time
from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst import vars as runtime_vars
from os_autoinst.console.local_xvnc import LocalXvnc
from os_autoinst.console.network_console import NetworkConsole
from os_autoinst.testapi_vars import get_password

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend

DEFAULT_WAIT_TIMEOUT = 120
DEFAULT_SSH_PORT = 22
SOCKET_TIMEOUT = 1

_sleep = time.sleep
_now = time.time


def _ssh_port_open(hostname: str, port: int) -> bool:
    """Return whether a TCP connection to the SSH port succeeds."""
    try:
        connection = socket.create_connection((hostname, port), timeout=SOCKET_TIMEOUT)
    except OSError:
        return False
    connection.close()
    return True


class SshXtermVt(LocalXvnc, NetworkConsole):
    """SSH terminal shown in a local Xvnc window."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create an SSH xterm console."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)

    def activate(self) -> None:
        """Start the local display and open the SSH terminal window."""
        super().activate()

        hostname = self.args.get("hostname")
        if not hostname:
            msg = "we need a hostname to ssh to"
            raise RuntimeError(msg)
        password = self.args.get("password") or get_password()
        username = self.args.get("username") or "root"
        port = self.ssh_port(self.args)
        sshcommand = self.ssh_command(username, str(hostname), port, self.args.get("gui"))
        serial = self.args.get("serial")

        timeout = runtime_vars.get_var("SSH_XTERM_WAIT_SUT_ALIVE_TIMEOUT")
        if timeout is None:
            timeout = DEFAULT_WAIT_TIMEOUT
        if not self.wait_for_ssh_port(str(hostname), timeout=timeout, port=port):
            log.diag(f"{hostname} does not seems to have an active SSH server. Continuing anyway.")
        self.callxterm(sshcommand, f"ssh:{self.testapi_console}")

        if serial:
            ssh, serialchan = self.backend.start_ssh_serial(
                hostname=hostname,
                password=password,
                username="root",
                port=port,
            )
            log.diag("ssh xterm vt: grabbing serial console")
            ssh.blocking(1)
            if not serialchan.exec(serial):
                log.fctwarn(
                    "ssh xterm vt: unable to grab serial console at this point: "
                    + (ssh.error_string() or "unknown SSH error")
                )
            ssh.blocking(0)

    @staticmethod
    def wait_for_ssh_port(hostname: str, *, timeout: object = None, port: object = None) -> bool:
        """Wait until the SSH port on the SUT accepts TCP connections."""
        wait_timeout = DEFAULT_WAIT_TIMEOUT if timeout is None else float(timeout)
        wait_port = DEFAULT_SSH_PORT if port is None else int(port)

        log.diag(f"Wait for SSH on host {hostname} (timeout: {wait_timeout})")

        if wait_timeout <= 0:
            wait_timeout = 1
        endtime = _now() + wait_timeout
        while _now() < endtime:
            if _ssh_port_open(hostname, wait_port):
                return True
            _sleep(1)
        return False

    def kill_ssh(self) -> None:
        """Stop the serial SSH connection on reconnect."""
        self.backend.stop_ssh_serial()
