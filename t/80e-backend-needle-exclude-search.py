# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-function]

from pathlib import Path

import pytest
from backend_helpers import match_needle

from os_autoinst import core, needle

FIXTURES = Path(__file__).parent / "data/059-bootloader-net-source"
NEEDLE_JSON = FIXTURES / "inst-instsourcedialog-http-20191213.json"
NEEDLE_PNG = FIXTURES / "inst-instsourcedialog-http-20191213.png"
SCREENSHOT = FIXTURES / "o3-6384325-bootloader-9.png"
ROI = core.Rect(233, 145, 333, 189)
MATCH_LEVEL = 0.96


@pytest.fixture(autouse=True)
def _reset_needle_state() -> None:
    needle.set_needles_dir(None)
    needle.reset_image_cache()
    needle.needles.clear()
    needle.tags.clear()


def test_the_real_job_screenshot_matches_the_source_dialog_needle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """o3 job 6384325 showed the NET source dialog, but the engine's search missed it."""
    found = match_needle(monkeypatch, FIXTURES, NEEDLE_JSON, SCREENSHOT)
    assert found is not None
    area = found["area"][0]
    assert area["result"] == "ok"
    assert (area["x"], area["y"]) == (ROI.x, ROI.y)
    assert area["similarity"] >= MATCH_LEVEL


def test_exclude_areas_must_be_masked_on_the_scene_as_well_as_the_needle() -> None:
    """backend/baseclass.pm blanks exclude areas in a scene copy before searching."""
    needle.set_needles_dir(FIXTURES)
    loaded = needle.Needle(NEEDLE_JSON)
    assert loaded is not None
    reference = loaded.get_image()
    scene = core.Image.read(SCREENSHOT)
    assert reference is not None
    assert scene is not None
    with scene, reference:
        unmasked = scene.search(reference, ROI, 69)
        assert unmasked is not None
        assert unmasked.similarity < MATCH_LEVEL
        masked = scene.copy()
        for area in loaded.area:
            if area.get("type") == "exclude":
                assert masked.replace_rect(
                    int(area["xpos"]),
                    int(area["ypos"]),
                    int(area["width"]),
                    int(area["height"]),
                )
        with masked:
            found = masked.search(reference, ROI, 69)
        assert found is not None
        assert (found.x, found.y) == (ROI.x, ROI.y)
        assert found.similarity >= MATCH_LEVEL
