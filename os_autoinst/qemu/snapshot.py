# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Snapshot model mirroring OpenQA/Qemu/Snapshot.pm and SnapshotConf.pm."""

from __future__ import annotations

from os_autoinst.qemu.mutparams import MutParams


class Snapshot(MutParams):
    """One linear point in time that overlays and drives refer to."""

    def __init__(self, sequence: int = -1, name: str = "none") -> None:
        """Create a snapshot marker."""
        self.sequence = sequence
        self.name = name
        self.previous: Snapshot | None = None

    def equals(self, other: Snapshot) -> bool:
        """Return whether two markers identify the same snapshot."""
        return self.sequence == other.sequence

    def to_map(self) -> dict[str, object]:
        """Return a serialisable representation."""
        return {"sequence": self.sequence, "name": self.name}

    def gen_cmdline(self) -> list[str]:  # ruff: ignore[no-self-use]
        """Snapshots add no per-snapshot command line arguments."""
        return []

    def has_state(self) -> bool:
        """Return whether this marker is a real snapshot."""
        return self.sequence > -1

    def from_map(self, state_map: dict[str, object]) -> Snapshot:
        """Load fields from a serialised representation."""
        self.sequence = state_map["sequence"]
        self.name = state_map["name"]
        return self


class SnapshotConf(MutParams):
    """Linear snapshot chain used to revert drives and block devices."""

    def __init__(self) -> None:
        """Create an empty snapshot chain."""
        self.sequence = 0
        self.head = Snapshot()

    def add_snapshot(self, name: str) -> Snapshot:
        """Append a named snapshot to the chain."""
        self.sequence += 1
        snapshot = Snapshot(self.sequence, name)
        snapshot.previous = self.head
        self.head = snapshot
        return snapshot

    def get_snapshot(self, sequence: int) -> Snapshot:
        """Return the snapshot with a sequence number."""
        snapshot: Snapshot | None = self.head
        while snapshot is not None and snapshot.sequence != sequence:
            snapshot = snapshot.previous
        if snapshot is None:
            msg = f"Could not find snapshot with sequence {sequence}"
            raise ValueError(msg)
        return snapshot

    def revert_to_snapshot(self, name: str) -> Snapshot:
        """Move the chain head back to a named snapshot."""
        snapshot: Snapshot | None = self.head
        while snapshot is not None and snapshot.name != name:
            snapshot = snapshot.previous
        if snapshot is None:
            msg = f"Could not find snapshot '{name}'"
            raise ValueError(msg)
        self.head = snapshot
        return snapshot

    def gen_cmdline(self) -> list[str]:
        """Return the incoming-defer flag needed while snapshots exist."""
        return ["-incoming", "defer"] if self.head.sequence > -1 else []

    def to_map(self) -> dict[str, object]:
        """Serialise the snapshot chain oldest first."""
        snapshots: list[dict[str, object]] = []
        snapshot: Snapshot | None = self.head
        while snapshot is not None and snapshot.sequence > -1:
            snapshots.append(snapshot.to_map())
            snapshot = snapshot.previous
        snapshots.reverse()
        return {"snapshots": snapshots}

    def from_map(self, state_map: dict[str, object]) -> SnapshotConf:
        """Load a snapshot chain from serialised state."""
        for entry in state_map["snapshots"]:
            snapshot = self.add_snapshot(entry["name"])
            if entry["sequence"] != snapshot.sequence:
                msg = (
                    f"Sequence mismatch while loading '{entry['name']}' snapshot state: "
                    f"{entry['sequence']} != {snapshot.sequence}"
                )
                raise ValueError(msg)
        return self

    def has_state(self) -> bool:
        """Return whether any snapshot exists."""
        return bool(self.sequence)
