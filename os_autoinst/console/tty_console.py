# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""TTY console mirroring consoles/ttyConsole.pm."""

from __future__ import annotations

from os_autoinst.console.base import Console


class TtyConsole(Console):
    """Console that selects a virtual terminal through the SUT screen."""

    def trigger_select(self) -> None:
        """Select the configured tty through the SUT screen."""
        self.screen().send_key({"key": self.console_key()})

    def screen(self) -> object:
        """Return the backend's SUT console."""
        return self.backend.console("sut")
