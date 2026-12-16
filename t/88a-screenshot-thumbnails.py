# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[builtin-import-shadowing, private-member-access]

"""Backend screenshot bytes become real PNGs with the ``.thumbs`` entry openQA serves."""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from os_autoinst import basetest, core, log, testapi_screen, vars  # ruff: ignore[module-import-not-at-top-of-file]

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


def ppm_bytes() -> bytes:
    """Return backend-style PPM bytes for the 1024x768 screenshot."""
    with screenshot() as image:
        return image.ppm_data()


def warnings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Capture ``log.fctwarn`` calls."""
    messages: list[str] = []
    monkeypatch.setattr(log, "fctwarn", messages.append)
    return messages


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


def test_save_backend_screenshot_decodes_ppm_into_png_and_thumbnail(tmp_path: Path) -> None:
    screenshot_path = tmp_path / "005.png"

    basetest._save_backend_screenshot("005.png", {"image": base64.b64encode(ppm_bytes()).decode()})

    assert png_color_type(screenshot_path) == 2
    with core.Image.read(screenshot_path) as full:
        assert (full.width, full.height) == (WIDTH, HEIGHT)
    assert_thumbnail(screenshot_path)


def test_save_backend_screenshot_warns_and_keeps_undecodable_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    messages = warnings(monkeypatch)

    basetest._save_backend_screenshot("005.png", {"image": base64.b64encode(b"not an image").decode()})

    assert (tmp_path / "005.png").read_bytes() == b"not an image"
    assert any("005.png" in message for message in messages)
    assert not (tmp_path / ".thumbs").exists()


def test_write_screenshot_decodes_ppm_into_png_and_thumbnail(tmp_path: Path) -> None:
    screenshot_path = tmp_path / "bootloader-1.png"

    testapi_screen._write_screenshot({"screenshot": "bootloader-1.png"}, base64.b64encode(ppm_bytes()).decode())

    assert png_color_type(screenshot_path) == 2
    with core.Image.read(screenshot_path) as full:
        assert (full.width, full.height) == (WIDTH, HEIGHT)
    assert_thumbnail(screenshot_path)


def test_write_screenshot_warns_and_keeps_undecodable_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    messages = warnings(monkeypatch)

    testapi_screen._write_screenshot({"screenshot": "bootloader-1.png"}, base64.b64encode(b"not an image").decode())

    assert (tmp_path / "bootloader-1.png").read_bytes() == b"not an image"
    assert any("bootloader-1.png" in message for message in messages)
    assert not (tmp_path / ".thumbs").exists()
