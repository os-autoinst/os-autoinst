# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Predefined QEMU hardware profiles ported from OpenQA::Qemu::HWProfiles."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import yaml

SERIAL_ARGS = [
    ["chardev", "ringbuf,id=serial0,logfile=serial0,logappend=on"],
    ["serial", "chardev:serial0"],
]
BUILTIN_PROFILES: dict[str, dict[str, Any]] = {
    "default": {"default": SERIAL_ARGS, "provides": ["serial"]},
}
PROFILE_FILE = Path(__file__).resolve().parents[2] / "OpenQA" / "Qemu" / "hw_profiles.yaml"
_EXTERNAL_PROFILES: dict[str, Any] | None = None


def _external_profiles() -> dict[str, Any]:
    """Load and cache the predefined profiles shipped with the package."""
    global _EXTERNAL_PROFILES  # ruff: ignore[global-statement]
    if _EXTERNAL_PROFILES is None:
        _EXTERNAL_PROFILES = cast("dict[str, Any]", yaml.safe_load(PROFILE_FILE.read_text(encoding="utf-8")))
    return _EXTERNAL_PROFILES


def get_profile(name: str, arch: str) -> dict[str, Any] | None:
    """Return the arguments and capabilities of a hardware profile."""
    profile = BUILTIN_PROFILES.get(name)
    if profile is None:
        profile = _external_profiles().get(name)
    if profile is None:
        return None
    args = profile.get(arch, profile.get("default"))
    if args is None:
        return None
    return {"args": args, "provides": profile.get("provides", [])}
