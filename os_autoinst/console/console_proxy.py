# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Console proxy mirroring backend/console_proxy.pm."""

from __future__ import annotations

from typing import TYPE_CHECKING

from os_autoinst import log

if TYPE_CHECKING:
    from collections.abc import Callable

    QueryFunction = Callable[[str, dict[str, object]], dict[str, object]]
    ScreenshotFunction = Callable[[], None]


class ConsoleProxyError(RuntimeError):
    """Raised when a proxied console invocation reports an error or exception."""


class ConsoleProxy:
    """Proxy object forwarding console method calls from test API to the console in backend."""

    def __init__(
        self,
        console: str,
        query_fn: QueryFunction | None = None,
        screenshot_fn: ScreenshotFunction | None = None,
        *,
        backend: object = None,
    ) -> None:
        """Create a proxy for a named console with optional query/screenshot callbacks."""
        self.console = console
        self._query_fn = query_fn
        self._screenshot_fn = screenshot_fn
        self._backend = backend

    def __getitem__(self, key: str) -> object:
        """Allow dict-like access to proxy fields."""
        return getattr(self, key)

    def __getattr__(self, name: str) -> Callable[..., object]:
        """Dynamically forward undefined console method calls to the backend."""

        def _forward(*args: object, **kwargs: object) -> object:
            wantarray = kwargs.pop("wantarray", None)
            wrapped_call: dict[str, object] = {
                "cmd": "backend_proxy_console_call",
                "console": self.console,
                "function": name,
                "args": list(args),
                "wantarray": wantarray,
            }
            log.diag(f"console_proxy call: {wrapped_call}")

            wrapped_retval: dict[str, object] = {}
            if self._query_fn is not None:
                wrapped_retval = self._query_fn("backend_proxy_console_call", wrapped_call)
            elif self._backend is not None and hasattr(self._backend, "proxy_console_call"):
                wrapped_retval = self._backend.proxy_console_call(wrapped_call)
            else:
                msg = "No query function or backend available for console proxy"
                raise ConsoleProxyError(msg)

            if "exception" in wrapped_retval:
                msg = str(wrapped_retval["exception"])
                raise ConsoleProxyError(msg)

            if self._screenshot_fn is not None:
                self._screenshot_fn()
                self._screenshot_fn()

            result = wrapped_retval.get("result")
            if wantarray is True and not isinstance(result, list):
                return [result] if result is not None else []
            return result

        return _forward
