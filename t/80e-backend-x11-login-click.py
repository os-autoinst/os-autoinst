# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-function]

from pathlib import Path

import pytest
from backend_helpers import make_backend
from os_autoinst import core, needle, testapi_screen
from os_autoinst.backend.base import Backend

FIXTURES = Path(__file__).parent / "data/059-x11-login"
NEEDLE_JSON = FIXTURES / "openqa-login-20200106.json"
SCREENSHOT = FIXTURES / "o3-6383157-login-2.png"


@pytest.fixture(autouse=True)
def _reset_needle_state() -> None:
    needle.set_needles_dir(None)
    needle.reset_image_cache()
    needle.needles.clear()
    needle.tags.clear()


def _backend_with_job_screen(monkeypatch: pytest.MonkeyPatch) -> Backend:
    needle.set_needles_dir(FIXTURES)
    loaded = needle.Needle(NEEDLE_JSON)
    assert loaded is not None
    backend = make_backend(monkeypatch, variables={"XRES": 1024, "YRES": 768})
    backend.last_image = core.Image.read(SCREENSHOT)
    backend.assert_screen_needles = [loaded]
    return backend


def test_job_login_needle_reports_the_matched_rectangle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Step 1 matched the Login link at 969/111 but returned an empty area, so click_lastmatch hit 0/0."""
    backend = _backend_with_job_screen(monkeypatch)
    backend.set_tags_to_assert({"mustmatch": "openqa-login", "timeout": 30})
    backend.assert_screen_deadline = 1030.0
    monkeypatch.setattr("os_autoinst.backend.base.time.time", lambda: 1000.0)
    response = backend.check_asserted_screen()
    assert isinstance(response, dict)
    found = response["found"]
    assert isinstance(found, dict)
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
