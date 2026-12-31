# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-function]

from pathlib import Path

import pytest
from backend_helpers import make_backend

from os_autoinst import core, needle
from os_autoinst.basetest import serialize_match

FIXTURES = Path(__file__).parent / "data/059-bootloader-net-source"
NEEDLE_JSON = FIXTURES / "inst-instsourcedialog-http-20191213.json"
OTHER_SCREENSHOT = Path(__file__).parent / "data/059-root-console/o3-6382921-prepare-5.png"


@pytest.fixture(autouse=True)
def _reset_needle_state() -> None:
    needle.set_needles_dir(None)
    needle.reset_image_cache()
    needle.needles.clear()
    needle.tags.clear()


def _timed_out_candidates(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    needle.set_needles_dir(FIXTURES)
    loaded = needle.Needle(NEEDLE_JSON)
    assert loaded is not None
    backend = make_backend(monkeypatch, variables={"XRES": 1024, "YRES": 768})
    backend.last_image = core.Image.read(OTHER_SCREENSHOT)
    backend.assert_screen_needles = [loaded]
    backend.assert_screen_deadline = 930.0
    monkeypatch.setattr("os_autoinst.backend.base.time.time", lambda: 1000.0)
    response = backend.check_asserted_screen()
    assert isinstance(response, dict)
    assert response.get("timeout")
    screens = response.get("failed_screens") or []
    assert screens
    return screens[0].get("candidates") or []


def test_a_timed_out_search_reports_the_candidate_needle_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """Candidate needles are resolved by the name/json pair in the result details."""
    candidates = _timed_out_candidates(monkeypatch)
    assert len(candidates) == 1
    candidate = candidates[0]
    needle_data = candidate["needle"]
    assert isinstance(needle_data, dict)
    assert needle_data["name"] == "inst-instsourcedialog-http-20191213"
    assert needle_data["file"] == "inst-instsourcedialog-http-20191213.json"


def test_candidate_areas_carry_numeric_match_data(monkeypatch: pytest.MonkeyPatch) -> None:
    """A candidate without x/y/w/h leaves the needle editor unable to draw its areas."""
    candidates = _timed_out_candidates(monkeypatch)
    areas = candidates[0]["area"]
    assert isinstance(areas, list)
    assert areas
    for area in areas:
        assert area["result"] in {"ok", "fail"}
        assert all(isinstance(area[key], int) for key in ("x", "y", "w", "h"))
        assert 0.0 <= float(area["similarity"]) <= 1.0


def test_candidate_error_is_a_float_openqa_can_score(monkeypatch: pytest.MonkeyPatch) -> None:
    """Candidates carry the `error` score openQA maps back to a percentage."""
    candidates = _timed_out_candidates(monkeypatch)
    error = candidates[0]["error"]
    assert isinstance(error, float)
    assert 0.0 <= error <= 1.0


def test_serialized_candidates_reach_the_details_with_name_and_area(monkeypatch: pytest.MonkeyPatch) -> None:
    """basetest.pm stores the candidate needle itself, not only its match areas."""
    candidates = _timed_out_candidates(monkeypatch)
    serialized = serialize_match(candidates[0])
    assert serialized["name"] == "inst-instsourcedialog-http-20191213"
    assert serialized["json"] == "inst-instsourcedialog-http-20191213.json"
    assert serialized["area"]
    assert serialized["area"][0]["w"] > 0
