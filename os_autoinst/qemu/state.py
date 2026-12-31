# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Serialisation and snapshot state for the QEMU process wrapper."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from os_autoinst import log

if TYPE_CHECKING:
    from os_autoinst.qemu.proc import Proc
    from os_autoinst.qemu.snapshot import Snapshot

STATE_FILE = "qemu_state.json"


class StateMixin:
    """Save, load and revert the structured QEMU state."""

    def revert_to_snapshot(self, name: str) -> Snapshot:
        """Revert all drives and the snapshot chain to a named snapshot."""
        snapshot = self.snapshot_conf.revert_to_snapshot(name)

        def revert(drive: object) -> None:
            deleted = self.blockdev_conf.revert_to_snapshot(drive, snapshot)
            for file_name in deleted:
                log.diag(f"Unlinking {file_name}")
                Path(file_name).unlink(missing_ok=True)

        self.blockdev_conf.for_each_drive(revert)
        self.init_blockdev_images()
        return snapshot

    def serialise_state(self) -> str:
        """Return the structured QEMU state as JSON."""
        return json.dumps({
            "blockdev_conf": self.blockdev_conf.to_map(),
            "controller_conf": self.controller_conf.to_map(),
            "snapshot_conf": self.snapshot_conf.to_map(),
        })

    def save_state(self) -> Proc:
        """Save the structured QEMU state to qemu_state.json."""
        if self.has_state():
            log.fctinfo(f"Saving QEMU state to {STATE_FILE}")
            Path(STATE_FILE).write_text(self.serialise_state(), encoding="utf-8")
        else:
            log.fctinfo("Refusing to save an empty state file to avoid overwriting a useful one")
        return self

    def deserialise_state(self, text: str) -> Proc:
        """Load the structured QEMU state from JSON text."""
        state_map = json.loads(text)
        self.snapshot_conf.from_map(state_map["snapshot_conf"])
        self.controller_conf.from_map(state_map["controller_conf"])
        self.blockdev_conf.from_map(state_map["blockdev_conf"], self.controller_conf, self.snapshot_conf)
        return self

    def load_state(self) -> Proc:
        """Load the structured QEMU state from qemu_state.json."""
        if self.has_state():
            msg = "Trying to load state on top of existing state"
            raise RuntimeError(msg)
        return self.deserialise_state(Path(STATE_FILE).read_text(encoding="utf-8"))

    def has_state(self) -> bool:
        """Return whether any structured QEMU state exists."""
        return any(params.has_state() for params in self.mut_params)
