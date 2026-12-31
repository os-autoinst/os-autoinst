# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH IUCV console mirroring consoles/sshIucvconn.pm."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, override

from os_autoinst import log
from os_autoinst import vars as runtime_vars
from os_autoinst.console.network_console import NetworkConsole

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend

ZVM_GUEST_PATTERN = re.compile(r"(.*?)\..*$")


class SshIucvconn(NetworkConsole):
    """Track a z/VM guest serial connection over SSH."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create an iucvconn console without open connections."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self._ttychan: object = None
        self._ttyconn: object = None

    def connect_remote(self, args: dict[str, object]) -> None:
        """Start agetty and iucvconn on the SUT over two SSH connections."""
        hostname = args.get("hostname")
        port = self.ssh_port(args)
        zvm_guest = runtime_vars.get_var("ZVM_GUEST")
        match = ZVM_GUEST_PATTERN.match(str(zvm_guest)) if zvm_guest is not None else None
        zvmguest = match.group(1) if match else None

        ttyconn = self.backend.new_ssh_connection(
            hostname=hostname, password=args.get("password"), username="root", port=port
        )
        chan = ttyconn.channel() or ttyconn.die_with_error()
        chan.blocking(0)
        chan.pty(1)
        if not chan.exec("smart_agetty hvc0"):
            log.fctwarn(
                'Unable to execute "smart_agetty hvc0" at this point: '
                + (ttyconn.error_string() or "unknown SSH error")
            )

        self._ttychan = chan
        self._ttyconn = ttyconn

        ssh, serialchan = self.backend.start_ssh_serial(
            hostname=hostname, password=args.get("password"), username="root", port=port
        )
        log.diag(f"ssh iucvconn: grabbing serial console for guest: {zvmguest}")
        ssh.blocking(1)
        if not serialchan.exec(f"iucvconn {zvmguest} lnxhvc0"):
            log.fctwarn(
                "ssh iucvconn: unable to grab serial console at this point: "
                + (ssh.error_string() or "unknown SSH error")
            )
        ssh.blocking(0)

    def kill_ssh(self) -> None:
        """Stop the serial SSH connection on reconnect."""
        self.backend.stop_ssh_serial()

    @override
    def screen(self) -> None:
        """Return no screen; this console only tracks the connection."""
