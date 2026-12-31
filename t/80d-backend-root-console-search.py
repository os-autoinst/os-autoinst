# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-function, undocumented-public-class, undocumented-public-init, no-self-use]

from pathlib import Path

import pytest
from backend_helpers import make_backend

from os_autoinst import core, needle
from os_autoinst.backend.base import Backend

FIXTURES = Path(__file__).parent / "data/059-root-console"
NEEDLE_JSON = FIXTURES / "shutdown-root-console-20220714.json"
NEEDLE_PNG = FIXTURES / "shutdown-root-console-20220714.png"
SCREENSHOT = FIXTURES / "o3-6382921-prepare-5.png"
ROI = core.Rect(0, 18, 116, 10)
MATCH_LEVEL = 0.8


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


def test_job_root_console_needle_only_matches_in_a_full_screen_search() -> None:
    """The 2026-12-03 o3 screen has the prompt at y=194, outside the needle area plus margin."""
    scene = core.Image.read(SCREENSHOT)
    reference = core.Image.read(NEEDLE_PNG)
    assert scene is not None
    assert reference is not None
    with scene, reference:
        partial = scene.search(reference, ROI, 50)
        assert partial is not None
        assert partial.similarity < MATCH_LEVEL
        assert scene.search(reference, ROI, 69) is not None
        found = scene.search(reference, ROI, 1024)
        assert found is not None
        assert (found.x, found.y) == (0, 194)
        assert found.similarity >= MATCH_LEVEL


def test_assert_screen_retries_with_a_full_screen_search_every_five_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """backend/baseclass.pm searches the whole screen at every five-second boundary."""
    backend = _backend_with_job_screen(monkeypatch)
    now = [1000.0]
    monkeypatch.setattr("os_autoinst.backend.base.time.time", lambda: now[0])
    backend.set_tags_to_assert({"mustmatch": "root-console", "timeout": 30})
    now[0] = 1000.5
    assert backend.check_asserted_screen() is None
    now[0] = 1005.0
    found = backend.check_asserted_screen()
    assert isinstance(found, dict)
    needle_result = found["found"]
    assert isinstance(needle_result, dict)
    candidate = needle_result["needle"]
    assert isinstance(candidate, dict)
    assert candidate["tags"] == ["root-console"]
