# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""VNC network client mirroring consoles/VNC.pm."""

from __future__ import annotations

from os_autoinst.console.vnc_des import des_encrypt
from os_autoinst.console.vnc_errors import VNCProtocolError, VNCSetupError
from os_autoinst.console.vnc_framebuffer import VNCFramebufferMixin
from os_autoinst.console.vnc_input import VNCInputMixin
from os_autoinst.console.vnc_native import _native
from os_autoinst.console.vnc_socket import VNCSocketMixin


class VNC(VNCSocketMixin, VNCFramebufferMixin, VNCInputMixin):
    """RFB client mirroring consoles/VNC.pm."""


__all__ = ["VNC", "VNCProtocolError", "VNCSetupError", "_native", "des_encrypt"]
