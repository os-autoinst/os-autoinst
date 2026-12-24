# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Console selection and forwarding for the backend process."""

import inspect
from collections.abc import Callable

from os_autoinst.backend.errors import LegacyConsoleError


def _keyword_parameters(func: Callable[..., object]) -> tuple[frozenset[str], bool]:
    """Return the parameter names and whether *func* accepts arbitrary named arguments."""
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return frozenset(), False
    names = frozenset(
        name
        for name, parameter in signature.parameters.items()
        if parameter.kind in {inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY}
    )
    accepts_kwargs = any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in signature.parameters.values())
    return names, accepts_kwargs


def _split_perl_arguments(
    args: list[object], names: frozenset[str], *, accepts_kwargs: bool = False
) -> tuple[list[object], dict[str, object]]:
    """Split trailing Perl key/value pairs that name method parameters."""
    count = len(args)
    for offset in range(count + 1):
        if (count - offset) % 2:
            continue
        keys = range(offset, count, 2)
        if all(isinstance(args[index], str) and (accepts_kwargs or args[index] in names) for index in keys):
            return args[:offset], {str(args[index]): args[index + 1] for index in keys}
    return args, {}


class ConsoleBackend:
    """Select consoles and forward input to the current screen."""

    def select_console(self, args: dict[str, object]) -> dict[str, object]:
        """Select a console and make it the current screen."""
        name = args["testapi_console"]
        console_class = args.get("console_class")
        if console_class and name not in self.console_registry.names():
            console_args = args.get("console_args")
            self.console_registry.add_console(
                str(name),
                dict(console_args) if isinstance(console_args, dict) else {},
                str(console_class),
            )
        try:
            return self._activate_console(name)
        except LegacyConsoleError:
            raise
        except Exception as err:  # ruff: ignore[blind-except]
            return {"error": str(err)}

    def _activate_console(self, name: str) -> dict[str, object]:
        selected = self.console(name)
        result = self.console_registry.select(name)
        if "error" in result:
            return result
        self.current_console = selected
        self.current_screen = selected.screen()
        self.capture_screenshot()
        return result

    def reset_consoles(self, _args: dict[str, object] | None = None) -> None:
        """Reset every non-persistent console."""
        for name in self.console_registry.names():
            if self.console_registry.persistent(name):
                continue
            self.reset_console({"testapi_console": name})

    def reset_console(self, args: dict[str, object]) -> None:
        """Reset one console."""
        self.console(args["testapi_console"]).reset()

    def deactivate_console(self, args: dict[str, object]) -> None:
        """Deactivate one console and clear it as the current console."""
        name = args["testapi_console"]
        console = self.console(name)
        if self.current_console is console:
            self.current_console = None
        console.disable()

    def disable_consoles(self, _args: dict[str, object] | None = None) -> None:
        """Disable every console."""
        self.console_registry.disable()

    def reenable_consoles(self, _args: dict[str, object] | None = None) -> None:
        """Re-enable every console that was active."""
        self.console_registry.reenable()

    def save_console_snapshots(self, name: str) -> None:
        """Ask every console with state to save its snapshot."""
        self.console_registry.save_snapshots(name)

    def load_console_snapshots(self, name: str) -> None:
        """Ask every console with state to load its snapshot."""
        self.console_registry.load_snapshots(name)

    def request_screen_update(self, args: dict[str, object] | None = None) -> object:
        """Request a screen update through the current console."""
        return self.bouncer("request_screen_update", args)

    def console(self, name: str) -> object:
        """Return a console from the registry."""
        return self.console_registry.console(name)

    def bouncer(self, call: str, args: object) -> object:
        """Forward a call to the current screen."""
        if self.current_screen is None:
            return None
        return getattr(self.current_screen, call)(args)

    def send_key(self, args: dict[str, object]) -> object:
        """Send a key, holding it for the requested duration if given."""
        hold_duration = args.get("hold_duration") if isinstance(args, dict) else None
        if hold_duration:
            if self.current_screen is None:
                return None
            self.hold_key(args)
            try:
                self.run_capture_loop(hold_duration)
            finally:
                self.release_key(args)
            return {}
        return self.bouncer("send_key", args)

    def hold_key(self, args: dict[str, object]) -> object:
        """Hold a key down."""
        return self.bouncer("hold_key", args)

    def release_key(self, args: dict[str, object]) -> object:
        """Release a held key."""
        return self.bouncer("release_key", args)

    def type_string(self, args: dict[str, object]) -> object:
        """Type a string."""
        return self.bouncer("type_string", args)

    def mouse_set(self, args: dict[str, object]) -> object:
        """Move the mouse."""
        return self.bouncer("mouse_set", args)

    def mouse_hide(self, args: dict[str, object]) -> object:
        """Hide the mouse cursor."""
        return self.bouncer("mouse_hide", args)

    def mouse_button(self, args: dict[str, object]) -> object:
        """Press a mouse button."""
        return self.bouncer("mouse_button", args)

    def get_last_mouse_set(self, args: dict[str, object]) -> object:
        """Return the last mouse position."""
        return self.bouncer("get_last_mouse_set", args)

    def is_serial_terminal(self, _args: dict[str, object] | None = None) -> dict[str, bool]:
        """Return whether the current console is a serial terminal."""
        return {"yesorno": bool(self.current_console.is_serial_terminal())}

    def get_wait_still_screen_on_here_doc_input(self, _args: dict[str, object] | None = None) -> int:  # ruff: ignore[no-self-use]
        """Return the here-document wait policy."""
        return 0

    def proxy_console_call(self, wrapped_call: dict[str, object]) -> dict[str, object]:
        """Invoke a method on a named console and return the wrapped result."""
        console_name = str(wrapped_call.get("console", ""))
        function_name = str(wrapped_call.get("function", ""))
        raw_args = wrapped_call.get("args")
        args = list(raw_args) if isinstance(raw_args, (list, tuple)) else []
        try:
            target = self.console(console_name)
            attribute = getattr(target, function_name)
        except Exception as exc:  # ruff: ignore[blind-except]
            return {"exception": f"{wrapped_call}\n{exc}"}
        if not callable(attribute):
            if args:
                return {"exception": f"{wrapped_call}\nconsole attribute {function_name!r} is not callable"}
            return {"result": attribute}
        try:
            names, accepts_kwargs = _keyword_parameters(attribute)
            positional, named = _split_perl_arguments(args, names, accepts_kwargs=accepts_kwargs)
            res = attribute(*positional, **named)
        except Exception as exc:  # ruff: ignore[blind-except]
            return {"exception": f"{wrapped_call}\n{exc}"}
        if isinstance(res, tuple):
            res = list(res) if wrapped_call.get("wantarray") else (res[-1] if res else None)
        return {"result": res}

    def backend_proxy_console_call(self, wrapped_call: dict[str, object]) -> dict[str, object]:
        """Alias for proxy_console_call matching the isotovideo command name."""
        return self.proxy_console_call(wrapped_call)
