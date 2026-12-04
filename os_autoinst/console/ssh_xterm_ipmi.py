# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH IPMI xterm console mirroring consoles/sshXtermIPMI.pm."""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst import vars as runtime_vars
from os_autoinst.console.local_xvnc import LocalXvnc
from os_autoinst.console.network_console import NetworkConsole

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend

DEFAULT_MAX_RECONNECTS = 5
RECONNECT_RETRY_DELAY_S = 0.5

_sleep = time.sleep


class SshXtermIPMI(LocalXvnc, NetworkConsole):
    """IPMI serial-over-LAN terminal shown in a local Xvnc window."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create an IPMI SOL xterm console."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self.xterm_pid: int | None = None
        self.reconnects = 0

    def start_sol(self) -> None:
        """Activate the IPMI SOL console in a new xterm window."""
        command = list(self.backend.ipmi_cmdline())
        command += ["sol", "activate"]
        command_string = " ".join(command)

        try:
            self.backend.ipmitool("sol deactivate")
        except Exception as err:
            if "SOL payload already de-activated" not in str(err):
                msg = f"Unexpected IPMI response: {err}"
                raise RuntimeError(msg) from err
        self.xterm_pid = self.callxterm(command_string, f"ipmitool:{self.testapi_console}")

    def activate(self) -> None:
        """Start the local display, then the SOL connection."""
        super().activate()
        self.start_sol()
        self.reconnects = 0

    def reset(self) -> None:
        """Deactivate the SOL connection when it is active."""
        if self.activated:
            self.backend.ipmitool("sol deactivate")
            self.activated = False

    def disable(self) -> None:
        """Deactivate SOL and close the display connection."""
        self.reset()
        super().disable()

    def do_mc_reset(self) -> None:
        """Reset the management controller when the console is active."""
        if self.activated:
            self.backend.do_mc_reset()
            self.activated = False

    def current_screen(self) -> object:
        """Return the screen, reconnecting a dead SOL xterm until the limit."""
        retry = 0
        max_errs = runtime_vars.get_var("IPMI_SOL_MAX_RECONNECTS")
        if max_errs is None:
            max_errs = DEFAULT_MAX_RECONNECTS

        while True:
            ret = super().current_screen()
            if os.waitpid(self.xterm_pid, os.WNOHANG)[0] == 0:
                return ret
            self.reconnects += 1
            if self.reconnects > int(max_errs):
                msg = "Too many IPMI SOL errors"
                raise RuntimeError(msg)
            log.fctwarn(f"IPMI SOL connection died, reconnect {self.reconnects} / {max_errs}")
            _sleep(RECONNECT_RETRY_DELAY_S * retry)
            retry += 1
            self.start_sol()
