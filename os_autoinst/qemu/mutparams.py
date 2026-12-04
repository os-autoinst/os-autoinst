# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Base class for mutable QEMU state mirroring OpenQA/Qemu/MutParams.pm."""

from __future__ import annotations


class MutParams:
    """Represent a piece of QEMU state that can change during a test."""

    @staticmethod
    def push_ifdef(target: list[str], prefix: str, value: object) -> None:
        """Append prefix+value when value is defined."""
        if value is not None:
            target.append(f"{prefix}{value}")

    def gen_cmdline(self) -> list[str]:
        """Return the QEMU command line arguments for this state."""
        msg = f"{type(self).__name__} has not implemented gen_cmdline"
        raise NotImplementedError(msg)

    def to_map(self) -> dict[str, object]:
        """Return a plain mapping suitable for JSON serialisation."""
        msg = f"{type(self).__name__} has not implemented to_map"
        raise NotImplementedError(msg)

    def from_map(self, state_map: dict[str, object]) -> MutParams:
        """Load state from a plain mapping."""
        msg = f"{type(self).__name__} has not implemented from_map"
        raise NotImplementedError(msg)

    def has_state(self) -> bool:
        """Return whether this object carries non-default state."""
        msg = f"{type(self).__name__} has not implemented has_state"
        raise NotImplementedError(msg)
