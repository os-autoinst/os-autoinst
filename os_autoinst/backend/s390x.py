# Copyright SUSE LLC
# Copyright 2009-2013 Bernhard M. Wiedemann
# SPDX-License-Identifier: GPL-2.0-or-later
"""s390x backend mirroring backend/s390x.pm."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, override

from os_autoinst.backend.base import Backend
from os_autoinst.backend.errors import BackendError

if TYPE_CHECKING:
    from os_autoinst.console.registry import ConsoleRegistry

__all__ = ["S390X_CONSOLE", "S390X_CONSOLE_CLASS", "S390xBackend"]

S390X_CONSOLE = "x3270"
S390X_CONSOLE_CLASS = "consoles::s3270"
_LOCAL_CONSOLE = re.compile(r"bootloader|worker")


class S390xBackend(Backend):
    """Backend that drives a zVM guest through the x3270 console."""

    def __init__(
        self,
        variables: dict[str, object] | None = None,
        *,
        registry: ConsoleRegistry | None = None,
    ) -> None:
        """Require the worker hostname and initialise the backend."""
        vars_dict = variables if variables is not None else {}
        if vars_dict.get("WORKER_HOSTNAME") is None:
            msg = "Need variable WORKER_HOSTNAME"
            raise BackendError(msg)
        super().__init__(vars_dict, registry=registry)

    @override
    def do_start_vm(self, *_args: object) -> object:
        """Truncate the serial file, add the x3270 console and select it."""
        self.truncate_serial_file()
        self.console_registry.add_console(S390X_CONSOLE, {}, S390X_CONSOLE_CLASS)
        self.console_registry.attach(self)
        result = self.select_console({"testapi_console": S390X_CONSOLE})
        if "error" in result:
            msg = str(result["error"])
            raise BackendError(msg)
        return 1

    @override
    def do_stop_vm(self, *_args: object) -> None:
        """Deactivate every console except the remote zVM, bootloader and worker ones."""
        for name in self.console_registry.names():
            if _LOCAL_CONSOLE.search(name):
                continue
            self.deactivate_console({"testapi_console": name})

    @override
    def check_socket(self, handle: object, *, write: bool = False) -> bool:
        """Check the command pipe after the SSH serial channel the framework lacks."""
        return super().check_socket(handle, write=write)
