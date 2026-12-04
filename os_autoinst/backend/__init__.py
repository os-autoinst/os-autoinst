# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Python backend framework for os-autoinst."""

from os_autoinst.backend.base import Backend
from os_autoinst.backend.qemu import QemuBackend

__all__ = ["Backend", "QemuBackend"]
