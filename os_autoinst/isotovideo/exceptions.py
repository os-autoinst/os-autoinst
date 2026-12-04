# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exceptions shared by the Python isotovideo orchestrator."""


class SignalExit(SystemExit):
    """Raised for the signal event, mirroring Perl's immediate ``_exit(1)``."""
