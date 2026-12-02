# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mouse movement and drag helpers matching testapi.pm."""

from __future__ import annotations

from os_autoinst import autotest, testapi_screen
from os_autoinst.testapi_screen import _calculate_clickpoint, assert_screen


def mouse_hide(
    do_wait: bool = True,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
) -> None:
    """Move cursor outside visible screen area."""
    autotest.query_isotovideo("backend_mouse_hide", {"do_wait": int(do_wait)})


def mouse_set(x: int, y: int) -> None:
    """Move mouse pointer to target screen coordinates."""
    autotest.query_isotovideo("backend_mouse_set", {"x": x, "y": y})


def mouse_click(button: str = "left", timeout: float | None = None) -> None:
    """Send mouse click with specified button."""
    autotest.query_isotovideo("backend_mouse_button", {"button": button, "action": "click", "timeout": timeout})


def mouse_dclick(button: str = "left", timeout: float | None = None) -> None:
    """Send mouse double-click with specified button."""
    autotest.query_isotovideo("backend_mouse_button", {"button": button, "action": "dclick", "timeout": timeout})


def mouse_tclick(button: str = "left", timeout: float | None = None) -> None:
    """Send mouse triple-click with specified button."""
    autotest.query_isotovideo("backend_mouse_button", {"button": button, "action": "tclick", "timeout": timeout})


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

    autotest.query_isotovideo("backend_mouse_button", {"button": "left", "action": "down"})
    mouse_set(ex, ey)
    autotest.query_isotovideo("backend_mouse_button", {"button": "left", "action": "up"})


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
