# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bridge the generated Perl backend forwarders to the live Python backend."""

from __future__ import annotations

from typing import TYPE_CHECKING

from os_autoinst import autotest
from os_autoinst.isotovideo import command_handler

if TYPE_CHECKING:
    from collections.abc import Callable

_ALIAS_PREFIXES = ("svirt_", "qemu_")


def svirt_new(*_args: object) -> dict[str, object]:
    """Acknowledge the Perl constructor; the Python backend already exists."""
    return {}


def qemu_new(*_args: object) -> dict[str, object]:
    """Acknowledge the Perl constructor; the Python backend already exists."""
    return {}


def _backend_call(method: str, *args: object) -> object:
    """Invoke one method on the backend registered with the command handler."""
    backend = command_handler.get_backend()
    target = getattr(backend, method, None)
    if target is None:
        message = f"backend does not implement {method}"
        raise AttributeError(message)
    return target(*args)


def _unwrap_console_result(result: object, *, wantarray: bool) -> object:
    """Return a console result as the list or scalar shape the Perl caller asked for."""
    if isinstance(result, (list, tuple)):
        values = list(result)
        return values if wantarray or len(values) != 1 else values[0]
    return [result] if wantarray else result


def _console_reply(wrapped_call: dict[str, object]) -> dict[str, object]:
    """Ask the local backend, or the backend behind isotovideo when running in a test host."""
    backend = command_handler.registered_backend()
    if backend is not None:
        return backend.proxy_console_call(wrapped_call)
    reply = autotest.query_isotovideo("backend_proxy_console_call", wrapped_call)
    if not isinstance(reply, dict):
        message = f"backend returned no console reply: {reply!r}"
        raise TypeError(message)
    return reply


def console_call(console: str, function: str, args: list[object], wantarray: int) -> object:
    """Forward one console method call to the backend and unwrap its reply."""
    reply = _console_reply({
        "console": console,
        "function": function,
        "args": args,
        "wantarray": bool(wantarray),
    })
    if "exception" in reply:
        message = str(reply["exception"])
        raise RuntimeError(message)
    return _unwrap_console_result(reply.get("result"), wantarray=bool(wantarray))


def __getattr__(name: str) -> Callable[..., object]:
    """Resolve the per-backend generated method aliases to one live backend call."""
    for prefix in _ALIAS_PREFIXES:
        if name.startswith(prefix):
            method = name.removeprefix(prefix)

            def call(*args: object, _method: str = method) -> object:
                return _backend_call(_method, *args)

            return call
    message = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(message)
