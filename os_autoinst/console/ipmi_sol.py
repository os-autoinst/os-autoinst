# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Serial-over-LAN console mirroring consoles/ipmiSol.pm."""

from __future__ import annotations

import os
import selectors
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time
from pathlib import Path

from os_autoinst import log
from os_autoinst.console.base import Console

IPMICONSOLE = "/usr/sbin/ipmiconsole"
TERMINATION = b"GO!\n"
RECONNECT_SLEEP_S = 1

_sleep = time.sleep


class IpmiSol(Console):
    """Stream `ipmiconsole` output into the serial file from a forked grabber."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: object = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create a SOL console with the job variables it needs for `ipmiconsole`."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self.variables = dict(variables or {})
        self.serial_pipe: int | None = None
        self.serial_pid: int | None = None

    def sol_cmdline(self) -> list[str]:
        """Return the `ipmiconsole` command line with our supermicro workarounds."""
        cmd = [IPMICONSOLE, "-h", str(self.variables.get("IPMI_HOSTNAME", ""))]
        cmd += [
            "-u",
            str(self.variables.get("IPMI_USER", "")),
            "-p",
            str(self.variables.get("IPMI_PASSWORD", "")),
        ]
        return [*cmd, "--dumponly", "-W", "nochecksumcheck"]

    def activate(self) -> None:
        """Start the serial grabber in a child process and return in the parent."""
        read_fd, write_fd = os.pipe()
        os.setpgrp()
        pid = os.fork()
        if pid:
            os.close(read_fd)
            self.serial_pipe = write_fd
            self.serial_pid = pid
            log.diag(f"started ipmiconsole {pid}")
            return
        os.close(write_fd)
        self.serial_pipe = read_fd
        self.serial_grab()
        os._exit(0)

    def serial_grab(self) -> None:
        """Copy console lines into the serial file until the parent terminates us."""
        console = self.spawn_console()
        selector = selectors.DefaultSelector()
        selector.register(console.stdout, selectors.EVENT_READ)
        selector.register(self.serial_pipe, selectors.EVENT_READ)
        while True:
            for key, _events in selector.select():
                if key.fileobj is console.stdout:
                    line = console.stdout.readline()
                    if not line:
                        console = self.reconnect(console, selector)
                        continue
                    with Path(str(self.args["serialfile"])).open("ab") as serial:
                        serial.write(line)
                else:
                    self.terminate(console)
                    return

    def spawn_console(self) -> subprocess.Popen[bytes]:
        """Start `ipmiconsole` with its output connected to a pipe."""
        return subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            self.sol_cmdline(), stdout=subprocess.PIPE
        )

    def reconnect(self, console: subprocess.Popen[bytes], selector: selectors.BaseSelector) -> subprocess.Popen[bytes]:
        """Replace a dead `ipmiconsole` and keep watching its replacement."""
        selector.unregister(console.stdout)
        pid = console.pid
        console.stdout.close()
        console.wait()
        log.diag(f"SOL failed, reconnecting [{pid}]")
        _sleep(RECONNECT_SLEEP_S)
        replacement = self.spawn_console()
        selector.register(replacement.stdout, selectors.EVENT_READ)
        return replacement

    @staticmethod
    def terminate(console: subprocess.Popen[bytes]) -> None:
        """Stop `ipmiconsole` and reap it."""
        console.terminate()
        console.stdout.close()
        console.wait()

    def disable(self) -> int | None:
        """Tell the grabber to terminate and reap it."""
        if self.serial_pid is None:
            return None
        os.write(self.serial_pipe, TERMINATION)
        os.close(self.serial_pipe)
        log.diag(f"waiting for termination of ipmiconsole {self.serial_pid}")
        pid, _status = os.waitpid(self.serial_pid, 0)
        self.serial_pid = None
        return pid

    def screen(self) -> None:
        """Return nothing; the SOL console has no screen buffer of its own."""
