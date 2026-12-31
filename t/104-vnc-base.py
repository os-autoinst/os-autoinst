# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access, unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-lambda-argument, no-self-use]
from __future__ import annotations

import pytest

import os_autoinst.backend as backend_package
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.console.vnc import VNC
from os_autoinst.console.vnc_base import VncBase
from os_autoinst.console.vnc_errors import VNCClosedError


class FakeSocket:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeVNC:
    def __init__(self):
        self.width = 80
        self.height = 60
        self.absolute = 0
        self.check_vnc_stalls = 1
        self.socket = FakeSocket()
        self._framebuffer = None
        self.calls: list[tuple[object, ...]] = []

    def map_and_send_key(self, key, down_flag, delay):
        self.calls.append(("map_and_send_key", key, down_flag, delay))

    def update_framebuffer(self):
        self.calls.append(("update_framebuffer",))

    def send_update_request(self, incremental):
        self.calls.append(("send_update_request", incremental))

    def mouse_move_to(self, x, y):
        self.calls.append(("mouse_move_to", x, y))

    def send_pointer_event(self, mask, x, y):
        self.calls.append(("send_pointer_event", mask, x, y))


class FakeBackend:
    def __init__(self):
        self.captures: list[float] = []

    def run_capture_loop(self, delay):
        self.captures.append(delay)


def test_import_order_is_circular_safe():
    assert backend_package.Backend is not None


def test_screen_and_last_mouse():
    console = VncBase("sut", {})
    assert console.screen() is console
    assert console.get_last_mouse_set({}) is None
    console.mouse = {"x": 3, "y": 4}
    assert console.get_last_mouse_set({}) == {"x": 3, "y": 4}


def test_disable_and_disable_vnc_stalls():
    console = VncBase("sut", {})
    console.disable()
    assert console.vnc is None
    assert console.disable_vnc_stalls() is None

    fake = FakeVNC()
    console.vnc = fake
    console.disable()
    assert fake.socket.closed
    assert console.vnc is None

    fake = FakeVNC()
    console.vnc = fake
    assert console.disable_vnc_stalls() == 0
    assert fake.check_vnc_stalls == 0


def test_connect_remote(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(VNC, "login", lambda self, timeout=None: None)
    console = VncBase("sut", {"hostname": "localhost", "port": 42}, variables={"VNC_TIMEOUT_LOCAL": 3})
    client = console.connect_remote({"hostname": "localhost", "port": 42, "connect_timeout": 1})
    assert client.hostname == "localhost"
    assert client.port == 42
    assert console.mouse == {"x": -1, "y": -1}
    assert console.vnc is client

    with pytest.raises(RuntimeError, match="Need parameters"):
        console.connect_remote({"hostname": "localhost"})
    with pytest.raises(RuntimeError, match="Need parameters"):
        console.connect_remote({"port": 42})

    activated: list[dict[str, object]] = []
    monkeypatch.setattr(console, "connect_remote", activated.append)
    assert console.select() is True
    assert activated == [{"hostname": "localhost", "port": 42}]


def test_request_screen_update_and_current_screen(monkeypatch: pytest.MonkeyPatch):
    console = VncBase("sut", {})
    console.request_screen_update()
    assert console.current_screen() is None

    fake = FakeVNC()
    console.vnc = fake
    console.request_screen_update()
    assert fake.calls == [("update_framebuffer",), ("send_update_request", None)]
    fake.calls.clear()
    console.request_screen_update({"incremental": 1})
    assert fake.calls == [("update_framebuffer",), ("send_update_request", 1)]

    fake.calls.clear()
    assert console.current_screen() is None
    assert fake.calls == [
        ("update_framebuffer",),
        ("send_update_request", None),
        ("update_framebuffer",),
    ]

    marker = object()
    fake._framebuffer = marker
    fake.calls.clear()
    assert console.current_screen() is marker
    assert fake.calls == [("update_framebuffer",)]


def test_closed_vnc_connection_releases_console_for_reactivation():
    class ClosingVNC(FakeVNC):
        def update_framebuffer(self):
            raise VNCClosedError("socket closed: 0")

    console = VncBase("sut", {})
    console.activated = True
    fake = ClosingVNC()
    console.vnc = fake
    console.request_screen_update()
    assert console.vnc is None
    assert console.activated is False
    assert fake.socket.closed
    assert console.current_screen() is None

    console.activated = True
    fake = ClosingVNC()
    fake._framebuffer = object()
    console.vnc = fake
    assert console.current_screen() is None
    assert console.vnc is None
    assert console.activated is False


def test_send_key_event_requires_a_connection():
    console = VncBase("sut", {})
    with pytest.raises(RuntimeError, match="No VNC console connection available"):
        console.send_key_event("a", 0.1)
    fake = FakeVNC()
    console.vnc = fake
    console.send_key_event("a", 0.25)
    assert fake.calls == [("map_and_send_key", "a", None, 0.25)]


def test_type_string_uses_typing_limit_and_capture_loop():
    fake = FakeVNC()
    backend = FakeBackend()
    console = VncBase("sut", {}, backend=backend, variables={"TYPING_LIMIT": 10})
    console.vnc = fake
    assert console.type_string({"text": "a\r-\t\n", "max_interval": 4}) == {}
    assert [call[1] for call in fake.calls] == ["a", "minus", "tab", "ret"]
    assert backend.captures[0] > 0.2

    fake.calls.clear()
    backend.captures.clear()
    console.type_string({"text": "b"})
    assert fake.calls == [("map_and_send_key", "b", None, 0.05)]
    assert 0 < backend.captures[0] < 0.1

    console = VncBase("sut", {})
    assert console._typing_limit() == 30
    console.variables["TYPING_LIMIT"] = 0
    assert console._typing_limit() == 1
    console.variables["TYPING_LIMIT"] = 12
    assert console._typing_limit() == 12


def test_send_hold_and_release_key():
    fake = FakeVNC()
    backend = FakeBackend()
    console = VncBase("sut", {}, backend=backend, variables={"TYPING_LIMIT": 10})
    console.vnc = fake
    assert console.send_key({"key": "ret"}) == {}
    assert fake.calls[-1][0:3] == ("map_and_send_key", "ret", None)
    assert backend.captures == [0.2]

    fake.calls.clear()
    assert console.hold_key({"key": "ctrl"}) == {}
    assert fake.calls == [("map_and_send_key", "ctrl", 1, 1 / 30)]
    assert console.release_key({"key": "ctrl"}) == {}
    assert fake.calls[-1] == ("map_and_send_key", "ctrl", 0, 1 / 30)

    plain = VncBase("sut", {})
    plain.vnc = fake
    assert plain.type_string({"text": "x"}) == {}
    assert plain.send_key({"key": "x"}) == {}
    assert plain.hold_key({"key": "x"}) == {}
    assert plain.release_key({"key": "x"}) == {}

    for method in (plain.hold_key, plain.release_key):
        plain.vnc = None
        with pytest.raises(RuntimeError, match="No VNC console connection available"):
            method({"key": "x"})


def test_mouse_dimensions_and_moves():
    fake = FakeVNC()
    console = VncBase("sut", {})
    console.vnc = fake
    console.mouse = {"x": 0, "y": 0}
    assert console.mouse_width() == 80
    assert console.mouse_height() == 60
    fake.absolute = 1
    assert console.mouse_absolute() == 1

    console._mouse_move(10, 10)
    console._mouse_move(10, 10)
    assert fake.calls == [
        ("mouse_move_to", 10, 10),
        ("mouse_move_to", 15, 10),
        ("mouse_move_to", 10, 10),
    ]

    fake.calls.clear()
    console.mouse = {"x": 50, "y": 50}
    console._mouse_move(50, 50)
    assert fake.calls == [("mouse_move_to", 45, 50), ("mouse_move_to", 50, 50)]

    fake.calls.clear()
    assert console.mouse_hide({}) == {"absolute": 1}
    assert fake.calls == [("mouse_move_to", 79, 59)]
    fake.calls.clear()
    assert console.mouse_hide({"border_offset": 2}) == {"absolute": 1}
    assert fake.calls == [("mouse_move_to", 77, 57)]

    fresh = VncBase("sut", {})
    fresh.vnc = fake
    fresh._mouse_move(1, 1)
    assert fresh.mouse == {"x": 1, "y": 1}


def test_mouse_set_and_button_masks():
    fake = FakeVNC()
    console = VncBase("sut", {})
    console.vnc = fake
    console.mouse = {"x": 1, "y": 2}
    with pytest.raises(RuntimeError, match="Need x/y arguments"):
        console.mouse_set({"x": 1})
    with pytest.raises(RuntimeError, match="Need x/y arguments"):
        console.mouse_set({"y": 1})
    assert console.mouse_set({"x": 3, "y": 4}) == {}
    assert fake.calls[-1] == ("mouse_move_to", 3, 4)

    assert console.mouse_button({"button": "left", "bstate": 1}) == {}
    assert fake.calls[-1] == ("send_pointer_event", 1, 3, 4)
    assert console.mouse_button({"button": "right", "bstate": 1}) == {}
    assert fake.calls[-1] == ("send_pointer_event", 4, 3, 4)
    assert console.mouse_button({"button": "middle", "bstate": 1}) == {}
    assert fake.calls[-1] == ("send_pointer_event", 2, 3, 4)
    assert console.mouse_button({"button": "other", "bstate": 1}) == {}
    assert fake.calls[-1] == ("send_pointer_event", 0, 3, 4)
    console.mouse = None
    assert console.mouse_button({"button": "left", "bstate": 1}) == {}
    assert fake.calls[-1] == ("send_pointer_event", 1, 0, 0)

    console.vnc = None
    with pytest.raises(RuntimeError, match="No VNC console connection available"):
        console.mouse_button({"button": "left"})


def test_registry_instantiates_the_vnc_helper_alias():
    registry = ConsoleRegistry(
        {"vnc": {"class": "consoles::VNC", "args": {"hostname": "helper"}}},
        env={"OS_AUTOINST_IMPL_CONSOLE_VNC": "python"},
    )
    client = registry.console("vnc")
    assert isinstance(client, VNC)
    assert client.hostname == "helper"
