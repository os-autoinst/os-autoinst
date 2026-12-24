# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""VNC console base class mirroring consoles/vnc_base.pm and video_base.pm."""

from __future__ import annotations

import contextlib
import math
import time
from typing import override

from os_autoinst import log
from os_autoinst.console.base import Console
from os_autoinst.console.vnc import VNC
from os_autoinst.console.vnc_errors import VNCClosedError

VNC_TYPING_LIMIT_DEFAULT = 30
DEFAULT_MAX_INTERVAL = 250
CHARMAP = {
    "-": "minus",
    "\t": "tab",
    "\n": "ret",
    "\b": "backspace",
    r"\e": "esc",
    " ": "spc",
}


class VncBase(Console):
    """VNC console with screen buffer, password authentication and input mapping."""

    def __init__(
        self,
        testapi_console: str = "sut",
        args: dict[str, object] | None = None,
        *,
        backend: object = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create a VNC console without a connection yet."""
        vars_dict = variables or {}
        super().__init__(testapi_console, args, backend=backend, variables=vars_dict)
        self.variables = vars_dict
        self.vnc: VNC | None = None
        self.mouse: dict[str, int] | None = None

    @override
    def screen(self) -> object:
        """Return the screen object, which is the console itself."""
        return self

    def get_last_mouse_set(self, _args: dict[str, object]) -> dict[str, int] | None:
        """Return the last mouse position sent to the VNC server."""
        return self.mouse

    def _typing_limit(self) -> int:
        """Return the configured maximum number of keys per second."""
        configured = self.variables.get("TYPING_LIMIT")
        if configured is None:
            return VNC_TYPING_LIMIT_DEFAULT
        return int(configured) or 1

    def send_key_event(self, key: str, delay: float) -> None:
        """Send one key through the VNC client."""
        if self.vnc is None:
            msg = "No VNC console connection available"
            raise RuntimeError(msg)
        self.vnc.map_and_send_key(key, None, delay)

    def type_string(self, args: dict[str, object]) -> dict[str, object]:
        """Type a string key by key with the configured typing limit."""
        seconds_per_keypress = 1 / self._typing_limit()
        max_interval = args.get("max_interval")
        if (DEFAULT_MAX_INTERVAL if max_interval is None else int(max_interval)) < DEFAULT_MAX_INTERVAL:
            seconds_per_keypress += 1 / math.sqrt(int(max_interval))  # type: ignore[arg-type]
        for letter in str(args.get("text") or ""):
            if letter == "\r":
                continue
            self.send_key_event(CHARMAP.get(letter, letter), seconds_per_keypress * 0.5)
            if self.backend is not None:
                self.backend.run_capture_loop(seconds_per_keypress * 0.5)
        return {}

    def send_key(self, args: dict[str, object]) -> dict[str, object]:
        """Send a key and give the capture loop time to react."""
        delay = 1 / self._typing_limit()
        self.send_key_event(str(args.get("key") or ""), delay)
        if self.backend is not None:
            self.backend.run_capture_loop(0.2)
        return {}

    def hold_key(self, args: dict[str, object]) -> dict[str, object]:
        """Press a key and keep it down."""
        if self.vnc is None:
            msg = "No VNC console connection available"
            raise RuntimeError(msg)
        self.vnc.map_and_send_key(str(args.get("key") or ""), 1, 1 / VNC_TYPING_LIMIT_DEFAULT)
        if self.backend is not None:
            self.backend.run_capture_loop(0.2)
        return {}

    def release_key(self, args: dict[str, object]) -> dict[str, object]:
        """Release a key held by hold_key."""
        if self.vnc is None:
            msg = "No VNC console connection available"
            raise RuntimeError(msg)
        self.vnc.map_and_send_key(str(args.get("key") or ""), 0, 1 / VNC_TYPING_LIMIT_DEFAULT)
        if self.backend is not None:
            self.backend.run_capture_loop(0.2)
        return {}

    def mouse_width(self) -> int:
        """Return the VNC framebuffer width."""
        return int(self.vnc.width or 0)  # type: ignore[union-attr]

    def mouse_height(self) -> int:
        """Return the VNC framebuffer height."""
        return int(self.vnc.height or 0)  # type: ignore[union-attr]

    def mouse_move_to(self, x: int, y: int) -> None:
        """Move the pointer to an absolute position."""
        self.vnc.mouse_move_to(x, y)  # type: ignore[union-attr]

    def mouse_absolute(self) -> int:
        """Return whether the pointer is absolute."""
        return int(self.vnc.absolute or 0)  # type: ignore[union-attr]

    def _mouse_move(self, x: int, y: int) -> None:
        """Move the pointer and remember the position."""
        if self.mouse is None:
            self.mouse = {}
        if self.mouse.get("x") == x and self.mouse.get("y") == y:
            delta = -5 if x > self.mouse_width() / 2 else 5
            self.mouse_move_to(x + delta, y)
        self.mouse["x"] = x
        self.mouse["y"] = y
        log.diag(f"mouse_move {x}, {y}")
        self.mouse_move_to(x, y)

    def mouse_hide(self, args: dict[str, object]) -> dict[str, int]:
        """Move the pointer off the visible framebuffer edge."""
        offset = args.get("border_offset")
        border_offset = int(0 if offset is None else offset)  # type: ignore[arg-type]
        x = self.mouse_width() - 1 - border_offset
        y = self.mouse_height() - 1 - border_offset
        self._mouse_move(x, y)
        return {"absolute": self.mouse_absolute()}

    def mouse_set(self, args: dict[str, object]) -> dict[str, object]:
        """Move the pointer to the given coordinates."""
        if args.get("x") is None or args.get("y") is None:
            msg = "Need x/y arguments"
            raise RuntimeError(msg)
        self._mouse_move(int(args["x"]), int(args["y"]))  # type: ignore[arg-type]
        return {}

    def mouse_button(self, args: dict[str, object]) -> dict[str, object]:
        """Press or release one mouse button at the last position."""
        button = args.get("button")
        bstate = int(args.get("bstate") or 0)
        mask = {"left": bstate, "right": bstate << 2, "middle": bstate << 1}.get(str(button), 0)
        mouse = self.mouse or {"x": 0, "y": 0}
        log.diag(f"pointer_event {mask} {mouse['x']}, {mouse['y']}")
        if self.vnc is None:
            msg = "No VNC console connection available"
            raise RuntimeError(msg)
        self.vnc.send_pointer_event(mask, mouse["x"], mouse["y"])
        return {}

    def disable(self) -> None:
        """Close the VNC socket and forget the client."""
        if self.vnc is not None and self.vnc.socket is not None:
            self.vnc.socket.close()  # type: ignore[union-attr]
        self.vnc = None

    def disable_vnc_stalls(self) -> int | None:
        """Disable stall detection when the connection is expected to drop."""
        if self.vnc is None:
            return None
        self.vnc.check_vnc_stalls = 0
        return 0

    @override
    def activate(self) -> None:
        """Connect to the VNC server configured for this console."""
        self.connect_remote(self.args)

    def connect_remote(self, args: dict[str, object]) -> VNC:
        """Open a VNC connection to the configured host and port."""
        self.mouse = {"x": -1, "y": -1}
        if not args.get("hostname") or not args.get("port"):
            msg = "Need parameters 'hostname' and 'port'"
            raise RuntimeError(msg)
        log.diag(f"Establishing VNC connection to {args['hostname']}:{args['port']}")
        self.vnc = VNC(args, variables=self.variables)
        self.vnc.login(args.get("connect_timeout"))  # type: ignore[arg-type]
        return self.vnc

    def _release_closed_connection(self, err: VNCClosedError) -> None:
        """Drop a VNC connection that the server closed and allow reactivation."""
        log.diag(f"VNC connection closed: {err}")
        if self.vnc is not None and self.vnc.socket is not None:
            with contextlib.suppress(OSError):
                self.vnc.socket.close()
        self.vnc = None
        self.activated = False

    def request_screen_update(self, args: dict[str, object] | None = None) -> None:
        """Drain the socket and request one incremental screen update."""
        if self.vnc is None:
            return
        try:
            self.vnc.update_framebuffer()
            incremental = args.get("incremental") if args else None
            self.vnc.send_update_request(incremental)  # type: ignore[arg-type]
        except VNCClosedError as err:
            self._release_closed_connection(err)

    def current_screen(self) -> object:
        """Return the latest framebuffer, requesting one on first use."""
        if self.vnc is None:
            return None
        if not self.vnc._framebuffer:  # ruff: ignore[private-member-access]
            self.request_screen_update()
            time.sleep(0.05)
        if self.vnc is None:
            return None
        try:
            self.vnc.update_framebuffer()
        except VNCClosedError as err:
            self._release_closed_connection(err)
            return None
        return self.vnc._framebuffer  # ruff: ignore[private-member-access]
