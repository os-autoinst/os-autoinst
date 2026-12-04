# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Console selection helpers matching testapi.pm."""

from __future__ import annotations

from os_autoinst import autotest

_current_console: str | None = None


def select_console(
    console_name: str,
    *_args: object,
    **_kwargs: object,
) -> dict[str, object]:
    """Select active console."""
    global _current_console  # ruff: ignore[global-statement]

    _current_console = console_name
    autotest.selected_console = console_name
    payload: dict[str, object] = {"testapi_console": console_name}
    configs = getattr(autotest.get_distri(), "console_configs", {})
    payload.update(configs.get(console_name, {}))
    response = autotest.query_isotovideo("backend_select_console", payload)
    if isinstance(response, dict) and response.get("error"):
        raise RuntimeError(str(response["error"]))
    return response if isinstance(response, dict) else {}


def console(name: str | None = None) -> object:
    """Return console object from distribution."""
    target = name or _current_console or "sut"
    return autotest.get_distri().get_console(target)


def reset_consoles() -> None:
    """Reset all registered consoles."""
    autotest.query_isotovideo("backend_reset_consoles")


def current_console() -> str | None:
    """Return active console name."""
    return _current_console
