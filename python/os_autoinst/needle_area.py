# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Needle area parsing and click point validation matching needle.pm."""

from __future__ import annotations

import re

from os_autoinst import log

DEFAULT_MARGIN = 50


def is_click_point_valid(click_point: object) -> bool:
    """Validate whether click_point format is accepted."""
    if click_point == "center":
        return True
    return bool(isinstance(click_point, dict) and click_point.get("xpos") and click_point.get("ypos"))


def _validate_click_point(
    click_point: object,
    json_path: str,
    click_state: list[bool],
) -> bool:
    """Validate click point and update click state flags [got_cp, got_cp_id]."""
    if click_state[0]:
        log.fctwarn(f"{json_path} has more than one area with a click point without assigning IDs to each")
        return False
    if not is_click_point_valid(click_point):
        log.fctwarn(f"{json_path} has an area with invalid click point")
        return False
    if not isinstance(click_point, dict) or "id" not in click_point:
        click_state[0] = True
    else:
        click_state[1] = True
    if click_state[0] and click_state[1]:
        log.fctwarn(f"{json_path} has more than one area with a click point without assigning IDs to each")
        return False
    return True


def parse_single_area(
    area_dict: dict[str, object],
    json_path: str,
    click_state: list[bool],
) -> dict[str, object] | None:
    """Parse and validate one area dictionary."""
    area: dict[str, object] = {tag: area_dict.get(tag) or 0 for tag in ("xpos", "ypos", "width", "height")}
    for tag in ("processing_flags", "max_offset"):
        if area_dict.get(tag):
            area[tag] = area_dict[tag]
    if area_dict.get("match"):
        area["match"] = area_dict["match"]
    area["type"] = area_dict.get("type") or "match"
    area["margin"] = area_dict.get("margin") or DEFAULT_MARGIN

    click_point = area_dict.get("click_point")
    if click_point:
        if not _validate_click_point(click_point, json_path, click_state):
            return None
        area["click_point"] = click_point
    return area


def parse_areas(json_path: str, raw_areas: list[object]) -> list[dict[str, object]] | None:
    """Parse area list and validate click points and match criteria."""
    gotmatch = False
    click_state = [False, False]
    parsed_areas: list[dict[str, object]] = []

    for raw in raw_areas:
        if not isinstance(raw, dict):
            continue
        parsed = parse_single_area(raw, json_path, click_state)
        if parsed is None:
            return None
        if re.search(r"match|ocr", str(parsed["type"])):
            gotmatch = True
        parsed_areas.append(parsed)

    if not gotmatch:
        log.fctwarn(f"{json_path} missing match area")
        return None
    return parsed_areas
