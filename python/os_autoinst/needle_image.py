# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Needle image loading and the shared image cache matching needle.pm."""

from __future__ import annotations

import ctypes
import operator
from typing import TYPE_CHECKING

from os_autoinst import core

if TYPE_CHECKING:
    from os_autoinst.needle import Needle

SYM_REPLACERECT = "tinycv_image_replacerect"
SYM_COPYRECT = "tinycv_image_copyrect"

_image_cache: dict[str, dict[str, object]] = {}
_image_cache_tick = 0


def replace_image_rect(image: core.Image, x: int, y: int, width: int, height: int) -> None:
    """Mask specified rectangular region of image with zero pixels."""
    lib = core.load()
    fn = getattr(lib, SYM_REPLACERECT)
    fn.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_long, ctypes.c_long, ctypes.c_long]
    fn.restype = None
    fn(image.pointer, x, y, width, height)


def copy_image_rect(image: core.Image, x: int, y: int, width: int, height: int) -> core.Image | None:
    """Return a new Image subregion cut from source image."""
    lib = core.load()
    fn = getattr(lib, SYM_COPYRECT)
    fn.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_long, ctypes.c_long, ctypes.c_long]
    fn.restype = ctypes.c_void_p
    ptr = fn(image.pointer, x, y, width, height)
    return core.Image(ptr) if ptr else None


def load_image(image_path: str, areas: list[dict[str, object]]) -> dict[str, object] | None:
    """Load an image file and blank its exclude areas."""
    image = core.Image.read(image_path)
    if not image:
        return None
    for area in areas:
        if area.get("type") == "exclude":
            replace_image_rect(
                image,
                int(area["xpos"]),  # type: ignore[arg-type]
                int(area["ypos"]),  # type: ignore[arg-type]
                int(area["width"]),  # type: ignore[arg-type]
                int(area["height"]),  # type: ignore[arg-type]
            )
    return {"image": image, "image_path": image_path}


def image_with_cache(needle: Needle) -> core.Image | None:
    """Return the needle image from the cache, decoding and storing it first."""
    global _image_cache_tick  # ruff: ignore[global-statement]
    item = _image_cache.get(needle.png)
    if not item:
        new_item = load_image(needle.png, needle.area)
        if not new_item:
            return None
        _image_cache[needle.png] = new_item
        item = new_item
    _image_cache_tick += 1
    item["last_use"] = _image_cache_tick
    res: object = item["image"]
    return res if isinstance(res, core.Image) else None


def image_for(needle: Needle, area: dict[str, object] | None = None) -> core.Image | None:
    """Return the needle image, or a cropped area rectangle of it."""
    image = image_with_cache(needle)
    if not image:
        return None
    if not area:
        return image
    if "img" not in area:
        area["img"] = copy_image_rect(
            image,
            int(area["xpos"]),  # type: ignore[arg-type]
            int(area["ypos"]),  # type: ignore[arg-type]
            int(area["width"]),  # type: ignore[arg-type]
            int(area["height"]),  # type: ignore[arg-type]
        )
    res: object = area.get("img")
    return res if isinstance(res, core.Image) else None


def reset_image_cache() -> None:
    """Drop every cached image so a fresh needle set starts clean."""
    global _image_cache_tick  # ruff: ignore[global-statement]
    _image_cache.clear()
    _image_cache_tick = 0


def clean_image_cache(limit: int = 30) -> None:
    """Prune least-recently-used images until cache size reaches limit."""
    global _image_cache_tick  # ruff: ignore[global-statement]
    cache_items = list(_image_cache.values())
    cache_size = len(cache_items)
    to_delete = cache_size - limit
    if to_delete <= 0 or to_delete > cache_size:
        return

    sorted_items = sorted(cache_items, key=operator.itemgetter("last_use"))  # type: ignore[arg-type]
    min_last_use = _image_cache_tick if to_delete == cache_size else int(sorted_items[to_delete]["last_use"])  # type: ignore[arg-type]
    _image_cache_tick -= min_last_use

    for idx, item in enumerate(sorted_items):
        if idx < to_delete:
            del _image_cache[str(item["image_path"])]
        else:
            item["last_use"] = int(item["last_use"]) - min_last_use  # type: ignore[call-overload]


def image_cache_size() -> int:
    """Return number of cached images."""
    return len(_image_cache)
