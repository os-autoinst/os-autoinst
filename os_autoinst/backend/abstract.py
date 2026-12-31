# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Abstract backend methods that each backend stage has to replace."""

from __future__ import annotations

from os_autoinst import log
from os_autoinst.backend.errors import BackendNotImplementedError


class AbstractBackend:
    """Stubs for backend-specific operations."""

    def notimplemented(self, method: str) -> None:
        """Raise for a backend-specific method this class does not implement."""
        msg = f"backend method '{method}' not implemented for class '{type(self).__name__}'"
        raise BackendNotImplementedError(msg)

    def power(self, _args: object) -> None:
        """Power the VM."""
        self.notimplemented("power")

    def insert_cd(self, _args: object = None) -> None:
        """Insert a CD."""
        self.notimplemented("insert_cd")

    def eject_cd(self, _args: object = None) -> None:
        """Eject a CD."""
        self.notimplemented("eject_cd")

    def disconnect_usb(self, _args: object = None) -> None:
        """Disconnect a USB device."""
        self.notimplemented("disconnect_usb")

    def do_start_vm(self, *_args: object) -> object:
        """Start the backend-specific VM."""
        self.notimplemented("do_start_vm")

    def do_stop_vm(self, *_args: object) -> None:
        """Stop the backend-specific VM."""
        self.notimplemented("do_stop_vm")

    def stop(self) -> None:
        """Pause or stop the VM."""
        self.notimplemented("stop")

    def cont(self) -> None:
        """Continue the VM."""
        self.notimplemented("cont")

    def can_handle(self, _args: object) -> bool:  # ruff: ignore[no-self-use]
        """Return whether this backend can handle an optional feature."""
        return False

    def do_extract_assets(self, _args: object) -> None:
        """Extract assets from the SUT."""
        self.notimplemented("do_extract_assets")

    def is_shutdown(self, *_args: object) -> int:  # ruff: ignore[no-self-use]
        """Return the shutdown state of the VM."""
        return -1

    def switch_network(self, _args: object) -> None:
        """Switch a virtual network link."""
        self.notimplemented("switch_network")

    def save_memory_dump(self, _args: object) -> None:
        """Save a memory dump."""
        self.notimplemented("save_memory_dump")

    def save_storage(self, _args: object) -> None:
        """Save storage."""
        self.notimplemented("save_storage")

    def cpu_stat(self) -> list[object]:  # ruff: ignore[no-self-use]
        """Return CPU statistics."""
        return []

    def freeze_vm(self, *_args: object) -> None:  # ruff: ignore[no-self-use]
        """Do nothing; freezing is backend-specific."""
        log.diag("ignored freeze_vm")

    def cont_vm(self, *_args: object) -> None:  # ruff: ignore[no-self-use]
        """Do nothing; continuing is backend-specific."""
        log.diag("ignored cont_vm")

    def retry_assert_screen(self, _args: dict[str, object]) -> None:
        """Continue the VM after a failed assert_screen."""
