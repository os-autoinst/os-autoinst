# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""ctypes facade over the Rust core's VNC image functions."""

from __future__ import annotations

import ctypes
import tempfile

from os_autoinst import core


class _Tuple3(ctypes.Structure):
    """Three native longs returned by the colour-map getter."""

    _fields_ = [("red", ctypes.c_long), ("green", ctypes.c_long), ("blue", ctypes.c_long)]


class _Native:
    """Thin ctypes facade over the VNC image functions of the Rust core."""

    def __init__(self) -> None:
        """Bind the VNC-specific C ABI symbols."""
        library = core.load()
        self._new = self._bind(library, "tinycv_image_new", [ctypes.c_long, ctypes.c_long], ctypes.c_void_p)
        self._vncinfo = self._bind(
            library,
            "tinycv_vncinfo_new",
            [ctypes.c_bool, ctypes.c_bool, *([ctypes.c_uint] * 7)],
            ctypes.c_void_p,
        )
        self._get_colour = self._bind(
            library,
            "tinycv_vncinfo_get_color",
            [
                ctypes.c_void_p,
                ctypes.c_uint,
                ctypes.POINTER(ctypes.c_long),
                ctypes.POINTER(ctypes.c_long),
                ctypes.POINTER(ctypes.c_long),
            ],
            None,
        )
        self._set_colour = self._bind(
            library,
            "tinycv_vncinfo_set_color",
            [ctypes.c_void_p, *([ctypes.c_uint] * 4)],
            None,
        )
        self._fill = self._bind(
            library,
            "tinycv_image_fill_pixel",
            [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, *([ctypes.c_long] * 4)],
            ctypes.c_int,
        )
        self._raw = self._bind(
            library,
            "tinycv_image_map_raw_data",
            [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, *([ctypes.c_uint] * 4), ctypes.c_void_p],
            ctypes.c_int,
        )
        self._rgb555 = self._bind(
            library,
            "tinycv_image_map_raw_data_rgb555",
            [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t],
            ctypes.c_int,
        )
        self._zrle = self._bind(
            library,
            "tinycv_image_map_raw_data_zrle",
            [ctypes.c_void_p, *([ctypes.c_long] * 4), ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t],
            ctypes.c_long,
        )
        self._ast2100 = self._bind(
            library,
            "tinycv_image_map_raw_data_ast2100",
            [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t],
            None,
        )
        self._blend = self._bind(
            library,
            "tinycv_image_blend",
            [ctypes.c_void_p, ctypes.c_void_p, *([ctypes.c_long] * 2)],
            ctypes.c_int,
        )
        self._copyrect = self._bind(
            library,
            "tinycv_image_copyrect",
            [ctypes.c_void_p, *([ctypes.c_long] * 4)],
            ctypes.c_void_p,
        )
        self._xres = self._bind(library, "tinycv_image_xres", [ctypes.c_void_p], ctypes.c_long)

    @staticmethod
    def _bind(library: ctypes.CDLL, name: str, arguments: list[object], result: object) -> object:
        function = getattr(library, name)
        function.argtypes = arguments
        function.restype = result
        return function

    @staticmethod
    def _require_info(info: int) -> None:
        if not info:
            msg = "VNC pixel format must not be null"
            raise ValueError(msg)

    def new_image(self, width: int, height: int) -> core.Image:
        """Allocate a framebuffer through the Rust core."""
        return core.Image(self._new(width, height))

    def vncinfo(self, *, conversion: bool, true_colour: bool, bpp: int, pix: dict[str, int]) -> int:
        """Build a VNC pixel-format description and return its pointer."""
        return self._vncinfo(
            conversion,
            true_colour,
            bpp,
            pix["red_max"],
            pix["red_shift"],
            pix["green_max"],
            pix["green_shift"],
            pix["blue_max"],
            pix["blue_shift"],
        )

    def get_colour(self, info: int, index: int) -> tuple[int, int, int]:
        """Return the RGB colour map entry at index."""
        first = ctypes.c_long()
        second = ctypes.c_long()
        third = ctypes.c_long()
        self._get_colour(info, index, ctypes.byref(first), ctypes.byref(second), ctypes.byref(third))
        return (first.value, second.value, third.value)

    def set_colour(self, info: int, index: int, red: int, green: int, blue: int) -> None:
        """Store one RGB colour map entry."""
        self._set_colour(info, index, red, green, blue)

    def fill_pixel(self, image: core.Image, data: bytes, info: int, rect: tuple[int, int, int, int]) -> None:
        """Fill a rectangle with one encoded pixel."""
        self._require_info(info)
        status = self._fill(image.pointer, data, len(data), info, *rect)
        if status < 0:
            x, y, width, height = rect
            msg = "fill_pixel: data is shorter than one pixel"
            if status != -1:
                msg = f"fill_pixel: rectangle {x},{y} {width}x{height} is outside the image"
            raise ValueError(msg)

    def map_raw_data(self, image: core.Image, data: bytes, info: int, rect: tuple[int, int, int, int]) -> None:
        """Map a raw-client-format rectangle into the framebuffer."""
        self._require_info(info)
        status = self._raw(image.pointer, data, len(data), *rect, info)
        if status < 0:
            x, y, width, height = rect
            msg = f"map_raw_data: data is shorter than {width}x{height} pixels"
            if status != -1:
                msg = f"map_raw_data: rectangle {x},{y} {width}x{height} is outside the image"
            raise ValueError(msg)

    def map_rgb555(self, image: core.Image, data: bytes) -> None:
        """Map a 16-bit RGB555 image."""
        self._rgb555(image.pointer, data, len(data))

    def map_zrle(self, image: core.Image, info: int, rect: tuple[int, int, int, int], data: bytes) -> int:
        """Map one ZRLE rectangle and return the number of decoded bytes."""
        self._require_info(info)
        return self._zrle(image.pointer, *rect, info, data, len(data))

    def map_ast2100(self, image: core.Image, data: bytes) -> None:
        """Decode one ast2100 JPEG-like frame."""
        self._ast2100(image.pointer, data, len(data))

    @staticmethod
    def image_from_jpeg(data: bytes) -> core.Image | None:
        """Decode JPEG bytes by passing them through the core's file decoder."""
        with tempfile.NamedTemporaryFile(suffix=".jpeg") as handle:
            handle.write(data)
            handle.flush()
            return core.Image.read(handle.name)

    def blend(self, image: core.Image, source: core.Image, x: int, y: int) -> None:
        """Blend source into image at the given offset."""
        status = self._blend(image.pointer, source.pointer, x, y)
        if status < 0:
            msg = f"blend: source at {x},{y} does not fit the image"
            raise ValueError(msg)

    def copyrect(self, image: core.Image, rect: tuple[int, int, int, int]) -> core.Image:
        """Return a copy of a rectangle from image."""
        pointer = self._copyrect(image.pointer, *rect)
        if not pointer:
            x, y, width, height = rect
            msg = f"copyrect: rectangle {x},{y} {width}x{height} does not fit the image"
            raise ValueError(msg)
        return core.Image(pointer)

    def xres(self, image: core.Image) -> int:
        """Return the image width."""
        return self._xres(image.pointer)


_NATIVE: _Native | None = None


def _native() -> _Native:
    """Return the lazily loaded native facade."""
    global _NATIVE  # ruff: ignore[global-statement]
    if _NATIVE is None:
        _NATIVE = _Native()
    return _NATIVE
