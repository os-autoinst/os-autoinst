# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keyboard and pointer input encoding."""

from __future__ import annotations

import string
import struct
import time

from os_autoinst import log
from os_autoinst.console.vnc_constants import KEYMAP_IKVM, KEYMAP_X11, SHIFT_KEYS


class VNCInputMixin:
    """VNCInputMixin mixin."""

    def _send_key_event(self, down_flag: int, key: int) -> None:
        """Send one key press or release event."""
        template = ">BxBHI9x" if self.ikvm else ">BBHI"
        self._write(struct.pack(template, 4, down_flag, 0, key))

    def send_key_event_down(self, key: int) -> None:
        """Send a key-down event."""
        self._send_key_event(1, key)

    def send_key_event_up(self, key: int) -> None:
        """Send a key-up event."""
        self._send_key_event(0, key)

    @staticmethod
    def die_on_invalid_mapping(key: str) -> None:
        """Reject a key that has no mapping."""
        msg = f"No map for '{key}' - layouts other than en-us are not supported\n"
        raise RuntimeError(msg)

    def init_x11_keymap(self) -> None:
        """Build the X11 keysym map once."""
        if self.keymap:
            return
        keymap: dict[str, object] = dict(KEYMAP_X11)
        for key in range(30, 256):
            keymap.setdefault(chr(key), key)
        for key in range(1, 13):
            keymap[f"f{key}"] = 0xFFBD + key
        for key in string.ascii_lowercase:
            keymap[key] = ord(key)
            keymap[key.upper()] = [keymap["shift"], ord(key.upper())]
        for key in SHIFT_KEYS:
            if not keymap.get(key):
                self.die_on_invalid_mapping(key)
            keymap[key] = [keymap["shift"], keymap[key]]
        self.keymap = keymap

    def init_ikvm_keymap(self) -> None:
        """Build the ikvm USB scancode map once."""
        if self.keymap:
            return
        keymap: dict[str, object] = dict(KEYMAP_IKVM)
        for key in string.ascii_lowercase:
            code = 0x4 + ord(key) - ord("a")
            keymap[key] = code
            keymap[key.upper()] = [keymap["shift"], code]
        for key in "123456789":
            keymap[key] = 0x1E + ord(key) - ord("1")
        for key in range(1, 13):
            keymap[f"f{key}"] = 0x3A + key - 1
        for key, shifted in SHIFT_KEYS.items():
            if not keymap.get(shifted):
                self.die_on_invalid_mapping(key)
            keymap[key] = [keymap["shift"], keymap[shifted]]
        self.keymap = keymap

    def _key_events(self, keys: str) -> list[int]:
        """Map each dash-separated key to its event sequence."""
        events: list[int] = []
        for key in keys.split("-"):
            mapped = (self.keymap or {}).get(key)
            if mapped is None:
                self.die_on_invalid_mapping(key)
            if isinstance(mapped, list):
                events.extend(mapped)
            else:
                events.append(int(mapped))
        return events

    def map_and_send_key(self, keys: str, down_flag: int | None, delay: float | None) -> None:
        """Map a dash-separated key sequence and send its events."""
        if not delay:
            msg = "need delay"
            raise RuntimeError(msg)
        down_delay = min(delay * 0.5, 0.008)
        up_delay = delay - down_delay
        if self.ikvm:
            self.init_ikvm_keymap()
        else:
            self.init_x11_keymap()
        events = self._key_events(keys)
        if self.ikvm and len(events) == 1:
            self._send_key_event(2, events[0])
            return
        if down_flag is None or down_flag == 1:
            for key in events:
                self.send_key_event_down(key)
                time.sleep(down_delay)
        if down_flag is None or down_flag == 0:
            for key in reversed(events):
                self.send_key_event_up(key)
                time.sleep(up_delay)

    def send_pointer_event(self, button_mask: int, x: int, y: int) -> None:
        """Send a pointer position and button mask."""
        log.diag(f"send_pointer_event {button_mask}, {x}, {y}, {self.absolute}")
        template = ">BxBHH11x" if self.ikvm else ">BBHH"
        self._write(struct.pack(template, 5, button_mask, x, y))

    def mouse_move_to(self, x: int, y: int) -> None:
        """Move the pointer without pressing a button."""
        self.send_pointer_event(0, x, y)

    def mouse_click(self, x: int, y: int) -> None:
        """Click the left mouse button at a position."""
        self.send_pointer_event(1, x, y)
        self.send_pointer_event(0, x, y)

    def mouse_right_click(self, x: int, y: int) -> None:
        """Click the right mouse button at a position."""
        self.send_pointer_event(4, x, y)
        self.send_pointer_event(0, x, y)
