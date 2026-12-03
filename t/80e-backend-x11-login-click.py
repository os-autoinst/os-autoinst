# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-function, undocumented-public-class, undocumented-public-method]

from pathlib import Path

import pytest
from backend_helpers import make_backend
from os_autoinst import autotest, core, needle, testapi_mouse, testapi_screen
from os_autoinst.console.vnc_base import VncBase

FIXTURES = Path(__file__).parent / "data/059-x11-login"
LOGIN_NEEDLE = FIXTURES / "openqa-login-20200106.json"
LOGGED_IN_NEEDLE = FIXTURES / "openqa-logged-in-match_level-20240611.json"
BEFORE_CLICK = FIXTURES / "o3-6383412-login-1.png"
AFTER_CLICK = FIXTURES / "o3-6383412-login-2.png"
LEGACY_AFTER_CLICK = FIXTURES / "o3-6383510-login-2.png"


class RecordingVNC:
    def __init__(self) -> None:
        """Record the pointer packets the VNC console would send."""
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


def _match_needle(monkeypatch: pytest.MonkeyPatch, needle_json: Path, screenshot: Path) -> dict[str, object] | None:
    needle.set_needles_dir(FIXTURES)
    needle.reset_image_cache()
    needle.needles.clear()
    needle.tags.clear()
    loaded = needle.Needle(needle_json)
    assert loaded is not None
    backend = make_backend(monkeypatch, variables={"XRES": 1024, "YRES": 768})
    backend.last_image = core.Image.read(screenshot)
    backend.set_tags_to_assert({"mustmatch": loaded.tags[0], "timeout": 30})
    backend.assert_screen_deadline = 1030.0
    monkeypatch.setattr("os_autoinst.backend.base.time.time", lambda: 1000.0)
    response = backend.check_asserted_screen()
    if not isinstance(response, dict):
        return None
    found = response.get("found")
    return found if isinstance(found, dict) else None


def test_job_login_needle_reports_the_matched_rectangle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Step 1 matched the Login link at 969/111 but returned an empty area, so click_lastmatch hit 0/0."""
    found = _match_needle(monkeypatch, LOGIN_NEEDLE, BEFORE_CLICK)
    assert found is not None
    needle_data = found["needle"]
    assert isinstance(needle_data, dict)
    assert needle_data["tags"] == ["openqa-login"]
    areas = found["area"]
    assert isinstance(areas, list)
    assert len(areas) == 1
    area = areas[0]
    assert isinstance(area, dict)
    assert (area["x"], area["y"], area["w"], area["h"]) == (969, 111, 37, 15)
    assert area["result"] == "ok"
    similarity = area["similarity"]
    assert isinstance(similarity, float)
    assert similarity == pytest.approx(0.9826, abs=0.001)
    assert testapi_screen._calculate_clickpoint(found) == (987, 118)


def test_legacy_after_click_screenshot_reaches_the_logged_in_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """The control job's click at 987/118 logged in, so its screenshot matches the logged-in needle."""
    assert _match_needle(monkeypatch, LOGGED_IN_NEEDLE, LEGACY_AFTER_CLICK) is not None


def test_job_after_click_screenshot_stays_on_the_unlogged_in_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """The branch job sent no button press, so its after-click screenshot does not match the logged-in needle."""
    assert _match_needle(monkeypatch, LOGGED_IN_NEEDLE, AFTER_CLICK) is None


def test_click_lastmatch_presses_and_releases_the_login_link(monkeypatch: pytest.MonkeyPatch) -> None:
    """The job sent only mask 0 at 987/118: the pointer hovered the link but no button press reached it."""
    found = _match_needle(monkeypatch, LOGIN_NEEDLE, BEFORE_CLICK)
    assert found is not None
    backend = make_backend(monkeypatch, variables={"XRES": 1024, "YRES": 768})
    console = VncBase("sut", {})
    console.mouse = {"x": -1, "y": -1}
    vnc = RecordingVNC()
    console.vnc = vnc
    backend.current_console = console
    backend.current_screen = console
    monkeypatch.setattr(
        autotest,
        "query_isotovideo",
        lambda cmd, payload=None: getattr(backend, str(cmd).removeprefix("backend_"))(payload or {}),
    )
    monkeypatch.setattr(testapi_mouse.time, "sleep", lambda _seconds: None)
    testapi_screen.last_matched_needle = found
    testapi_mouse.click_lastmatch()
    assert vnc.pointer_events == [(0, 987, 118), (1, 987, 118), (0, 987, 118)]
