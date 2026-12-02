# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, float-equality-comparison]
import os

import pytest
from os_autoinst.backend.errors import LegacyConsoleError
from os_autoinst.backend.qemu import QemuBackend
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.console.serial_screen import SerialScreen


def test_serial_screen_console(tmp_path):
    backend = QemuBackend()
    backend.wait_serial = lambda args: {"matched": True, "string": "ok prompt"}

    console = SerialScreen("serial0", {"tty": 1}, backend=backend)
    assert console.is_serial_terminal() is True
    assert console.screen() is console

    # send_key tests
    r, w = os.pipe()
    console.fd_write = w
    try:
        console.send_key({"key": "ret"})
        out = os.read(r, 100)
        assert out == b"\n"

        with pytest.raises(RuntimeError, match="do not support send_key"):
            console.send_key({"key": "a"})

        with pytest.raises(RuntimeError, match="do not support send_key"):
            console.hold_key({"key": "ret"})

        with pytest.raises(RuntimeError, match="do not support send_key"):
            console.release_key({"key": "ret"})

        # type_string tests with ETX and EOT
        console.type_string({"text": "stop", "terminate_with": "ETX"})
        assert os.read(r, 100) == b"stop\x03"

        console.type_string({"text": "exit", "terminate_with": "EOT"})
        assert os.read(r, 100) == b"exit\x04"

        # None fd_write
        console.fd_write = None
        console.type_string({"text": "ignored"})
    finally:
        os.close(r)
        os.close(w)

    # read_until tests
    res = console.read_until("prompt", 5)
    assert res == {"matched": True, "string": "ok prompt"}

    console_nobackend = SerialScreen("serial1")
    assert console_nobackend.read_until("x", 1) == {"matched": False, "string": ""}


def test_console_registry_wiring_for_qemu():
    registry = ConsoleRegistry({
        "serial0": {"class": "serial_screen", "args": {}},
        "serial1": {"class": "consoles::serial_screen", "args": {}},
        "sut": {"class": "vnc-base", "args": {"port": 5900}},
        "virtio_console": {"class": "virtio_terminal", "args": {}},
        "video0": {"class": "video_stream", "args": {}},
    })

    # VNC, virtio_terminal, video_stream are not yet in python, so they stay legacy
    assert registry.implementation("sut") == "legacy"
    assert registry.implementation("virtio_console") == "legacy"
    assert registry.implementation("video0") == "legacy"

    with pytest.raises(LegacyConsoleError, match="still served by the legacy implementation"):
        registry.console("sut")

    with pytest.raises(LegacyConsoleError, match="still served by the legacy implementation"):
        registry.console("virtio_console")

    with pytest.raises(LegacyConsoleError, match="still served by the legacy implementation"):
        registry.console("video0")

    # serial_screen is in the framework and can be instantiated when enabled
    registry_py = ConsoleRegistry(
        {
            "serial0": {"class": "serial_screen", "args": {}},
            "serial1": {"class": "consoles::serial_screen", "args": {}},
        },
        env={
            "OS_AUTOINST_IMPL_CONSOLE_SERIAL0": "python",
            "OS_AUTOINST_IMPL_CONSOLE_SERIAL1": "python",
        },
    )
    c0 = registry_py.console("serial0")
    c1 = registry_py.console("serial1")
    assert isinstance(c0, SerialScreen)
    assert isinstance(c1, SerialScreen)
