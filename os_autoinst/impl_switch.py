# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compatibility handling for the retained ``OS_AUTOINST_IMPL_*`` switch."""

from __future__ import annotations

from os_autoinst import log

LEGACY = "legacy"
_WARNED: set[str] = set()


def warning_text(variable: str) -> str:
    """Return the one warning emitted for a retained legacy selection."""
    return f"{variable}='{LEGACY}' is no longer supported; running the current implementation"


def reset_legacy_warnings() -> None:
    """Forget warnings already emitted in this process; tests use this between cases."""
    _WARNED.clear()


def current(variable: str, value: str, implemented: str = "python", *, warn: bool = True) -> str:
    """Map a retained ``legacy`` selection to the implementation that now runs it."""
    if value != LEGACY:
        return value
    if warn and variable not in _WARNED:
        _WARNED.add(variable)
        log.fctwarn(warning_text(variable))
    return implemented
