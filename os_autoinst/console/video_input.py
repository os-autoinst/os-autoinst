# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Input helper and keyboard emulator of the video stream console."""

from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import]
import urllib.error
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING

from os_autoinst import log

if TYPE_CHECKING:
    from typing import BinaryIO

OK = "ok\n"


class InputChannel:
    """Line-oriented helper process controlling the SUT keyboard and pointer."""

    def __init__(self, command: str) -> None:
        """Start the helper command with pipes on its standard input and output."""
        self.process = subprocess.Popen(  # ruff: ignore[subprocess-popen-with-shell-equals-true]
            command, shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )

    @property
    def stdin(self) -> BinaryIO:
        """The helper's standard input."""
        return self.process.stdin  # type: ignore[return-value]

    def write(self, line: str) -> bool:
        """Write one command line, False when the pipe is gone."""
        try:
            self.process.stdin.write(line.encode())  # type: ignore[union-attr]
            self.process.stdin.flush()  # type: ignore[union-attr]
        except (OSError, ValueError):
            return False
        return True

    def read(self) -> str:
        """Read one reply line, empty when the pipe is gone."""
        try:
            return self.process.stdout.readline().decode(errors="replace")  # type: ignore[union-attr]
        except (OSError, ValueError):
            return ""

    def close(self) -> None:
        """Close both pipes and reap the helper."""
        self.process.stdin.close()  # type: ignore[union-attr]
        self.process.stdout.close()  # type: ignore[union-attr]
        self.process.wait()


class KeyboardEmulator:
    """RPi Pico W based keyboard emulator reached over HTTP."""

    def __init__(self, base_url: str) -> None:
        """Remember the device URL the emulator listens on."""
        self.base_url = base_url

    def send(self, **args: object) -> dict[str, object]:
        """Send one key or text request and log the device's answer."""
        parsed = urllib.parse.urlsplit(self.base_url)
        query = urllib.parse.urlencode({name: str(value) for name, value in args.items()})
        url = urllib.parse.urlunsplit(parsed._replace(query=query))
        try:
            response = urllib.request.urlopen(url)  # ruff: ignore[suspicious-url-open-usage]
        except urllib.error.HTTPError as err:
            response = err
        with response:
            body = response.read()
        answer = body.decode(errors="replace").removesuffix("\n")
        log.diag(f"Keyboard emulator says: {answer!r}")
        return {}
