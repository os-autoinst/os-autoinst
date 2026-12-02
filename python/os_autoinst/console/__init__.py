# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Console interface and registry for the Python os-autoinst backend."""

import os_autoinst.backend.errors  # ruff: ignore[unused-import]  # break the console/backend import cycle
from os_autoinst.console.base import Console
from os_autoinst.console.network_console import NetworkConsole
from os_autoinst.console.registry import ConsoleRegistry, register_console
from os_autoinst.console.serial_screen import SerialScreen
from os_autoinst.console.ssh_iucvconn import SshIucvconn
from os_autoinst.console.ssh_serial import SSHSerial
from os_autoinst.console.ssh_x3270 import SshX3270
from os_autoinst.console.ssh_xterm_ipmi import SshXtermIPMI
from os_autoinst.console.ssh_xterm_vt import SshXtermVt
from os_autoinst.console.tty_console import TtyConsole
from os_autoinst.console.video_base import VideoBaseConsole
from os_autoinst.console.video_stream import VideoStreamConsole
from os_autoinst.console.virtio_terminal import VirtioTerminal

__all__ = [
    "Console",
    "ConsoleRegistry",
    "NetworkConsole",
    "SSHSerial",
    "SerialScreen",
    "SshIucvconn",
    "SshX3270",
    "SshXtermIPMI",
    "SshXtermVt",
    "TtyConsole",
    "VideoBaseConsole",
    "VideoStreamConsole",
    "VirtioTerminal",
    "register_console",
]
