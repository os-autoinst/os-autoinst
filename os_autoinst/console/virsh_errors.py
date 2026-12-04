# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Errors raised by the sshVirtsh consoles."""

from os_autoinst.backend.errors import BackendError


class SshVirtshError(BackendError):
    """Raised on sshVirtsh console operations errors."""
