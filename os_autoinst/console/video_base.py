# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Typing and mouse base for video consoles."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Self

from os_autoinst import log
from os_autoinst import vars as runtime_vars
from os_autoinst.console.base import Console
from os_autoinst.console.registry import register_console

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend

TYPING_LIMIT_DEFAULT = 30
DEFAULT_MAX_INTERVAL = 250

CHARMAP = {
    "-": "minus",
    "\t": "tab",
    "\n": "ret",
    "\b": "backspace",
    "\x1b": "esc",
    " ": "spc",
}


class VideoBaseConsole(Console):
    """Typing and mouse base console."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create a video base console."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self.variables: dict[str, object] = dict(variables or {})
        self.mouse: dict[str, int] = {"x": -1, "y": -1}

    def screen(self) -> Self:
        """Return the screen object for this console."""
        return self

    def get_last_mouse_set(self, _args: dict[str, object] | None = None) -> dict[str, int]:
        """Return the last mouse coordinates."""
        return self.mouse

    def _variable(self, name: str) -> object:
        """Return one job variable, from the console arguments or the global store."""
        value = self.variables.get(name)
        return runtime_vars.get_var(name) if value is None else value

    def _typing_limit(self) -> float:
        """Return keypresses per second."""
        limit = self._variable("TYPING_LIMIT")
        value = float(TYPING_LIMIT_DEFAULT if limit is None else limit)
        return value or 1.0

    def send_key_event(self, key: str, delay: float) -> None:
        """Send a key event with delay; overridden by subclasses."""

    def type_string(self, args: dict[str, object] | None = None) -> dict[str, object]:
        """Type string with rate limiting."""
        args_dict = args or {}
        seconds_per_keypress = 1.0 / self._typing_limit()
        max_interval = args_dict.get("max_interval")
        if max_interval is None:
            max_interval = DEFAULT_MAX_INTERVAL
        max_interval_float = float(max_interval)
        if max_interval_float < DEFAULT_MAX_INTERVAL:
            seconds_per_keypress += 1.0 / math.sqrt(max_interval_float)

        text = str(args_dict.get("text", ""))
        for letter in text:
            if letter == "\r":
                continue
            mapped_letter = CHARMAP.get(letter, letter)
            self.send_key_event(mapped_letter, seconds_per_keypress * 0.5)
            self.backend.run_capture_loop(seconds_per_keypress * 0.5)
        return {}

    def send_key(self, args: dict[str, object] | None = None) -> dict[str, object]:
        """Send a single key combination."""
        args_dict = args or {}
        delay = 1.0 / self._typing_limit()
        self.send_key_event(str(args_dict.get("key", "")), delay)
        self.backend.run_capture_loop(0.2)
        return {}

    def mouse_move_to(self, x: int, y: int) -> None:
        """Move mouse to coordinates; overridden by subclasses."""

    def mouse_width(self) -> int:
        """Return mouse width resolution from backend."""
        backend = self.backend
        if backend is None:
            message = "console has no backend to read the mouse resolution from"
            raise RuntimeError(message)
        return int(backend.xres)

    def mouse_height(self) -> int:
        """Return mouse height resolution from backend."""
        backend = self.backend
        if backend is None:
            message = "console has no backend to read the mouse resolution from"
            raise RuntimeError(message)
        return int(backend.yres)

    def mouse_absolute(self) -> int:  # ruff: ignore[no-self-use]
        """Return whether mouse coordinates are absolute."""
        return 1

    def _mouse_move(self, x: int | None, y: int | None) -> None:
        """Move mouse with duplicate position wiggling."""
        if x is None or y is None:
            message = "need parameters x and y"
            raise ValueError(message)

        if self.mouse.get("x") == x and self.mouse.get("y") == y:
            delta = -5 if x > self.mouse_width() / 2 else 5
            self.mouse_move_to(x + delta, y)

        self.mouse["x"] = x
        self.mouse["y"] = y

        log.diag(f"mouse_move {x}, {y}")
        self.mouse_move_to(x, y)

    def mouse_hide(self, args: dict[str, object] | None = None) -> dict[str, object]:
        """Hide mouse cursor at screen border."""
        offset = int((args or {}).get("border_offset") or 0)
        self._mouse_move(self.mouse_width() - 1 - offset, self.mouse_height() - 1 - offset)
        return {"absolute": self.mouse_absolute()}

    def mouse_set(self, args: dict[str, object] | None = None) -> dict[str, object]:
        """Set mouse position."""
        if not args or args.get("x") is None or args.get("y") is None:
            message = "Need x/y arguments"
            raise ValueError(message)
        self._mouse_move(int(args["x"]), int(args["y"]))
        return {}

    def activate(self) -> object:
        """Activate the console connection."""
        self.connect_remote(self.args)
        return super().activate()

    def connect_remote(self, _args: dict[str, object] | None = None) -> object:  # ruff: ignore[no-self-use]
        """Connect remote console; overridden by subclasses."""
        return None


register_console("consoles::video_base", VideoBaseConsole)
register_console("video_base", VideoBaseConsole)
register_console("video-base", VideoBaseConsole)
