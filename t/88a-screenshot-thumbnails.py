# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[builtin-import-shadowing, private-member-access]

"""Screenshot thumbnails land in ``.thumbs`` like the legacy ``write_with_thumbnail``."""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from os_autoinst import basetest, core, testapi_screen, vars  # ruff: ignore[module-import-not-at-top-of-file]

SCENE = ROOT / "t/data/bootmenu.test.png"
WIDTH = 1024
HEIGHT = 768
THUMBNAIL_WIDTH = 60
THUMBNAIL_HEIGHT = 45


@pytest.fixture(autouse=True)
def _result_dir(tmp_path: Path) -> None:
    vars.clear_vars()
    vars.set_var("RESULT_DIR", str(tmp_path))


def screenshot() -> core.Image:
    """Return a 1024x768 screenshot the way the backend captures one."""
    source = core.Image.read(SCENE)
    assert source is not None
    with source:
        return source.scale(WIDTH, HEIGHT)


def png_color_type(path: Path) -> int:
    """Return the PNG colour type; 2 means truecolour RGB."""
    header = path.read_bytes()[:26]
    assert header[:8] == b"\x89PNG\r\n\x1a\n"
    assert header[24] == 8
    return header[25]


def assert_thumbnail(path: Path) -> None:
    """Assert the openQA thumbnail next to ``path`` is a 60x45 RGB PNG."""
    thumbnail_path = path.parent / ".thumbs" / path.name
    assert thumbnail_path.is_file()
    assert png_color_type(thumbnail_path) == 2
    with core.Image.read(thumbnail_path) as thumbnail:
        assert (thumbnail.width, thumbnail.height) == (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT)


def test_write_with_thumbnail_keeps_full_image_and_writes_scaled_thumbnail(tmp_path: Path) -> None:
    path = tmp_path / "shot.png"
    with screenshot() as image:
        assert image.write_with_thumbnail(path)
    assert png_color_type(path) == 2
    with core.Image.read(path) as full:
        assert (full.width, full.height) == (WIDTH, HEIGHT)
    assert_thumbnail(path)


def test_write_with_thumbnail_reports_a_failed_full_write(tmp_path: Path) -> None:
    path = tmp_path / "shot.gif"
    with screenshot() as image:
        assert not image.write_with_thumbnail(path)
    assert not (tmp_path / ".thumbs").exists()


def test_save_backend_screenshot_keeps_raw_bytes_and_adds_thumbnail(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    with screenshot() as image:
        assert image.write(source)
    raw = source.read_bytes()
    screenshot_path = tmp_path / "005.png"

    basetest._save_backend_screenshot("005.png", {"image": base64.b64encode(raw).decode()})

    assert screenshot_path.read_bytes() == raw
    assert png_color_type(screenshot_path) == 2
    assert_thumbnail(screenshot_path)


def test_screen_record_raw_path_keeps_bytes_and_adds_thumbnail(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    with screenshot() as image:
        assert image.write(source)
    raw = source.read_bytes()
    screenshot_path = tmp_path / "bootloader-1.png"

    testapi_screen._write_screenshot({"screenshot": "bootloader-1.png"}, base64.b64encode(raw).decode())

    assert screenshot_path.read_bytes() == raw
    assert_thumbnail(screenshot_path)
