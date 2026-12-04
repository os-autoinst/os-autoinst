# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Text-only serial console mirroring consoles/serial_screen.pm."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, override

from os_autoinst.console.base import Console

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend

ERR_UNSUPPORTED_KEY = (
    "Virtio terminal and svirt serial terminal do not support send_key. "
    "Use type_string (possibly with an ANSI/XTERM escape sequence), "
    "or switch to a console which sends key presses, not terminal codes."
)


class SerialScreen(Console):
    """Text-only serial console interface for serial terminals."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Initialise a serial screen console with testapi name and configuration."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self.fd_read: int | None = None
        self.fd_write: int | None = None
        self.carry_buffer = ""

    @override
    def is_serial_terminal(self) -> bool:
        """Return True indicating this console is a serial terminal."""
        return True

    @override
    def screen(self) -> object:
        """Return the screen object for this console."""
        return self

    def send_key(self, args: dict[str, object]) -> None:
        """Forward ret key to type_string, rejecting other keys."""
        key = args.get("key")
        if key != "ret":
            raise RuntimeError(ERR_UNSUPPORTED_KEY)
        self.type_string({"text": "\n"})

    def hold_key(self, _args: dict[str, object]) -> None:  # ruff: ignore[no-self-use]
        """Raise error as serial terminals do not support hold_key."""
        raise RuntimeError(ERR_UNSUPPORTED_KEY)

    def release_key(self, _args: dict[str, object]) -> None:  # ruff: ignore[no-self-use]
        """Raise error as serial terminals do not support release_key."""
        raise RuntimeError(ERR_UNSUPPORTED_KEY)

    def type_string(self, args: dict[str, object]) -> None:
        """Write string to the serial terminal file descriptor."""
        text = str(args.get("text") or "")
        term = args.get("terminate_with")
        if term == "ETX":
            text += "\x03"
        elif term == "EOT":
            text += "\x04"
        fd = self.fd_write
        if fd is not None:
            os.write(fd, text.encode("utf-8"))

    def read_until(
        self,
        regexp: object,
        timeout: float,
        **kwargs: object,
    ) -> dict[str, object]:
        """Wait for a pattern on the serial terminal via the backend."""
        if self.backend is not None:
            return self.backend.wait_serial({"regexp": regexp, "timeout": timeout, **kwargs})
        return {"matched": False, "string": ""}
