# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Needle JSON and image management matching needle.pm."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING

from os_autoinst import core, log
from os_autoinst import vars as autoinst_vars
from os_autoinst.needle_area import is_click_point_valid, parse_areas
from os_autoinst.needle_git import checkout_git_refspec
from os_autoinst.needle_image import (
    clean_image_cache,
    copy_image_rect,
    image_cache_size,
    image_for,
    image_with_cache,
    load_image,
    replace_image_rect,
    reset_image_cache,
)
from os_autoinst.needle_tags import (
    all_needles,
    has_property,
    needle_tags,
    needles,
    property_value,
    register,
    tags,
    tags_search,
    unregister,
)
from os_autoinst.needle_tags import (
    clear as clear_registry,
)

if TYPE_CHECKING:
    from collections.abc import Callable

ERR_UNINITIALIZED = "needles not initialized via needle::init() before needle constructor called"

__all__ = [
    "Needle",
    "all_needles",
    "checkout_git_refspec",
    "clean_image_cache",
    "copy_image_rect",
    "default_needles_dir",
    "image_cache_size",
    "init",
    "is_click_point_valid",
    "needle_tags",
    "needles",
    "needles_dir",
    "register",
    "replace_image_rect",
    "reset_image_cache",
    "set_needles_dir",
    "tags",
    "tags_search",
    "unregister",
    "wrap_match",
]

cleanuphandler: Callable[[], None] | None = None
_needles_dir: str | None = None


class Needle:
    """Needle descriptor and match area definition matching needle.pm."""

    def __new__(cls, *args: object, **kwargs: object) -> Needle | None:
        """Construct needle, returning None if file is broken or validation fails."""
        instance = super().__new__(cls)
        valid = instance._init(*args, **kwargs)
        return instance if valid else None

    def _resolve_json_path(
        self,
        jsonfile: str | Path | dict[str, object],
    ) -> tuple[str, dict[str, object] | None]:
        """Resolve absolute JSON path and relative needle file name."""
        if _needles_dir is None:
            raise RuntimeError(ERR_UNINITIALIZED)

        dir_str = str(_needles_dir)
        if isinstance(jsonfile, dict):
            json_data = jsonfile
            candidate = json_data.get("file") or str(Path(dir_str) / f"{json_data.get('name')}.json")
            json_path = str(candidate)
        else:
            json_data = None
            json_path = str(jsonfile)

        if json_path.startswith(dir_str):
            self.file = json_path[len(dir_str) + 1 :]
        elif (Path(dir_str) / json_path).is_file():
            self.file = json_path
            json_path = str(Path(dir_str) / json_path)
        else:
            msg = f"Needle {json_path} is not under needle directory {dir_str}"
            raise RuntimeError(msg)

        return json_path, json_data

    def _read_json(  # ruff: ignore[no-self-use]
        self,
        json_path: str,
        json_data: dict[str, object] | None,
    ) -> dict[str, object] | None:
        """Read and decode the needle JSON file when no payload was passed."""
        if json_data is not None:
            return json_data or None
        try:
            loaded = json.loads(Path(json_path).read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as err:
            log.fctwarn(f"broken json {json_path}: {err}")
            return None
        return loaded if isinstance(loaded, dict) else None

    def _set_png(self, json_path: str, json_data: dict[str, object]) -> bool:
        """Set name and png path and verify that the reference image exists."""
        self.name = Path(json_path).stem
        png_name = json_data.get("png") or f"{self.name}.png"
        self.png = str(Path(json_path).parent / str(png_name))
        png_path = Path(self.png)
        if not png_path.is_file() or png_path.stat().st_size == 0:
            log.fctwarn(f"{self.png} is empty or not found")
            return False
        return True

    def _init(self, jsonfile: str | Path | dict[str, object]) -> bool:
        """Initialize needle fields and register tags, returning True on success."""
        json_path, payload = self._resolve_json_path(jsonfile)
        json_data = self._read_json(json_path, payload)
        if not json_data:
            return False

        self.tags = [str(tag) for tag in (json_data.get("tags") or [])]
        raw_props = json_data.get("properties") or []
        self.properties: list[object] = raw_props if isinstance(raw_props, list) else []

        raw_areas = json_data.get("area") or []
        areas = parse_areas(json_path, raw_areas if isinstance(raw_areas, list) else [])
        if areas is None:
            return False
        self.area = areas

        if not self._set_png(json_path, json_data):
            return False
        self.unregistered: str | None = None
        self.register()
        return True

    def register(self) -> None:
        """Register needle in global tags lookup."""
        register(self)

    def unregister(self, reason: str | None = None) -> None:
        """Unregister needle from global tags index."""
        unregister(self, reason)

    def has_tag(self, tag: str) -> bool:
        """Return True if needle contains specified tag."""
        return tag in self.tags

    def has_property(self, property_name: str) -> bool:
        """Return True if needle defines specified property."""
        return has_property(self, property_name)

    def get_property_value(self, property_name: str) -> object:
        """Return value of defined property, or extract workaround ticket identifier."""
        return property_value(self, property_name)

    def _load_image(self, image_path: str) -> dict[str, object] | None:
        """Load image file and blank exclude areas."""
        return load_image(image_path, self.area)

    def _load_image_with_caching(self) -> core.Image | None:
        """Retrieve image from global cache or decode and store it."""
        return image_with_cache(self)

    def get_image(self, area: dict[str, object] | None = None) -> core.Image | None:
        """Return image or cropped area rectangle."""
        return image_for(self, area)

    def to_json(self) -> dict[str, object]:
        """Serialize needle attributes to dict matching Perl TO_JSON."""
        return {
            "tags": self.tags,
            "properties": self.properties,
            "area": self.area,
            "file": self.file,
            "png": self.png,
            "unregistered": self.unregistered,
            "name": self.name,
        }

    @classmethod
    def from_serialized(cls, data: dict[str, object]) -> Needle:
        """Rebuild a needle from the backend's serialized match payload.

        The backend runs in another process, so its live needle cannot cross the
        JSON-RPC boundary. The match reply already carries the complete needle, so
        this snapshot is the authoritative Python object the Perl side proxies to.
        """
        instance = object.__new__(cls)
        instance.file = str(data.get("file") or "")
        instance.name = str(data.get("name") or Path(instance.file).stem)
        instance.tags = [str(tag) for tag in (data.get("tags") or [])]
        raw_props = data.get("properties") or []
        instance.properties = raw_props if isinstance(raw_props, list) else []
        raw_areas = data.get("area") or []
        instance.area = (
            [dict(area) for area in raw_areas if isinstance(area, dict)] if isinstance(raw_areas, list) else []
        )
        instance.png = str(data.get("png") or "")
        instance.unregistered = data.get("unregistered")  # type: ignore[assignment]
        return instance


def wrap_match(match: dict[str, object]) -> dict[str, object]:
    """Return a match reply with its serialized needle replaced by a snapshot."""
    needle_data = match.get("needle")
    if isinstance(needle_data, dict):
        return {**match, "needle": Needle.from_serialized(needle_data)}
    return match


def default_needles_dir() -> str:
    """Return default needles directory path based on PRODUCTDIR variable."""
    productdir = autoinst_vars.get_var("PRODUCTDIR")
    return f"{productdir}/needles"


def needles_dir() -> str | None:
    """Return active needles directory."""
    return _needles_dir


def set_needles_dir(directory: str | Path | None) -> None:
    """Set active needles directory."""
    global _needles_dir  # ruff: ignore[global-statement]
    _needles_dir = str(directory) if directory is not None else None


def _resolve_needles_dir(target_dir: object) -> str:
    """Resolve the needles directory, applying the CASEDIR fallback rules."""
    dir_str = str(target_dir)
    if Path(dir_str).is_dir():
        return dir_str
    if Path(dir_str).is_absolute():
        msg = f"Can't init needles from {dir_str}"
        raise RuntimeError(msg)
    casedir = autoinst_vars.get_var("CASEDIR")
    dir_str = str(Path(str(casedir or ""), dir_str))
    if not Path(dir_str).is_dir():
        msg = (
            f"Can't init needles from {target_dir}; If one doesn't specify NEEDLES_DIR, "
            f"the needles will be loaded from $PRODUCTDIR/needles firstly or {dir_str} "
            f"($CASEDIR + {target_dir}), check vars.json"
        )
        raise RuntimeError(msg)
    return dir_str


def _load_needle_dir() -> None:
    """Scan the active needles directory and register every needle."""
    for root, _dirs, files in os.walk(str(_needles_dir), followlinks=True):
        for name in files:
            if name.endswith(".json"):
                loaded = Needle(Path(root) / name)
                if loaded is not None:
                    needles[loaded.name] = loaded


def init(init_needles_dir: str | Path | None = None) -> str:
    """Scan and initialize all needles from target directory."""
    global _needles_dir  # ruff: ignore[global-statement]
    target_dir = init_needles_dir if init_needles_dir is not None else autoinst_vars.get_var("NEEDLES_DIR")
    if target_dir is None:
        target_dir = default_needles_dir()

    _needles_dir = _resolve_needles_dir(target_dir)
    url, git_hash = checkout_git_refspec(_needles_dir, "NEEDLES_GIT_REFSPEC")
    autoinst_vars.set_var("NEEDLES_GIT_URL", url)
    autoinst_vars.set_var("NEEDLES_GIT_HASH", git_hash)

    clear_registry()
    log.diag(f"init needles from {_needles_dir}")
    _load_needle_dir()
    log.diag(f"loaded {len(needles)} needles")
    if cleanuphandler:
        cleanuphandler()
    return _needles_dir
