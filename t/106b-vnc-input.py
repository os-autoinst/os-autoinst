# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access, unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init]
from __future__ import annotations

import struct

import pytest
from vnc_helpers import make_vnc

from os_autoinst.console import vnc_input as vnc_input_module


def test_key_mapping_and_event_encoding(monkeypatch: pytest.MonkeyPatch):
    client = make_vnc()
    client.map_and_send_key("a", None, 0.001)
    client.init_x11_keymap()
    client.map_and_send_key("a", 1, 0.001)
    client.map_and_send_key("a", 0, 0.001)
    client.map_and_send_key("@", None, 0.001)
    assert bytes(client.socket.sent) == (
        struct.pack(">BBHI", 4, 1, 0, ord("a"))
        + struct.pack(">BBHI", 4, 0, 0, ord("a"))
        + struct.pack(">BBHI", 4, 1, 0, ord("a"))
        + struct.pack(">BBHI", 4, 0, 0, ord("a"))
        + struct.pack(">BBHI", 4, 1, 0, 0xFFE1)
        + struct.pack(">BBHI", 4, 1, 0, ord("@"))
        + struct.pack(">BBHI", 4, 0, 0, ord("@"))
        + struct.pack(">BBHI", 4, 0, 0, 0xFFE1)
    )

    client = make_vnc()
    client.ikvm = 1
    client.map_and_send_key("a", 1, 0.001)
    client.map_and_send_key("A", None, 0.001)
    client.map_and_send_key("f1", 1, 0.001)
    assert bytes(client.socket.sent) == (
        struct.pack(">BxBHI9x", 4, 2, 0, 0x04)
        + struct.pack(">BxBHI9x", 4, 1, 0, 0xE1)
        + struct.pack(">BxBHI9x", 4, 1, 0, 0x04)
        + struct.pack(">BxBHI9x", 4, 0, 0, 0x04)
        + struct.pack(">BxBHI9x", 4, 0, 0, 0xE1)
        + struct.pack(">BxBHI9x", 4, 2, 0, 0x3A)
    )
    with pytest.raises(RuntimeError, match="need delay"):
        client.map_and_send_key("a", 1, 0)
    with pytest.raises(RuntimeError, match="No map for"):
        client.map_and_send_key("\u00e4", 1, 0.001)


def test_keymap_builders_reject_invalid_shift_keys(monkeypatch: pytest.MonkeyPatch):
    client = make_vnc()
    client.init_x11_keymap()
    assert client.keymap
    client.init_x11_keymap()
    client = make_vnc()
    client.init_ikvm_keymap()
    assert client.keymap
    client.init_ikvm_keymap()

    monkeypatch.setattr(vnc_input_module, "SHIFT_KEYS", {"\x01": "missing"})
    with pytest.raises(RuntimeError, match="No map for"):
        make_vnc().init_x11_keymap()
    with pytest.raises(RuntimeError, match="No map for"):
        make_vnc().init_ikvm_keymap()


def test_key_event_and_pointer_encoding():
    client = make_vnc()
    client.send_key_event_down(0x61)
    client.send_key_event_up(0x61)
    client.ikvm = 1
    client.send_key_event_down(0x61)
    assert bytes(client.socket.sent) == (
        struct.pack(">BBHI", 4, 1, 0, 0x61)
        + struct.pack(">BBHI", 4, 0, 0, 0x61)
        + struct.pack(">BxBHI9x", 4, 1, 0, 0x61)
    )

    client = make_vnc()
    client.mouse_move_to(2, 3)
    client.mouse_click(5, 7)
    client.mouse_right_click(11, 13)
    client.ikvm = 1
    client.mouse_move_to(2, 3)
    assert bytes(client.socket.sent) == (
        struct.pack(">BBHH", 5, 0, 2, 3)
        + struct.pack(">BBHH", 5, 1, 5, 7)
        + struct.pack(">BBHH", 5, 0, 5, 7)
        + struct.pack(">BBHH", 5, 4, 11, 13)
        + struct.pack(">BBHH", 5, 0, 11, 13)
        + struct.pack(">BxBHH11x", 5, 0, 2, 3)
    )
