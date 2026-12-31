# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Drive controller model mirroring OpenQA/Qemu/ControllerConf.pm."""

from __future__ import annotations

import re

from os_autoinst.qemu.mutparams import MutParams


class DriveController(MutParams):
    """A device that provides a bus for drives to attach to."""

    def __init__(self, model: str | None = None, controller_id: str | None = None) -> None:
        """Create a controller with an optional model and id."""
        self.model = model
        self.id = controller_id

    def gen_cmdline(self) -> list[str]:
        """Return the -device arguments for this controller."""
        return ["-device", f"{self.model},id={self.id}"]

    def to_map(self) -> dict[str, object]:
        """Serialise model and id."""
        return {"model": self.model, "id": self.id}

    def has_state(self) -> bool:
        """Return whether a model is set."""
        return self.model is not None


class ControllerConf(MutParams):
    """Collection of drive controllers."""

    def __init__(self) -> None:
        """Create an empty controller collection."""
        self.controllers: list[DriveController] = []

    def add_controller(self, model: str, controller_id: str) -> DriveController:
        """Add and return a controller."""
        controller = DriveController(model, controller_id)
        self.controllers.append(controller)
        return controller

    def gen_cmdline(self) -> list[str]:
        """Return the command line arguments of every controller."""
        result: list[str] = []
        for controller in self.controllers:
            result.extend(controller.gen_cmdline())
        return result

    def get_controller(self, controller_id: str) -> DriveController | None:
        """Return the controller with an id, if any."""
        for controller in self.controllers:
            if controller.id == controller_id:
                return controller
        return None

    def get_controllers(self, pattern: str) -> list[DriveController]:
        """Return controllers whose model matches a regular expression."""
        return [controller for controller in self.controllers if re.search(pattern, controller.model or "")]

    def to_map(self) -> dict[str, object]:
        """Serialise all controllers."""
        return {"controllers": [controller.to_map() for controller in self.controllers]}

    def from_map(self, state_map: dict[str, object]) -> ControllerConf:
        """Load controllers from serialised state."""
        for entry in state_map["controllers"]:
            self.add_controller(entry["model"], entry["id"])
        return self

    def has_state(self) -> bool:
        """Return whether any controller exists."""
        return bool(self.controllers)
