# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Needle tag registry and property lookups matching needle.pm."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from os_autoinst import log

if TYPE_CHECKING:
    from os_autoinst.needle import Needle

needles: dict[str, Needle] = {}
tags: dict[str, list[Needle]] = {}


def register(needle: Needle) -> None:
    """Register a needle in the global tags lookup."""
    seen: set[str] = set()
    for tag in needle.tags:
        if tag in seen:
            log.diag(f"{needle.name} contains {tag} twice")
            continue
        seen.add(tag)
        tags.setdefault(tag, []).append(needle)


def unregister(needle: Needle, reason: str | None = None) -> None:
    """Unregister a needle from the global tags index."""
    for tag in needle.tags:
        if tag in tags:
            tags[tag] = [other for other in tags[tag] if other is not needle]
            if not tags[tag]:
                del tags[tag]
    if needle.unregistered is None:
        needle.unregistered = reason or "unknown reason"


def has_property(needle: Needle, property_name: str) -> bool:
    """Return True if the needle defines the specified property."""
    for prop in needle.properties:
        if isinstance(prop, dict) and prop.get("name") == property_name:
            return True
        if prop == property_name:
            return True
    return False


def property_value(needle: Needle, property_name: str) -> object:
    """Return a property value or the workaround ticket identifier from the name."""
    for prop in needle.properties:
        if isinstance(prop, dict) and prop.get("name") == property_name:
            return prop.get("value")
    if property_name == "workaround":
        match = re.search(r"\S+-(bsc|poo|bnc|boo)(\d+)-\S+", needle.name)
        if match:
            return f"{match.group(1)}#{match.group(2)}"
    return None


def clear() -> None:
    """Forget every registered needle and tag."""
    needles.clear()
    tags.clear()


def tags_search(wanted: str) -> list[Needle]:
    """Return needles matching the space separated tags."""
    wanted_tags = wanted.split()
    if not wanted_tags:
        return []
    first_tag = wanted_tags[0]
    candidates = tags.get(first_tag, [])
    if not candidates or len(wanted_tags) == 1:
        return list(candidates)

    results: list[Needle] = []
    for needle in candidates:
        if all(needle.has_tag(tag) for tag in wanted_tags[1:]):
            log.diag(f"adding {needle.name}")
            results.append(needle)
    return results


def needle_tags(wanted: str) -> list[Needle]:
    """Alias of tags_search matching the Perl name."""
    return tags_search(wanted)


def all_needles() -> list[Needle]:
    """Return all loaded needles."""
    return list(needles.values())
