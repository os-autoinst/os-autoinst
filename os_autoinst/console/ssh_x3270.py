# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH 3270 console mirroring consoles/sshX3270.pm."""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

from os_autoinst import vars as runtime_vars
from os_autoinst.console.local_xvnc import LocalXvnc
from os_autoinst.console.network_console import NetworkConsole
from os_autoinst.testapi_vars import get_password

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend

PASSWORD_PROMPT = re.compile(r"[Pp]assword:")
PROMPT_ATTEMPTS = range(-9, 1)

_sleep = time.sleep


class SshX3270(LocalXvnc, NetworkConsole):
    """SSH connection driven through an x3270 terminal window."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create an SSH x3270 console."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)

    def activate(self) -> None:
        """Connect through x3270 and supply the password after its prompt."""
        parmfile = runtime_vars.get_var("PARMFILE")
        hostname = parmfile["Hostname"]  # type: ignore[index]
        sshcommand = self.ssh_command("root", str(hostname), self.ssh_port(self.args))
        sshpassword = get_password()

        sshcommand = "TERM=vt100 " + sshcommand
        console_info = self.new_3270_console({"vnc_backend": self})  # type: ignore[attr-defined]
        s3270 = console_info["console"]
        s3270.send_3270(f'Connect("-e {sshcommand}")')
        for attempt in PROMPT_ATTEMPTS:
            s3270.send_3270("Snap")
            result = s3270.send_3270("Snap(Ascii)")
            command_output = result["command_output"]
            print("\n".join(str(line) for line in command_output))  # ruff: ignore[print]
            if any(PASSWORD_PROMPT.search(str(line)) for line in command_output):
                break
            if attempt == 0:
                msg = "ssh password prompt timeout"
                raise RuntimeError(msg)
            _sleep(1)
        s3270.send_3270(f'String("{sshpassword}")')
        s3270.send_3270("ENTER")
