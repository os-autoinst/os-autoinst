# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Virtualization backend defaults mirroring backend/virt.pm."""

from __future__ import annotations

from typing import TYPE_CHECKING

from os_autoinst.backend.base import Backend

if TYPE_CHECKING:
    from os_autoinst.console.registry import ConsoleRegistry

__all__ = ["DEFAULT_QEMUCPUS", "DEFAULT_QEMURAM", "VirtBackend", "apply_virt_defaults"]

DEFAULT_QEMURAM = 1024
DEFAULT_QEMUCPUS = 1
# backend/virt.pm uses the defined-or operator, so a value that is present but
# falsy (0, "", "0") is kept and only a missing or null one falls back.
VIRT_DEFAULTS = (("QEMURAM", DEFAULT_QEMURAM), ("QEMUCPUS", DEFAULT_QEMUCPUS))


def apply_virt_defaults(variables: dict[str, object]) -> None:
    """Fill QEMURAM and QEMUCPUS with the Perl defaults when they are undefined."""
    for name, default in VIRT_DEFAULTS:
        if variables.get(name) is None:
            variables[name] = default


class VirtBackend(Backend):
    """Backend applying the QEMURAM/QEMUCPUS defaults of backend/virt.pm."""

    def __init__(
        self,
        variables: dict[str, object] | None = None,
        *,
        registry: ConsoleRegistry | None = None,
    ) -> None:
        """Fill the virt defaults in the backend's variables before the base class runs."""
        vars_dict = variables if variables is not None else {}
        apply_virt_defaults(vars_dict)
        super().__init__(vars_dict, registry=registry)
