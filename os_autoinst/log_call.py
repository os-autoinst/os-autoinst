# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test API call logging with step markers and secret masking, matching bmwqemu."""

from __future__ import annotations

import inspect
from contextvars import ContextVar, Token

__all__ = ["log_call", "reset_step_frames", "set_step_frames", "update_line_number"]

_step_frames: ContextVar[list[str] | None] = ContextVar("step_frames", default=None)


def set_step_frames(frames: list[str] | None) -> Token[list[str] | None]:
    """Bind the caller chain the Perl host captured for the current RPC call."""
    return _step_frames.set(frames)


def reset_step_frames(token: Token[list[str] | None]) -> None:
    """Restore the caller chain that was bound before the current RPC call."""
    _step_frames.reset(token)


def _current_frames() -> list[str]:
    """Return caller locations, filtered to the case directory like Perl."""
    from os_autoinst import vars as autoinst_vars  # ruff: ignore[import-outside-top-level]

    casedir = str(autoinst_vars.get_var("CASEDIR") or "")
    frames = [f"{frame.filename}:{frame.lineno}" for frame in inspect.stack()[2:8]]
    if not casedir:
        return frames
    return [frame for frame in frames if casedir in frame]


def update_line_number() -> None:
    """Emit the [step:category,name,count] marker the openQA UI parses."""
    from os_autoinst import log  # ruff: ignore[import-outside-top-level]

    try:
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]
    except ImportError:
        return
    current_test = getattr(autotest, "current_test", None)
    if current_test is None or not getattr(current_test, "script", None):
        return
    frames = _step_frames.get()
    if frames is None:
        frames = _current_frames()
    if not frames:
        return
    category = getattr(current_test, "category", None) or "-"
    name = getattr(current_test, "name", None) or "-"
    count = (getattr(current_test, "test_count", 0) or 0) + 1
    step_info = f"[step:{category},{name},{count}]"
    log.logger.emit("debug", [f"{step_info} " + " -> ".join(frames)])


def _format_params(items: list[object]) -> str:
    """Format positional values or key/value pairs like bmwqemu::pp."""
    if len(items) == 1:
        return repr(items[0])
    parts: list[str] = []
    for index in range(0, len(items) - 1, 2):
        key = items[index]
        key_text = str(key) if isinstance(key, str) and key.isidentifier() else repr(key)
        parts.append(f"{key_text}={items[index + 1]!r}")
    return ", ".join(parts)


def log_call(*args: object, masked: list[object] | None = None, fname: str | None = None) -> None:
    """Log a test API call and mask values that must never reach the artifact."""
    from os_autoinst import log  # ruff: ignore[import-outside-top-level]

    update_line_number()
    caller = fname or log._caller_name()  # ruff: ignore[private-member-access]
    params = _format_params(list(args))
    for value in masked or []:
        for rendered in (repr(value), str(value)):
            params = params.replace(rendered, "[masked]")
    log.logger.emit("debug", [f"<<< {caller}({params})"])
