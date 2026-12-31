# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-function, undocumented-public-class, undocumented-public-method]

from pathlib import Path

import pytest
from backend_helpers import make_backend, match_needle

from os_autoinst import autotest, needle, testapi_mouse, testapi_screen
from os_autoinst.console.vnc_base import VncBase

FIXTURES = Path(__file__).parent / "data/059-x11-search"
SEARCH_NEEDLE = FIXTURES / "search-openqa-search-20240611.json"
BEFORE_CLICK = FIXTURES / "o3-6383653-search-2.png"
BRANCH_AFTER_CLICK = FIXTURES / "o3-6383653-search-3.png"
LEGACY_AFTER_CLICK = FIXTURES / "o3-6383510-search-4.png"
UNSET = object()


class RecordingVNC:
    def __init__(self) -> None:
        """Record the pointer packets the VNC console would send."""
        self.width = 1024
        self.height = 768
        self.absolute = 1
        self.pointer_events: list[tuple[int, int, int]] = []

    def mouse_move_to(self, x: int, y: int) -> None:
        self.pointer_events.append((0, x, y))

    def send_pointer_event(self, mask: int, x: int, y: int) -> None:
        self.pointer_events.append((mask, x, y))


@pytest.fixture(autouse=True)
def _reset_needle_state() -> None:
    needle.set_needles_dir(None)
    needle.reset_image_cache()
    needle.needles.clear()
    needle.tags.clear()


def _matched_needle(monkeypatch: pytest.MonkeyPatch, screenshot: Path) -> dict[str, object] | None:
    return match_needle(monkeypatch, FIXTURES, SEARCH_NEEDLE, screenshot)


def _click_console(monkeypatch: pytest.MonkeyPatch, previous: dict[str, int], last_mouse: object = UNSET):
    backend = make_backend(monkeypatch, variables={"XRES": 1024, "YRES": 768})
    console = VncBase("sut", {})
    console.mouse = previous
    vnc = RecordingVNC()
    console.vnc = vnc
    backend.current_console = console
    backend.current_screen = console

    def query(cmd: str, payload: object = None) -> object:
        if cmd == "backend_get_last_mouse_set" and last_mouse is not UNSET:
            return last_mouse
        return getattr(backend, str(cmd).removeprefix("backend_"))(payload or {})

    monkeypatch.setattr(autotest, "query_isotovideo", query)
    monkeypatch.setattr(testapi_mouse.time, "sleep", lambda _seconds: None)
    return vnc


def test_before_click_screenshot_matches_the_search_link(monkeypatch: pytest.MonkeyPatch) -> None:
    found = _matched_needle(monkeypatch, BEFORE_CLICK)
    assert found is not None
    needle_data = found["needle"]
    assert isinstance(needle_data, dict)
    assert needle_data["tags"] == ["openqa-search"]
    assert testapi_screen._calculate_clickpoint(found) == (733, 119)


def test_hover_after_the_branch_click_hides_the_search_link(monkeypatch: pytest.MonkeyPatch) -> None:
    """The branch left the pointer on the link, so its hover styling breaks the needle."""
    assert _matched_needle(monkeypatch, BRANCH_AFTER_CLICK) is None


def test_pointer_restore_after_the_legacy_click_leaves_the_search_link_matchable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _matched_needle(monkeypatch, LEGACY_AFTER_CLICK) is not None


def test_click_lastmatch_parks_the_pointer_at_its_previous_position(monkeypatch: pytest.MonkeyPatch) -> None:
    found = _matched_needle(monkeypatch, BEFORE_CLICK)
    assert found is not None
    vnc = _click_console(monkeypatch, {"x": 1022, "y": 766})
    testapi_screen.last_matched_needle = found
    testapi_mouse.click_lastmatch()
    assert vnc.pointer_events == [(0, 733, 119), (1, 733, 119), (0, 733, 119), (0, 1022, 766)]


def test_click_lastmatch_hides_the_pointer_when_it_was_never_positioned(monkeypatch: pytest.MonkeyPatch) -> None:
    found = _matched_needle(monkeypatch, BEFORE_CLICK)
    assert found is not None
    vnc = _click_console(monkeypatch, {"x": -1, "y": -1})
    testapi_screen.last_matched_needle = found
    testapi_mouse.click_lastmatch()
    assert vnc.pointer_events[-1] == (0, 1023, 767)


def test_click_lastmatch_hides_the_pointer_with_mousehide(monkeypatch: pytest.MonkeyPatch) -> None:
    found = _matched_needle(monkeypatch, BEFORE_CLICK)
    assert found is not None
    vnc = _click_console(monkeypatch, {"x": 1022, "y": 766})
    testapi_screen.last_matched_needle = found
    testapi_mouse.click_lastmatch(mousehide=1)
    assert vnc.pointer_events[-1] == (0, 1023, 767)


def test_click_lastmatch_mousehide_minus_one_keeps_the_pointer_on_the_link(monkeypatch: pytest.MonkeyPatch) -> None:
    found = _matched_needle(monkeypatch, BEFORE_CLICK)
    assert found is not None
    vnc = _click_console(monkeypatch, {"x": 1022, "y": 766})
    testapi_screen.last_matched_needle = found
    testapi_mouse.click_lastmatch(mousehide=-1)
    assert vnc.pointer_events == [(0, 733, 119), (1, 733, 119), (0, 733, 119)]


def test_click_lastmatch_hides_the_pointer_for_an_unexpected_backend_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    found = _matched_needle(monkeypatch, BEFORE_CLICK)
    assert found is not None
    vnc = _click_console(monkeypatch, {"x": 1022, "y": 766}, last_mouse=None)
    testapi_screen.last_matched_needle = found
    testapi_mouse.click_lastmatch()
    assert vnc.pointer_events[-1] == (0, 1023, 767)
