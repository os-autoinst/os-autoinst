# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Minimal QMP client mirroring the QMP handling in backend/qemu.pm."""

from __future__ import annotations

import json
import os
import socket
import struct
import time
from collections import deque

from os_autoinst import log

ERR_NO_SOCKET = "Can't open QMP socket"
ERR_QEMU_GONE = "QEMU terminated before QMP connection could be established. Check for errors below"
ERR_EOF = "QMP connection closed unexpectedly"
ERR_COMMAND = "QMP command {command} failed: {error}"


class QmpError(RuntimeError):
    """Raised for protocol or command failures."""


class QmpClient:
    """Speak the QEMU Machine Protocol over a UNIX socket."""

    def __init__(
        self,
        socket_path: str = "qmp_socket",
        *,
        attempts: int = 20,
        interval: float | None = None,
    ) -> None:
        """Configure a client for a QMP socket path."""
        self.socket_path = socket_path
        self.attempts = attempts
        self.interval = interval
        self.socket: socket.socket | None = None
        self.stream: object = None
        self.greeting: dict[str, object] | None = None
        self.events: deque[dict[str, object]] = deque()

    def connect(self, process_running: object = None) -> QmpClient:
        """Connect to the socket, retrying while QEMU starts."""
        for _ in range(self.attempts):
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                connection.connect(self.socket_path)
            except (FileNotFoundError, ConnectionRefusedError):
                connection.close()
                if process_running is not None and not process_running():
                    raise ConnectionError(ERR_QEMU_GONE) from None
                time.sleep(
                    self.interval
                    if self.interval is not None
                    else float(os.environ.get("OSUTILS_WAIT_ATTEMPT_INTERVAL", "1"))
                )
                continue
            self.socket = connection
            self.stream = connection.makefile("rwb", buffering=0)
            self.greeting = self._read_message()
            return self
        raise ConnectionError(ERR_NO_SOCKET)

    def _read_message(self) -> dict[str, object]:
        if self.stream is None:
            raise QmpError(ERR_EOF)
        line = self.stream.readline()
        if not line:
            raise QmpError(ERR_EOF)
        return dict(json.loads(line))

    def qmp_cmd(
        self,
        command: str,
        arguments: dict[str, object] | None = None,
        *,
        fatal: bool = False,
        send_fd: int | None = None,
    ) -> dict[str, object]:
        """Send one QMP command and return its reply, queueing intermediate events."""
        if self.stream is None:
            raise QmpError(ERR_EOF)
        message: dict[str, object] = {"execute": command}
        if arguments is not None:
            message["arguments"] = arguments
        payload = (json.dumps(message) + "\n").encode()
        if send_fd is not None and self.socket is not None:
            ancdata = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("i", send_fd))]
            self.socket.sendmsg([payload], ancdata)
        else:
            self.stream.write(payload)
        while True:
            reply = self._read_message()
            if "event" in reply:
                log.diag(f"EVENT {json.dumps(reply)}")
                self.events.append(reply)
                continue
            if fatal and "error" in reply:
                raise QmpError(ERR_COMMAND.format(command=command, error=reply["error"]))
            return reply

    def negotiate_capabilities(self, capabilities: list[str] | None = None) -> dict[str, object]:
        """Run the qmp_capabilities handshake, enabling optional capabilities."""
        arguments = {"enable": capabilities} if capabilities is not None else None
        return self.qmp_cmd("qmp_capabilities", arguments)

    def close(self) -> None:
        """Close the QMP connection."""
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        if self.socket is not None:
            self.socket.close()
            self.socket = None
