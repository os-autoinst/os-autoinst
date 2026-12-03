# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mouse movement and drag helpers matching testapi.pm."""

from __future__ import annotations

import time

from os_autoinst import autotest, testapi_screen
from os_autoinst import vars as autoinst_vars
from os_autoinst.testapi_screen import _calculate_clickpoint, assert_screen

CLICK_SLEEP = 0.15
DCLICK_SLEEP = 0.10


def mouse_hide(
    do_wait: bool = True,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
) -> None:
    """Move cursor outside visible screen area."""
    autotest.query_isotovideo("backend_mouse_hide", {"do_wait": int(do_wait)})


def mouse_set(x: int, y: int) -> None:
    """Move mouse pointer to target screen coordinates."""
    autotest.query_isotovideo("backend_mouse_set", {"x": x, "y": y})


def _hold_time(hold_time: float | None, variable: str, default: float) -> float:
    """Resolve a click hold time from the argument, test variable or default."""
    if hold_time is not None:
        return hold_time
    configured = autoinst_vars.get_var(variable)
    return float(configured) if configured is not None else default


def _mouse_button(button: str, bstate: int) -> None:
    """Send one button transition; consoles encode bstate, not click actions."""
    autotest.query_isotovideo("backend_mouse_button", {"button": button, "bstate": bstate})


def _click_sequence(button: str, hold: float, count: int) -> None:
    """Press and release a button count times with the click sleep between."""
    for click in range(count):
        _mouse_button(button, 1)
        time.sleep(hold)
        _mouse_button(button, 0)
        if click + 1 < count:
            time.sleep(hold)


def mouse_click(button: str = "left", hold_time: float | None = None) -> None:
    """Press and release a mouse button, holding it for the click sleep."""
    hold = _hold_time(hold_time, "DEFAULT_CLICK_SLEEP", CLICK_SLEEP)
    _mouse_button(button, 1)
    time.sleep(hold)
    _mouse_button(button, 0)


def mouse_dclick(button: str = "left", hold_time: float | None = None) -> None:
    """Press and release a mouse button twice, matching testapi.pm."""
    hold = _hold_time(hold_time, "DEFAULT_DCLICK_SLEEP", DCLICK_SLEEP)
    _click_sequence(button, hold, 2)


def mouse_tclick(button: str = "left", hold_time: float | None = None) -> None:
    """Press and release a mouse button three times, matching testapi.pm."""
    hold = _hold_time(hold_time, "DEFAULT_DCLICK_SLEEP", DCLICK_SLEEP)
    _click_sequence(button, hold, 3)


def mouse_drag(  # ruff: ignore[too-many-arguments,too-many-positional-arguments]
    startmatch: object = None,
    endmatch: object = None,
    startx: int | None = None,
    starty: int | None = None,
    endx: int | None = None,
    endy: int | None = None,
    timeout: float | None = None,
) -> None:
    """Perform drag and drop between coordinates or needle matches."""
    sx, sy = startx, starty
    if sx is None or sy is None:
        if not startmatch:
            msg = "Missing drag start point coordinates or needle"
            raise RuntimeError(msg)
        s_needle = assert_screen(startmatch, timeout=timeout)
        sx, sy = _calculate_clickpoint(s_needle)

    ex, ey = endx, endy
    if ex is None or ey is None:
        if not endmatch:
            msg = "Missing drag end point coordinates or needle"
            raise RuntimeError(msg)
        e_needle = assert_screen(endmatch, timeout=timeout)
        ex, ey = _calculate_clickpoint(e_needle)

    mouse_set(sx, sy)

    autotest.query_isotovideo("backend_mouse_button", {"button": "left", "bstate": 1})
    mouse_set(ex, ey)
    autotest.query_isotovideo("backend_mouse_button", {"button": "left", "bstate": 0})


def click_lastmatch(button: str = "left", **kwargs: object) -> None:
    """Click at click point of last matched needle."""
    if not testapi_screen.last_matched_needle:
        return
    x, y = _calculate_clickpoint(testapi_screen.last_matched_needle, kwargs.get("point_id"))  # type: ignore[arg-type]
    mouse_set(x, y)
    mouse_click(button)


def assert_and_click(
    mustmatch: object,
    button: str = "left",
    timeout: float | None = None,
    **kwargs: object,
) -> dict[str, object]:
    """Assert needle matches screen then click its designated point."""
    matched = assert_screen(mustmatch, timeout=timeout, **kwargs)
    click_lastmatch(button, **kwargs)
    return matched


def assert_and_dclick(
    mustmatch: object,
    button: str = "left",
    timeout: float | None = None,
    **kwargs: object,
) -> dict[str, object]:
    """Assert needle matches screen then double-click its designated point."""
    matched = assert_screen(mustmatch, timeout=timeout, **kwargs)
    if not testapi_screen.last_matched_needle:
        return matched
    x, y = _calculate_clickpoint(testapi_screen.last_matched_needle, kwargs.get("point_id"))  # type: ignore[arg-type]
    mouse_set(x, y)
    mouse_dclick(button)
    return matched
