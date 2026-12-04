# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Console interface mirroring consoles/console.pm."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend


class Console:
    """Base class for user interfaces between os-autoinst and the SUT."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create a console with its testapi name and configuration."""
        self.testapi_console = testapi_console
        self.args: dict[str, object] = dict(args or {})
        self.activated = False
        self._backend = backend
        self.console_hotkey = "alt-f" if (variables or {}).get("VIRSH_VMM_FAMILY") == "hyperv" else "ctrl-alt-f"

    @property
    def backend(self) -> Backend | None:
        """The backend this console talks to."""
        return self._backend

    @backend.setter
    def backend(self, value: Backend) -> None:
        self._backend = value

    def init(self) -> None:
        """Initialise subclass state."""

    def reset(self) -> None:
        """Mark the console as deactivated after a SUT reboot."""
        self.activated = False

    def screen(self) -> object:
        """Return the screen object of this console."""
        msg = f"screen needs to be implemented in subclasses - {type(self).__name__} does not\n"
        raise NotImplementedError(msg)

    def trigger_select(self) -> None:
        """Run after a successful activation."""

    def select(self) -> object:
        """Activate the console if needed and return True when activation happened."""
        activated = None
        if not self.activated:
            ret = self.activate()
            if ret:
                return ret
            self.activated = True
            activated = True
        self.trigger_select()
        return activated

    def activate(self) -> object:
        """Activate the console connection."""

    def disable(self) -> None:
        """Disable the console connection."""

    def is_serial_terminal(self) -> bool:  # ruff: ignore[no-self-use]
        """Return whether this console is a text serial terminal."""
        return False

    def set_args(self, **args: object) -> None:
        """Update console arguments."""
        self.args.update(args)

    def set_tty(self, tty: int) -> None:
        """Set the virtual terminal number used by console hotkeys."""
        self.args["tty"] = tty

    def console_key(self) -> str | None:
        """Return the hotkey that selects this console's tty."""
        if not self.console_hotkey or not self.args.get("tty"):
            return None
        return f"{self.console_hotkey}{self.args['tty']}"
