# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""VNC connection and protocol errors."""


class VNCSetupError(RuntimeError):
    """The VNC connection could not be established in time."""


class VNCProtocolError(RuntimeError):
    """The server sent data that does not follow the RFB protocol."""


class VNCClosedError(RuntimeError):
    """The VNC server closed the connection or no connection exists."""
