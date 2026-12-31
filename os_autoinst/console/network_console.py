# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Network console base mirroring consoles/network_console.pm."""

from __future__ import annotations

from typing import TYPE_CHECKING

from os_autoinst import vars as runtime_vars
from os_autoinst.console.base import Console

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend

DEFAULT_SSH_PORT = 22


class NetworkConsole(Console):
    """Console that connects to a remote host before activation completes."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create a network console with its testapi name and configuration."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)

    def activate(self) -> object:
        """Connect the remote console and propagate backend errors."""
        try:
            result = self.connect_remote(self.args)
        except Exception as err:
            if callable(getattr(err, "rethrow", None)) and hasattr(err, "error"):
                return {"error": err.error}
            raise
        else:
            super().activate()
            return result

    def connect_remote(self, _args: dict[str, object]) -> object:  # ruff: ignore[no-self-use]
        """Connect the remote console; implemented by subclasses."""
        return None

    @staticmethod
    def ssh_port(args: dict[str, object]) -> int:
        """Return the SSH port from the console arguments, SUT_SSH_PORT or 22."""
        port = args.get("port")
        if port is None:
            port = runtime_vars.get_var("SUT_SSH_PORT")
        if port is None:
            return DEFAULT_SSH_PORT
        return int(port)
