#!/usr/bin/env python3
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the Python ctypes binding over the same corpus values as the Rust core."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from os_autoinst import core  # ruff: ignore[module-import-not-at-top-of-file]

SCENE = "t/data/bootmenu.test.png"
NEEDLE = "t/imgsearch/kde-logo.png"


def fnv1a(data: bytes) -> int:
    """64-bit FNV-1a, the corpus checksum both sides compute."""
    value = 0xCBF29CE484222325
    for byte in data:
        value ^= byte
        value = (value * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return value


def ppm_bytes(image: core.Image) -> bytes:
    """Encode an image as PPM and return the file bytes."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "image.ppm"
        assert image.write(path)
        return path.read_bytes()


def test_library_path_and_load() -> None:
    """The library path honours the environment and the loader accepts it explicitly."""
    original = os.environ.get("OS_AUTOINST_CORE_LIB")
    try:
        os.environ["OS_AUTOINST_CORE_LIB"] = str(core.DEFAULT_LIBRARY)
        assert core.library_path() == core.DEFAULT_LIBRARY
    finally:
        if original is None:
            del os.environ["OS_AUTOINST_CORE_LIB"]
        else:
            os.environ["OS_AUTOINST_CORE_LIB"] = original
    assert core.library_path() == core.DEFAULT_LIBRARY
    assert core.load(core.DEFAULT_LIBRARY) is not None


def test_null_pointer_rejected() -> None:
    """A null core pointer cannot be wrapped."""
    error = None
    try:
        core.Image(0)
    except ValueError as caught:
        error = caught
    assert error is not None
    assert "null" in str(error)


def test_read_and_dimensions() -> None:
    """PNG and PPM decode to the same size the Rust corpus sees, and a miss returns None."""
    assert core.Image.read("/nonexistent/missing.png") is None
    with core.Image.read(SCENE) as scene, core.Image.read(NEEDLE) as needle:
        assert (scene.width, scene.height) == (800, 600)
        assert (needle.width, needle.height) == (63, 64)
        assert scene.pointer != 0
        assert fnv1a(ppm_bytes(needle)) == 0x14D6C4404C167DF1
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "image.ppm"
        with core.Image.read(NEEDLE) as needle:
            assert needle.write(path)
            with core.Image.read(path) as decoded:
                assert (decoded.width, decoded.height) == (63, 64)


def test_ppm_data_returns_empty_when_encoding_fails(monkeypatch) -> None:
    """A failed image write returns no PPM bytes."""
    with core.Image.read(NEEDLE) as needle:
        monkeypatch.setattr(core.Image, "write", lambda *_args: False)
        assert needle.ppm_data() == b""


def test_write_unsupported_extension() -> None:
    """An encoder the migration does not keep reports failure."""
    with core.Image.read(NEEDLE) as needle, tempfile.TemporaryDirectory() as directory:
        assert not needle.write(Path(directory) / "image.gif")


def test_decode_empty_bytes_returns_none() -> None:
    assert core.decode(b"") is None


def test_scale_matches_the_corpus() -> None:
    """Shrinking, the 2x area path, odd ratios and grey padding keep the C++ bytes."""
    with core.Image.read(SCENE) as scene:
        for width, height, checksum in [
            (30, 30, 0x50F8DE9E16FD9797),
            (37, 29, 0x91D23BD5FCBAE519),
            (63, 64, 0xF5223671BC39D239),
        ]:
            with scene.scale(width, height) as scaled:
                assert (scaled.width, scaled.height) == (width, height)
                assert fnv1a(ppm_bytes(scaled)) == checksum


def test_search_matches_the_corpus() -> None:
    """The four real needle hints return the C++ locations and similarities."""
    with core.Image.read(SCENE) as scene, core.Image.read(NEEDLE) as needle:
        for args, expected in [
            ((0, 0, 50, 50, 10), (1, 7, 0.0)),
            ((10, 10, 20, 20, 0), (126, 93, 0.0)),
            ((0, 0, 63, 64, 40), (1, 11, 0.0)),
            ((5, 7, 10, 12, 20), (73, 45, 0.0)),
        ]:
            found = scene.search(needle, core.Rect(*args[:4]), args[4])
            assert found == core.Match(*expected)
        assert scene.search(needle, core.Rect(-1, 0, 50, 50), 10) == core.Match(0, 0, 0.0)
        assert scene.search(needle, core.Rect(0, 600, 50, 50), 10) == core.Match(0, 0, 0.0)
        assert scene.search(needle, core.Rect(10, 10, -20, -20), 10) == core.Match(0, 0, 0.0)
        assert scene.search(needle, core.Rect(10, 10, 0, 0), 10) == core.Match(0, 0, 0.0)


def test_search_rejects_empty_images() -> None:
    """An empty image makes the core answer without coordinates."""
    with core.Image.read(SCENE) as scene, core.Image.read(NEEDLE):
        empty = scene.scale(0, 0)
        assert empty.width == 0
        assert scene.search(empty, core.Rect(0, 0, 1, 1), 0) is None
        empty.close()
        empty.close()


def test_ppm_data_and_similarity() -> None:
    """ppm_data matches the file encoder and a copy scores as identical."""
    with core.Image.read(NEEDLE) as needle:
        assert needle.ppm_data() == ppm_bytes(needle)
        with needle.scale(63, 64) as copy:
            assert copy.similarity(needle) == 1_000_000
        with needle.scale(0, 0) as empty:
            assert empty.ppm_data() == b""


def test_png_roundtrip_is_lossless() -> None:
    """Writing PNG and reading it back keeps every pixel."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "image.png"
        with core.Image.read(NEEDLE) as needle:
            before = fnv1a(ppm_bytes(needle))
            assert needle.write(path)
            with core.Image.read(path) as decoded:
                assert fnv1a(ppm_bytes(decoded)) == before


def main() -> int:
    """Run every test in file order and report progress."""
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print(f"ok {test.__name__}")
    print(f"{len(tests)} tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
