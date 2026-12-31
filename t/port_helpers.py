# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Port helpers for tests that need a free port pair."""

from __future__ import annotations

import socket


def free_port() -> int:
    """Return a port whose successor is also free."""
    for _ in range(100):
        with socket.socket() as sock:
            sock.bind(("", 0))
            port = sock.getsockname()[1]
        with socket.socket() as neighbour:
            try:
                neighbour.bind(("", port + 1))
            except OSError:
                continue
        return port
    message = "no free port pair"
    raise RuntimeError(message)
