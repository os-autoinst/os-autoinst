# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Virtio console mirroring consoles/virtio_terminal.pm.

The console talks to two FIFOs that qemu exposes for a virtio console device:
a write pipe (input to the guest) and a read pipe (output from the guest). The
screen is a serial screen reading and writing those pipes.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
from pathlib import Path
from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst.console.base import Console
from os_autoinst.console.serial_terminal import SerialScreen

if TYPE_CHECKING:
    from os_autoinst.backend.base import Backend

ERR_VIRTIO_CONSOLE_DISABLED = (
    "VIRTIO_CONSOLE is set 0, so no virtio-serial and virtconsole devices will be available to use with this console"
)
ERR_READ_PIPE_SZ = "Unable to read PIPE_SZ"
PIPE_MAX_SIZE_PATH = Path("/proc/sys/fs/pipe-max-size")
# Fallbacks for systems whose Fcntl bindings lack the pipe size commands.
F_GETPIPE_SZ = getattr(fcntl, "F_GETPIPE_SZ", 1032)
F_SETPIPE_SZ = getattr(fcntl, "F_SETPIPE_SZ", 1031)


class _Pipe:
    """Text stream around one virtio console pipe descriptor."""

    def __init__(self, fd: int) -> None:
        """Wrap an open file descriptor."""
        self.fd = fd

    def read(self, size: int) -> str | None:
        """Read up to size bytes, returning None while the non-blocking pipe is empty."""
        try:
            data = os.read(self.fd, size)
        except BlockingIOError:
            return None
        return data.decode("utf-8", errors="replace")

    def write(self, text: str) -> int:
        """Write text to the pipe and return the number of bytes written."""
        return os.write(self.fd, text.encode("utf-8"))

    def close(self) -> None:
        """Close the underlying descriptor."""
        os.close(self.fd)


def _read_pipe_max_size() -> int:
    """Return the kernel's maximum pipe size."""
    return int(PIPE_MAX_SIZE_PATH.read_text(encoding="utf-8"))


class VirtioTerminal(Console):
    """Text console for a guest's virtio console device."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create a virtio terminal with its pipe prefix and snapshot state."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self.variables = dict(variables or {})
        self.fd_read: _Pipe | None = None
        self.fd_write: _Pipe | None = None
        self.pipe_prefix = str(self.args.get("socked_path") or Path.cwd() / "virtio_console")
        self.snapshots: dict[str, dict[str, object]] = {}
        self.preload_buffer = ""
        self._screen: SerialScreen | None = None

    def screen(self) -> SerialScreen | None:
        """Return the serial screen, or None before activation."""
        return self._screen

    def disable(self) -> None:
        """Close both pipes and drop the screen."""
        if self.fd_read is None:
            return
        self.fd_read.close()
        if self.fd_write is not None:
            self.fd_write.close()
        self.fd_read = None
        self.fd_write = None
        self._screen = None

    def save_snapshot(self, name: str) -> None:
        """Store the activation flag and the currently visible buffer."""
        self.set_snapshot(name, "activated", self.activated)
        buffer = self._screen.peak() if self._screen is not None else self.preload_buffer
        self.set_snapshot(name, "buffer", buffer)

    def load_snapshot(self, name: str) -> None:
        """Restore the activation flag and buffer of a snapshot."""
        self.activated = bool(self.get_snapshot(name, "activated") or 0)
        buffer = self.get_snapshot(name, "buffer") or ""
        if self._screen is not None:
            self._screen.carry_buffer = str(buffer)
        else:
            self.preload_buffer = str(buffer)

    def get_snapshot(self, name: str, key: str | None = None) -> object:
        """Return a whole snapshot or one of its keys."""
        snapshot = self.snapshots.get(name)
        if key is not None and snapshot:
            return snapshot.get(key)
        return snapshot

    def set_snapshot(self, name: str, key: str, value: object = None) -> None:
        """Store one value in a snapshot."""
        self.snapshots.setdefault(name, {})[key] = value

    def set_pipe_sz(self, fd: int, newsize: int) -> int | None:  # ruff: ignore[no-self-use]
        """Set the pipe size of fd, returning None when the kernel refuses."""
        try:
            return fcntl.fcntl(fd, F_SETPIPE_SZ, int(newsize))
        except OSError:
            return None

    def get_pipe_sz(self, fd: int) -> int | None:  # ruff: ignore[no-self-use]
        """Return the pipe size of fd, or None when it is not a pipe."""
        try:
            return fcntl.fcntl(fd, F_GETPIPE_SZ, 0)
        except OSError:
            return None

    def _enabled(self) -> bool:
        """Return whether VIRTIO_CONSOLE leaves the virtio console devices available."""
        value = self.variables.get("VIRTIO_CONSOLE")
        if value is None:
            return True
        return value not in {"", "0", 0}

    def _requested_pipe_size(self) -> int:
        """Return the configured pipe size, falling back to the kernel maximum."""
        value = self.variables.get("VIRTIO_CONSOLE_PIPE_SZ")
        if value is None:
            return _read_pipe_max_size()
        return int(str(value))

    def _grow_pipe(self, fd: int, old: int, newsize: int) -> int:
        """Grow fd's pipe towards newsize, halving on refusal, and log the result."""
        new = None
        while newsize > old:
            new = self.set_pipe_sz(fd, newsize)
            if new:
                break
            newsize //= 2
        if new is None:
            new = old
        log.fctinfo(f"Set PIPE_SZ from {old} to {new}")
        return newsize

    def _resize_pipes(self, fds: tuple[int, int], newsize: int) -> None:
        """Apply the requested pipe size to both descriptors in order."""
        for fd in fds:
            old = self.get_pipe_sz(fd)
            if not old:
                raise RuntimeError(ERR_READ_PIPE_SZ)
            newsize = self._grow_pipe(fd, old, newsize)

    def open_pipe(self) -> tuple[_Pipe, _Pipe]:
        """Open the read and write pipes named by the pipe prefix."""
        log.log_call("pipe_prefix", self.pipe_prefix)
        with contextlib.ExitStack() as stack:
            fd_w = os.open(f"{self.pipe_prefix}.in", os.O_WRONLY)
            stack.callback(os.close, fd_w)
            fd_r = os.open(f"{self.pipe_prefix}.out", os.O_NONBLOCK | os.O_RDONLY)
            stack.callback(os.close, fd_r)
            self._resize_pipes((fd_w, fd_r), self._requested_pipe_size())
            stack.pop_all()
            return _Pipe(fd_r), _Pipe(fd_w)

    def activate(self) -> None:
        """Open the pipes if needed and hand them to a fresh serial screen."""
        if not self._enabled():
            raise RuntimeError(ERR_VIRTIO_CONSOLE_DISABLED)
        if self.fd_read is None:
            self.fd_read, self.fd_write = self.open_pipe()
        self._screen = SerialScreen(self.fd_read, self.fd_write)
        self._screen.carry_buffer = self.preload_buffer
        self.preload_buffer = ""

    def is_serial_terminal(self) -> bool:  # ruff: ignore[no-self-use]
        """Return True because the guest terminal is a text serial terminal."""
        return True
