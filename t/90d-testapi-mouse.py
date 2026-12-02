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


def test_mouse_and_drag(monkeypatch: pytest.MonkeyPatch) -> None:
    mouse_calls: list[tuple[Any, Any]] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: mouse_calls.append((cmd, payload)))

    testapi.mouse_hide()
    assert mouse_calls[-1] == ("backend_mouse_hide", {"do_wait": 1})
    testapi.mouse_set(100, 200)
    assert mouse_calls[-1] == ("backend_mouse_set", {"x": 100, "y": 200})
    testapi.mouse_click("left")
    assert mouse_calls[-1][1]["action"] == "click"
    testapi.mouse_dclick("left")
    assert mouse_calls[-1][1]["action"] == "dclick"
    testapi.mouse_tclick("left")
    assert mouse_calls[-1][1]["action"] == "tclick"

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
    actions = [call[1].get("action") for call in mouse_calls if call[0] == "backend_mouse_button"]
    assert actions[-2:] == ["down", "up"]
    testapi_screen.last_matched_needle = fake_needle
    testapi.mouse_drag(startmatch="start_tag", endmatch="end_tag")

    with pytest.raises(RuntimeError, match="Missing drag start point"):
        testapi.mouse_drag(startmatch=None, endmatch="end_tag")
    with pytest.raises(RuntimeError, match="Missing drag end point"):
        testapi.mouse_drag(startx=1, starty=1, endmatch=None)
