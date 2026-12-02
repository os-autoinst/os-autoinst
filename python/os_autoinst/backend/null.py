# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""No-op backend mirroring backend/null.pm."""

from __future__ import annotations

from typing import override

from os_autoinst.backend.base import Backend

__all__ = ["NullBackend"]


class NullBackend(Backend):
    """Backend that does nothing, for jobs that only exercise the orchestrator."""

    @override
    def do_start_vm(self, *_args: object) -> dict[str, object]:
        """Return an empty start result, as the Perl does."""
        return {}

    @override
    def do_stop_vm(self, *_args: object) -> None:
        """Do nothing when stopping the VM."""

    @override
    def do_extract_assets(self, *_args: object) -> None:
        """Do nothing when extracting assets."""

    def run_cmd(self, *_args: object) -> None:
        """Do nothing for a command in the SUT."""

    @override
    def can_handle(self, *_args: object) -> None:
        """Do nothing; the null backend handles no optional feature."""

    @override
    def is_shutdown(self, *_args: object) -> int:
        """Report the VM as shut down, like the Perl's constant 1."""
        return 1

    def stop_serial_grab(self, *_args: object) -> None:
        """Do nothing when stopping the serial grab."""
