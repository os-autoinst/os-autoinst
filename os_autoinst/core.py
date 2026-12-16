# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Typed ctypes binding for the Rust tinycv image core.

The shared object is the plain C ABI implemented by ``rust/os-autoinst-core``.
Only marshalling happens here; every operation and every pixel comes from the
Rust core, so this module cannot drift from it.
"""

from __future__ import annotations

import ctypes
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Self

REPOSITORY = Path(__file__).resolve().parents[1]
DEFAULT_LIBRARY = REPOSITORY / "rust/target/release/libos_autoinst_core.so"
COORDINATES = 2

_FUNCTIONS: dict[str, object] = {}


def library_path() -> Path:
    """Return the configured core library path."""
    return Path(os.environ.get("OS_AUTOINST_CORE_LIB", DEFAULT_LIBRARY))


def load(path: Path | None = None) -> ctypes.CDLL:
    """Load the core library and declare the C ABI signatures."""
    library = ctypes.CDLL(str(path or library_path()))
    signatures = {
        "tinycv_image_read": ([ctypes.c_char_p], ctypes.c_void_p),
        "tinycv_image_write": ([ctypes.c_void_p, ctypes.c_char_p], ctypes.c_int),
        "tinycv_image_xres": ([ctypes.c_void_p], ctypes.c_long),
        "tinycv_image_yres": ([ctypes.c_void_p], ctypes.c_long),
        "tinycv_image_destroy": ([ctypes.c_void_p], None),
        "tinycv_image_copy": ([ctypes.c_void_p], ctypes.c_void_p),
        "tinycv_image_replacerect": (
            [ctypes.c_void_p, ctypes.c_long, ctypes.c_long, ctypes.c_long, ctypes.c_long],
            ctypes.c_int,
        ),
        "tinycv_image_similarity": ([ctypes.c_void_p, ctypes.c_void_p], ctypes.c_double),
        "tinycv_image_scale": ([ctypes.c_void_p, ctypes.c_int, ctypes.c_int], ctypes.c_void_p),
        "tinycv_image_search": (
            [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_long,
                ctypes.c_long,
                ctypes.c_long,
                ctypes.c_long,
                ctypes.c_long,
                ctypes.POINTER(ctypes.c_double),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_size_t),
            ],
            None,
        ),
    }
    for name, (argument_types, result_type) in signatures.items():
        function = getattr(library, name)
        function.argtypes = argument_types
        function.restype = result_type
        _FUNCTIONS[name] = function
    return library


def _call(name: str, *arguments: object) -> object:
    """Invoke a declared C ABI function."""
    return _FUNCTIONS[name](*arguments)  # type: ignore[operator]


_library = load()


@dataclass(frozen=True)
class Rect:
    """Region of a needle to look for, in needle coordinates."""

    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class Match:
    """Where the needle was found and how similar it is, in the 0..1 scale."""

    x: int
    y: int
    similarity: float


class Image:
    """Owned BGR image; the pointer belongs to the Rust core."""

    def __init__(self, pointer: int) -> None:
        """Wrap an existing core pointer."""
        if not pointer:
            message = "image pointer must not be null"
            raise ValueError(message)
        self._pointer = pointer

    @classmethod
    def read(cls, path: str | Path) -> Image | None:
        """Decode a PNG, PPM or JPEG file, or return None when it cannot be read."""
        pointer = _call("tinycv_image_read", os.fsencode(path))
        return None if not pointer else cls(pointer)  # type: ignore[arg-type]

    @property
    def pointer(self) -> int:
        """Underlying core pointer, for tests and interop."""
        return self._pointer

    @property
    def width(self) -> int:
        """Pixel width."""
        return int(_call("tinycv_image_xres", self._pointer))  # type: ignore[arg-type]

    @property
    def height(self) -> int:
        """Pixel height."""
        return int(_call("tinycv_image_yres", self._pointer))  # type: ignore[arg-type]

    def write(self, path: str | Path) -> bool:
        """Encode to PNG or PPM, chosen by extension."""
        return _call("tinycv_image_write", self._pointer, os.fsencode(path)) == 1

    def write_with_thumbnail(self, path: str | Path) -> bool:
        """Write the image plus the 45-pixel-high thumbnail openQA serves from ``.thumbs``."""
        target = Path(path)
        if not self.write(target):
            return False
        return self.write_thumbnail(target)

    @classmethod
    def write_encoded_with_thumbnail(cls, path: str | Path, raw: bytes) -> bool:
        """Write encoded bytes as a real PNG with its thumbnail, or the raw bytes when undecodable."""
        target = Path(path)
        image = decode(raw)
        if image is None:
            target.write_bytes(raw)
            return False
        with image:
            return image.write_with_thumbnail(target)

    def write_thumbnail(self, path: str | Path) -> bool:
        """Write only the 45-pixel-high thumbnail that belongs next to ``path``."""
        target = Path(path)
        thumbnails = target.parent / ".thumbs"
        thumbnails.mkdir(exist_ok=True)
        with self.scale(self.width * 45 // self.height, 45) as thumbnail:
            return thumbnail.write(thumbnails / target.name)

    def copy(self) -> Image:
        """Return an independent copy of the image."""
        return Image(_call("tinycv_image_copy", self._pointer))  # type: ignore[arg-type]

    def replace_rect(self, x: int, y: int, width: int, height: int) -> bool:
        """Fill a rectangle green like the legacy ``replacerect``."""
        return _call("tinycv_image_replacerect", self._pointer, x, y, width, height) == 0

    def scale(self, width: int, height: int) -> Image:
        """Return a scaled copy with the Rust core's OpenCV-compatible filter."""
        return Image(_call("tinycv_image_scale", self._pointer, width, height))  # type: ignore[arg-type]

    def search(self, needle: Image, roi: Rect, margin: int = 0) -> Match | None:
        """Search ``needle`` in this image; None means the core rejected the input."""
        similarity = ctypes.c_double(0.0)
        found = (ctypes.c_int * COORDINATES)(0, 0)
        count = ctypes.c_size_t(0)
        _call(
            "tinycv_image_search",
            self._pointer,
            needle._pointer,
            roi.x,
            roi.y,
            roi.width,
            roi.height,
            margin,
            ctypes.byref(similarity),
            found,
            ctypes.byref(count),
        )
        if count.value < COORDINATES:
            return None
        return Match(found[0], found[1], similarity.value)

    def ppm_data(self) -> bytes:
        """Return the image encoded as binary PPM."""
        with tempfile.NamedTemporaryFile(suffix=".ppm", delete=False) as handle:
            path = Path(handle.name)
        try:
            if not self.write(path):
                return b""
            return path.read_bytes()
        finally:
            path.unlink(missing_ok=True)

    def similarity(self, other: Image) -> int:
        """Return the tinycv similarity score against another image."""
        return int(_call("tinycv_image_similarity", self._pointer, other._pointer))

    def close(self) -> None:
        """Release the core image; safe on a half-built or already closed object."""
        pointer = getattr(self, "_pointer", 0)
        if pointer:
            _call("tinycv_image_destroy", pointer)
            self._pointer = 0

    def __enter__(self) -> Self:
        """Enter a context manager."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Release the image when the context ends."""
        self.close()

    def __del__(self) -> None:
        """Release the image when it is garbage collected."""
        self.close()


def decode(raw: bytes) -> Image | None:
    """Decode PNG, PPM or JPEG bytes, or return None when they cannot be decoded."""
    if not raw:
        return None
    with tempfile.NamedTemporaryFile(suffix=".image", delete=False) as handle:
        handle.write(raw)
        path = Path(handle.name)
    try:
        return Image.read(path)
    finally:
        path.unlink(missing_ok=True)
