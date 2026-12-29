# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

import base64
from typing import Any
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, needle, testapi, testapi_screen, vars


@pytest.fixture(autouse=True)
def _reset_screen_state(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    testapi_screen.last_matched_needle = None
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})


def test_screen_payload_matches_command_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, Any]] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: calls.append((cmd, payload)) or {})
    fake_cur = MagicMock()
    monkeypatch.setattr(autotest, "get_current_test", lambda: fake_cur)

    assert testapi.check_screen("tag1") is None
    assert calls[-1] == (
        "check_screen",
        {"mustmatch": "tag1", "check": 1, "timeout": 0.0, "no_wait": 0},
    )

    with pytest.raises(RuntimeError, match=r"no candidate needle with tag\(s\) 'a, b' matched"):
        testapi.assert_screen(["a", "b"], timeout=30, no_wait=1)
    assert calls[-1] == (
        "check_screen",
        {"mustmatch": ["a", "b"], "check": 0, "timeout": 30.0, "no_wait": 1},
    )

    with pytest.raises(RuntimeError, match="no tags specified"):
        testapi.assert_screen([])
    with pytest.raises(RuntimeError, match="no tags specified"):
        testapi.assert_screen(None)

    vars.set_var("TIMEOUT_SCALE", 2)
    assert testapi.check_screen("tag1", timeout=10) is None
    assert calls[-1][1]["timeout"] == 20
    vars.set_var("TIMEOUT_SCALE", None)

    monkeypatch.setattr(
        autotest,
        "query_isotovideo",
        lambda *args, **kwargs: {"failed_screens": [{"candidates": [], "frame": 12}]},
    )
    assert testapi.check_screen("tag1") is None
    assert fake_cur.record_screenfail.call_args.kwargs["result"] == "unk"
    assert fake_cur.record_screenfail.call_args.kwargs["overall"] is None

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: "not a mapping")
    with pytest.raises(RuntimeError, match="unexpected response"):
        testapi.assert_screen("tag1")


def test_screen_match_and_tags(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_found: dict[str, object] = {
        "needle": {"name": "n1", "tags": ["tag1"]},
        "area": [{"x": 1, "y": 2, "w": 3, "h": 4}],
    }
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {"found": fake_found})
    fake_cur = MagicMock()
    monkeypatch.setattr(autotest, "get_current_test", lambda: fake_cur)

    matched = testapi.assert_screen("tag1")
    assert isinstance(matched["needle"], needle.Needle)
    assert matched["needle"].name == "n1"
    assert matched["needle"].has_tag("tag1")
    assert matched["area"] == fake_found["area"]
    assert fake_cur.record_screenmatch.called
    assert testapi_screen.last_matched_needle == matched
    assert testapi.match_has_tag("tag1")
    assert not testapi.match_has_tag("other")

    mock_obj = MagicMock()
    mock_obj.has_tag.return_value = True
    testapi_screen.last_matched_needle = {"needle": mock_obj}
    assert testapi.match_has_tag("tag1")

    testapi_screen.last_matched_needle = {"needle": {"tags": ["x"]}}
    assert testapi.match_has_tag("x")

    testapi_screen.last_matched_needle = {"needle": "not-a-needle-object"}
    assert not testapi.match_has_tag("tag")

    testapi_screen.last_matched_needle = None
    assert not testapi.match_has_tag("tag1")


def test_write_screenshot_saves_the_backend_image(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    vars.set_var("RESULT_DIR", str(tmp_path))
    calls: list[str] = []

    def query(cmd, payload=None):
        calls.append(cmd)
        return {"image": base64.b64encode(b"png-bytes").decode()}

    monkeypatch.setattr(autotest, "query_isotovideo", query)
    testapi_screen._write_screenshot({"screenshot": "boot-1.png"})
    assert (tmp_path / "boot-1.png").read_bytes() == b"png-bytes"
    testapi_screen._write_screenshot({"screenshot": "boot-1.png"})
    assert calls == ["backend_last_screenshot_data"]
    testapi_screen._write_screenshot({"result": "ok"})
    testapi_screen._write_screenshot("not-a-detail")


def test_assert_screen_timeout_pauses_and_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_found: dict[str, object] = {"needle": {"name": "n1", "tags": ["on_prompt"]}}
    responses: list[object] = [{"timeout": 1}, 1, 1, {}, {"found": fake_found}]
    calls: list[tuple[str, object]] = []

    def query(cmd, payload=None):
        calls.append((cmd, payload))
        return responses.pop(0)

    monkeypatch.setattr(autotest, "query_isotovideo", query)
    monkeypatch.setattr(autotest, "get_current_test", lambda: None)
    assert testapi.assert_screen("on_prompt", timeout=5)["needle"].has_tag("on_prompt")
    assert any(call[0] == "is_configured_to_pause_on_timeout" for call in calls)
    assert any(call[0] == "backend_reload_needles" for call in calls)
    timeout_call = next(call for call in calls if call[0] == "report_timeout")
    assert timeout_call[1]["msg"] == "match=on_prompt timed out after 5.0 (assert_screen)"
    assert timeout_call[1]["check"] == 0


def test_prepare_timeout_pause_writes_the_mismatch_image(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    vars.set_var("RESULT_DIR", str(tmp_path))
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: 1)
    cur = MagicMock()
    cur.record_screenfail.return_value = {"screenshot": "boot-9.png"}
    rsp = {"failed_screens": [{"candidates": [], "image": base64.b64encode(b"ppm-screen").decode(), "frame": 3}]}
    testapi_screen._prepare_timeout_pause(cur, "on_prompt", 0, rsp)
    assert (tmp_path / "boot-9.png").read_bytes() == b"ppm-screen"
    assert cur.record_screenfail.call_args.kwargs["result"] == "unk"
    assert cur.save_test_result.called


def test_prepare_timeout_pause_skips_when_pause_is_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: 0)
    cur = MagicMock()
    testapi_screen._prepare_timeout_pause(cur, "on_prompt", 0, {})
    assert not cur.record_screenfail.called


def test_prepare_timeout_pause_tolerates_test_without_save_hook(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    vars.set_var("RESULT_DIR", str(tmp_path))
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: 1)

    class CurrentTest:
        @staticmethod
        def record_screenfail(**_kwargs):
            return {"screenshot": "boot-17.png"}

    rsp = {"failed_screens": [{"candidates": [], "image": base64.b64encode(b"ppm-screen").decode(), "frame": 3}]}
    testapi_screen._prepare_timeout_pause(CurrentTest(), "on_prompt", 0, rsp)
    assert (tmp_path / "boot-17.png").read_bytes() == b"ppm-screen"


def test_clickpoint() -> None:
    needle_with_point: dict[str, object] = {
        "area": [
            {"x": 10, "y": 20, "w": 100, "h": 50, "click_point": {"xpos": 5, "ypos": 6, "id": "p1"}},
            {"x": 20, "y": 30, "w": 40, "h": 40},
        ],
    }
    assert testapi._calculate_clickpoint(needle_with_point, "p1") == (15, 26)
    assert testapi._calculate_clickpoint(needle_with_point) == (15, 26)

    needle_no_cp: dict[str, object] = {"area": [{"x": 10, "y": 20, "w": 100, "h": 50}]}
    assert testapi._calculate_clickpoint(needle_no_cp) == (60, 45)
    assert testapi._calculate_clickpoint({}) == (0, 0)
    assert testapi._calculate_clickpoint({"area": "not_a_list"}) == (0, 0)
    assert testapi._calculate_clickpoint({"area": ["not_a_dict"]}) == (0, 0)
    assert testapi._calculate_clickpoint({"area": [{"x": 1, "y": 2, "w": 3, "h": 4}]}, "unknown") == (2, 4)


def test_still_and_screen_change(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, object] | None]] = []

    def respond(cmd: str, payload: dict[str, object] | None = None) -> dict[str, object]:
        calls.append((cmd, payload))
        return {"sim": 42, "timed_out": 0}

    monkeypatch.setattr(autotest, "query_isotovideo", respond)
    testapi.assert_still_screen(7, 90)

    called = False

    def on_change() -> None:
        nonlocal called
        called = True

    testapi.assert_screen_change(on_change, 90)
    assert called

    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: {"timed_out": 1})
    with pytest.raises(RuntimeError, match="Screen did not become still"):
        testapi.assert_still_screen()
    with pytest.raises(RuntimeError, match=r"Screen did not change before timeout \(similarity"):
        testapi.assert_screen_change()
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: None)
    assert testapi.wait_still_screen() == {}
    assert testapi.wait_screen_change() == {}


def test_screen_change_defaults_and_reference_match_testapi_pm(monkeypatch: pytest.MonkeyPatch) -> None:
    """testapi.pm sets the reference screenshot first and defaults to 10 s and similarity 50."""
    calls: list[tuple[str, dict[str, object] | None]] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: calls.append((cmd, payload)) or {})
    called = False

    def on_change() -> None:
        nonlocal called
        called = True

    testapi.wait_screen_change(on_change)
    assert calls[0][0] == "backend_set_reference_screenshot"
    assert calls[-1] == ("backend_wait_screen_change", {"timeout": 10, "similarity_level": 50})
    assert called

    calls.clear()
    testapi.wait_screen_change(None, 3, 55)
    assert calls[0][0] == "backend_set_reference_screenshot"
    assert calls[-1] == ("backend_wait_screen_change", {"timeout": 3, "similarity_level": 55})


def test_still_screen_defaults_match_testapi_pm(monkeypatch: pytest.MonkeyPatch) -> None:
    """testapi.pm defaults wait_still_screen to the 30 s default timeout and similarity 47."""
    calls: list[tuple[str, dict[str, object] | None]] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: calls.append((cmd, payload)) or {})
    testapi.wait_still_screen()
    assert calls[-1] == (
        "backend_wait_still_screen",
        {"stilltime": 7, "timeout": 30, "similarity_level": 47, "no_wait": 0},
    )


def test_screen_edge_results(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(autotest, "get_current_test", lambda: None)
    with pytest.raises(RuntimeError, match="'single'"):
        testapi.assert_screen("single")

    found = {"needle": {"name": "n"}}
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {"found": found})
    assert testapi.assert_screen("tag")["needle"].name == "n"

    monkeypatch.setattr(
        autotest,
        "query_isotovideo",
        lambda *args, **kwargs: {"failed_screens": [{"candidates": [], "frame": 1}, {"candidates": [], "frame": 2}]},
    )
    with pytest.raises(RuntimeError):
        testapi.assert_screen("tag")

    current = MagicMock()
    monkeypatch.setattr(autotest, "get_current_test", lambda: current)
    testapi.save_screenshot()
    assert current.take_screenshot.called


def test_send_key_until_needlematch_checks_before_sending_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(
        testapi_screen,
        "check_screen",
        lambda tag, timeout=None: calls.append((tag, timeout)) or {"found": "initial"},
    )
    sent: list[str] = []
    monkeypatch.setattr(testapi_screen, "send_key", sent.append)
    monkeypatch.setattr(testapi_screen, "wait_screen_change", lambda callback=None: callback())

    assert testapi.send_key_until_needlematch("tag", "down") == {"found": "initial"}
    assert calls == [("tag", 0.0)]
    assert sent == []


def test_send_key_until_needlematch_waits_for_screen_change_between_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = [None, {"found": 1}]
    timeouts: list[object] = []
    monkeypatch.setattr(
        testapi_screen,
        "check_screen",
        lambda tag, timeout=None: timeouts.append(timeout) or attempts.pop(0),
    )
    sent: list[str] = []
    waits: list[int] = []
    monkeypatch.setattr(testapi_screen, "send_key", sent.append)
    monkeypatch.setattr(
        testapi_screen,
        "wait_screen_change",
        lambda callback=None: waits.append(1) or callback(),
    )

    assert testapi.send_key_until_needlematch("tag", "down") == {"found": 1}
    assert sent == ["down"]
    assert waits == [1]
    assert timeouts == [0.0, 1.0]


def test_send_key_until_needlematch_asserts_after_the_counter_is_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[str] = []
    asserted: list[tuple[object, object]] = []
    monkeypatch.setattr(testapi_screen, "check_screen", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(testapi_screen, "send_key", sent.append)
    monkeypatch.setattr(testapi_screen, "wait_screen_change", lambda callback=None: callback())

    def record_assert(tag: object, timeout: object = None) -> dict[str, object]:
        asserted.append((tag, timeout))
        return {"found": "final"}

    monkeypatch.setattr(testapi_screen, "assert_screen", record_assert)

    assert testapi.send_key_until_needlematch("tag", "down", counter=2, timeout=2.5) == {"found": "final"}
    assert sent == ["down", "down"]
    assert asserted == [("tag", 1)]
