# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Console registry fed by a distribution's console configuration."""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING

from os_autoinst import impl_switch
from os_autoinst.backend.errors import ERR_NO_CONSOLE, BackendError, LegacyConsoleError
from os_autoinst.console.ipmi_sol import IpmiSol
from os_autoinst.console.local_xvnc import LocalXvnc
from os_autoinst.console.network_console import NetworkConsole
from os_autoinst.console.s3270 import S3270
from os_autoinst.console.serial_screen import SerialScreen
from os_autoinst.console.ssh_iucvconn import SshIucvconn
from os_autoinst.console.ssh_serial import SSHSerial
from os_autoinst.console.ssh_virtsh import SshVirtsh, SshVirtshSUT
from os_autoinst.console.ssh_x3270 import SshX3270
from os_autoinst.console.ssh_xterm_ipmi import SshXtermIPMI
from os_autoinst.console.ssh_xterm_vt import SshXtermVt
from os_autoinst.console.tty_console import TtyConsole
from os_autoinst.console.virtio_terminal import VirtioTerminal
from os_autoinst.console.vnc import VNC
from os_autoinst.console.vnc_base import VncBase

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend
    from os_autoinst.console.base import Console

ERR_UNKNOWN_CLASS = "console class '{class_name}' for console '{name}' is not registered"
ERR_LEGACY = "console '{name}' is still served by the legacy implementation"
CONSOLE_IMPL_PREFIX = "OS_AUTOINST_IMPL_CONSOLE_"
_SVIRT_CONSOLE_CLASSES = {
    "consoles::sshVirtsh",
    "consoles::sshVirtshSUT",
    "ssh-virtsh",
    "ssh-virtsh-serial",
}
_IPMI_CONSOLE_CLASSES = {
    "consoles::ipmiSol",
    "ipmi-sol",
}
_IPMI_XTERM_CONSOLE_CLASSES = {
    "consoles::sshXtermIPMI",
    "ipmi-xterm",
}
_SSH_SERIAL_CONSOLE_CLASSES = {
    "consoles::sshSerial",
    "ssh-serial",
}
_SSH_XTERM_CONSOLE_CLASSES = {
    "consoles::sshXtermVt",
    "ssh-xterm",
}
_SSH_IUCVCONN_CONSOLE_CLASSES = {
    "consoles::sshIucvconn",
    "ssh-iucvconn",
}
_SSH_X3270_CONSOLE_CLASSES = {
    "consoles::sshX3270",
    "ssh-x3270",
}
_TTY_CONSOLE_CLASSES = {
    "consoles::ttyConsole",
    "tty-console",
}
_NETWORK_CONSOLE_CLASSES = {
    "consoles::network_console",
    "network_console",
}
_VNC_CONSOLE_CLASSES = {
    "consoles::vnc_base",
    "vnc-base",
    "consoles::VNC",
    "VNC",
    "consoles::localXvnc",
    "localXvnc",
    "local-Xvnc",
}
_UNIVERSAL_CONSOLE_CLASSES = _TTY_CONSOLE_CLASSES | _NETWORK_CONSOLE_CLASSES
_PYTHON_CONSOLE_CLASSES = {
    "qemu": _VNC_CONSOLE_CLASSES | _SSH_IUCVCONN_CONSOLE_CLASSES,
    "svirt": _SVIRT_CONSOLE_CLASSES,
    "ipmi": _IPMI_CONSOLE_CLASSES | _IPMI_XTERM_CONSOLE_CLASSES,
    "vagrant": _SSH_SERIAL_CONSOLE_CLASSES,
    "spvm": _SSH_XTERM_CONSOLE_CLASSES,
    "pvm_hmc": _SSH_XTERM_CONSOLE_CLASSES,
    "s390x": _SSH_IUCVCONN_CONSOLE_CLASSES | _SSH_X3270_CONSOLE_CLASSES,
}

_CLASSES: dict[str, type[Console]] = {
    "consoles::serial_screen": SerialScreen,
    "serial_screen": SerialScreen,
    "consoles::sshVirtsh": SshVirtsh,
    "consoles::sshVirtshSUT": SshVirtshSUT,
    "ssh-virtsh": SshVirtsh,
    "ssh-virtsh-serial": SshVirtshSUT,
    "consoles::vnc_base": VncBase,
    "vnc_base": VncBase,
    "vnc-base": VncBase,
    "consoles::localXvnc": LocalXvnc,
    "localXvnc": LocalXvnc,
    "local-Xvnc": LocalXvnc,
    "consoles::VNC": VNC,
    "VNC": VNC,
    "consoles::ipmiSol": IpmiSol,
    "ipmi-sol": IpmiSol,
    "consoles::sshSerial": SSHSerial,
    "ssh-serial": SSHSerial,
    "consoles::sshXtermVt": SshXtermVt,
    "ssh-xterm": SshXtermVt,
    "consoles::sshXtermIPMI": SshXtermIPMI,
    "ipmi-xterm": SshXtermIPMI,
    "consoles::sshIucvconn": SshIucvconn,
    "ssh-iucvconn": SshIucvconn,
    "consoles::sshX3270": SshX3270,
    "ssh-x3270": SshX3270,
    "consoles::ttyConsole": TtyConsole,
    "tty-console": TtyConsole,
    "consoles::network_console": NetworkConsole,
    "network_console": NetworkConsole,
    "consoles::virtio_terminal": VirtioTerminal,
    "virtio_terminal": VirtioTerminal,
    "consoles::s3270": S3270,
    "s3270": S3270,
}


def register_console(class_name: str, console_class: type[Console]) -> None:
    """Register a Python console class under its Perl-style class name."""
    _CLASSES[class_name] = console_class


def console_class(name: str) -> type[Console] | None:
    """Return the registered Python console class for a Perl-style class name."""
    return _CLASSES.get(name)


def _env_suffix(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "_", name.upper())


class ConsoleRegistry:
    """Instantiate and track consoles lazily from a distribution configuration."""

    def __init__(
        self,
        consoles: dict[str, dict[str, object]],
        *,
        classes: dict[str, type[Console]] | None = None,
        env: dict[str, str] | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create a registry for the given console configuration."""
        self._config = consoles
        self._classes = dict(_CLASSES)
        self._classes.update(classes or {})
        self._env = os.environ if env is None else env
        self._variables = variables or {}
        self._instances: dict[str, Console] = {}
        self._backend: Backend | None = None

    def names(self) -> list[str]:
        """Return configured console names."""
        return list(self._config)

    def implementation(self, name: str) -> str:
        """Return the selected implementation for one console, defaulting to python."""
        override = self._env.get(f"{CONSOLE_IMPL_PREFIX}{_env_suffix(name)}")
        if override:
            return impl_switch.current(f"{CONSOLE_IMPL_PREFIX}{_env_suffix(name)}", override, "python")
        backend_impl = (
            self._env.get("OS_AUTOINST_IMPL_BACKEND") or self._variables.get("OS_AUTOINST_IMPL_BACKEND") or "python"
        )
        backend = str(self._variables.get("BACKEND", "")).lower()
        if backend_impl == "python":
            class_name = self._config.get(name, {}).get("class", "")
            if class_name in _PYTHON_CONSOLE_CLASSES.get(backend, set()) or class_name in _UNIVERSAL_CONSOLE_CLASSES:
                return "python"
        return "legacy"

    def attach(self, backend: Backend) -> None:
        """Bind the registry and every existing console to a backend."""
        self._backend = backend
        for console in self._instances.values():
            console.backend = backend

    def add_console(
        self,
        name: str,
        args: dict[str, object],
        class_name: str = "consoles::console",
        *,
        persistent: bool = False,
    ) -> None:
        """Add or replace a console configuration entry."""
        self._instances.pop(name, None)
        self._config[name] = {"class": class_name, "args": args, "persistent": persistent}

    def persistent(self, name: str) -> bool:
        """Return whether a console survives reset."""
        return bool(self._config[name].get("persistent"))

    def console(self, name: str) -> Console:
        """Return the lazily instantiated console for a name."""
        existing = self._instances.get(name)
        if existing is not None:
            return existing
        if name not in self._config:
            raise BackendError(ERR_NO_CONSOLE.format(name=name))
        if self.implementation(name) != "python":
            raise LegacyConsoleError(ERR_LEGACY.format(name=name))
        class_name = self._config[name].get("class", "")
        console_class = self._classes.get(class_name)
        if console_class is None:
            raise BackendError(ERR_UNKNOWN_CLASS.format(class_name=class_name, name=name))
        console = console_class(
            name,
            dict(self._config[name].get("args", {})),
            backend=self._backend,
            variables=self._variables,
        )
        self._instances[name] = console
        return console

    def select(self, name: str) -> object:
        """Select a console, returning its activation result or an error mapping."""
        console = self.console(name)
        try:
            return {"activated": console.select()}
        except Exception as err:  # ruff: ignore[blind-except]
            return {"error": str(err)}

    def reset(self, name: str) -> None:
        """Reset one console."""
        self.console(name).reset()

    def reset_all(self) -> None:
        """Reset every console except persistent ones."""
        for name in list(self._config):
            if not self.persistent(name):
                self.reset(name)

    def disable(self) -> None:
        """Disable every console that supports disabling."""
        for name in list(self._config):
            if self.implementation(name) != "python":
                continue
            console = self.console(name)
            disable = getattr(console, "disable", None)
            if callable(disable):
                disable()

    def reenable(self) -> None:
        """Reactivate consoles that were active and support disabling."""
        for name in list(self._config):
            if self.implementation(name) != "python":
                continue
            console = self.console(name)
            if console.activated and callable(getattr(console, "disable", None)):
                console.activate()

    def save_snapshots(self, name: str) -> None:
        """Ask consoles with state to save their snapshot."""
        for console_name in list(self._config):
            if self.implementation(console_name) != "python":
                continue
            console = self.console(console_name)
            save = getattr(console, "save_snapshot", None)
            if callable(save):
                save(name)

    def load_snapshots(self, name: str) -> None:
        """Ask consoles with state to load their snapshot."""
        for console_name in list(self._config):
            if self.implementation(console_name) != "python":
                continue
            console = self.console(console_name)
            load = getattr(console, "load_snapshot", None)
            if callable(load):
                load(name)
