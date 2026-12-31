# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

from typing import Any

import pytest

from os_autoinst import autotest, testapi, testapi_mouse, testapi_screen, vars


@pytest.fixture(autouse=True)
def _reset_mouse_state(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    testapi_screen.last_matched_needle = None
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})
    monkeypatch.setattr(testapi_mouse.time, "sleep", lambda _seconds: None)


def _bstate_sequence(calls: list[tuple[Any, Any]]) -> list[Any]:
    return [call[1]["bstate"] for call in calls if call[0] == "backend_mouse_button"]


def test_mouse_and_drag(monkeypatch: pytest.MonkeyPatch) -> None:
    mouse_calls: list[tuple[Any, Any]] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: mouse_calls.append((cmd, payload)))

    testapi.mouse_hide()
    assert mouse_calls[-1] == ("backend_mouse_hide", {"do_wait": 1})
    testapi.mouse_set(100, 200)
    assert mouse_calls[-1] == ("backend_mouse_set", {"x": 100, "y": 200})
    testapi.mouse_click("left")
    assert _bstate_sequence(mouse_calls) == [1, 0]
    mouse_calls.clear()
    testapi.mouse_dclick("right")
    assert _bstate_sequence(mouse_calls) == [1, 0, 1, 0]
    assert {call[1]["button"] for call in mouse_calls} == {"right"}
    mouse_calls.clear()
    testapi.mouse_tclick("left")
    assert _bstate_sequence(mouse_calls) == [1, 0, 1, 0, 1, 0]

    fake_needle = {"needle": {"name": "n1"}, "area": [{"x": 10, "y": 20, "w": 30, "h": 40}]}
    testapi.click_lastmatch()
    testapi_screen.last_matched_needle = fake_needle
    testapi.click_lastmatch()
    monkeypatch.setattr(testapi_mouse, "assert_screen", lambda *args, **kwargs: fake_needle)
    testapi.assert_and_click("tag1")
    testapi.assert_and_dclick("tag1")
    testapi_screen.last_matched_needle = None
    testapi.assert_and_dclick("tag1")
    testapi_screen.last_matched_needle = fake_needle
    testapi.save_screenshot()

    testapi.mouse_drag(startx=10, starty=20, endx=30, endy=40)
    drag_buttons = [call[1] for call in mouse_calls if call[0] == "backend_mouse_button"]
    assert drag_buttons[-2:] == [{"button": "left", "bstate": 1}, {"button": "left", "bstate": 0}]
    testapi_screen.last_matched_needle = fake_needle
    testapi.mouse_drag(startmatch="start_tag", endmatch="end_tag")

    with pytest.raises(RuntimeError, match="Missing drag start point"):
        testapi.mouse_drag(startmatch=None, endmatch="end_tag")
    with pytest.raises(RuntimeError, match="Missing drag end point"):
        testapi.mouse_drag(startx=1, starty=1, endmatch=None)


def test_click_hold_time_from_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(testapi_mouse.time, "sleep", sleeps.append)
    vars.set_var("DEFAULT_CLICK_SLEEP", 0.5)
    testapi.mouse_click("left")
    assert sleeps == [0.5]

    sleeps.clear()
    testapi.mouse_click("left", hold_time=0.25)
    assert sleeps == [0.25]

    sleeps.clear()
    vars.set_var("DEFAULT_DCLICK_SLEEP", 0.2)
    testapi.mouse_dclick("left")
    assert sleeps == [0.2, 0.2, 0.2]
