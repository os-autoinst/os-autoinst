# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access]

from os_autoinst.console.vnc_base import VncBase
from os_autoinst.console.vnc_errors import VNCClosedError


class _ClosingVNC:
    _framebuffer = None
    socket = None

    @staticmethod
    def update_framebuffer():
        raise VNCClosedError("socket closed: 0")


def test_current_screen_returns_none_when_an_update_closes_the_connection():
    console = VncBase("sut", {})
    console.vnc = _ClosingVNC()
    assert console.current_screen() is None
    assert console.vnc is None


def test_released_closed_connection_ignores_missing_socket():
    console = VncBase("sut", {})
    console._release_closed_connection(VNCClosedError("socket closed: 0"))
    assert console.vnc is None
    assert console.activated is False
