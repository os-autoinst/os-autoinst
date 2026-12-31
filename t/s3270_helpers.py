# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fakes for the 3270 console tests, asserting the Perl oracle's command flow."""

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, private-member-access, unused-method-argument, unused-lambda-argument]
from __future__ import annotations

import io
from collections import deque
from typing import TYPE_CHECKING

from os_autoinst.console import s3270
from os_autoinst.console.s3270 import S3270

if TYPE_CHECKING:
    import pytest


class FakeStdout:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.reads = 0

    def read(self, size: int) -> str:
        self.reads += 1
        chunk, self.text = self.text[:size], self.text[size:]
        return chunk


class FakeStdin:
    def __init__(self) -> None:
        self.written = ""
        self.flushes = 0
        self.closed = False

    def write(self, text: str) -> int:
        self.written += text
        return len(text)

    def flush(self) -> None:
        self.flushes += 1

    def close(self) -> None:
        self.closed = True


class FakeProcess:
    def __init__(self, stdout_text: str = "", *, stdin: bool = True, stdout: bool = True) -> None:
        self.stdin = FakeStdin() if stdin else None
        self.stdout = FakeStdout(stdout_text) if stdout else None
        self.stderr = io.StringIO()
        self.waits = 0

    def wait(self) -> int:
        self.waits += 1
        return 0


class FakeBackend:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def request_screen_update(self) -> None:
        self.calls.append("request_screen_update")

    def capture_screenshot(self) -> None:
        self.calls.append("capture_screenshot")


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class ExpectResponder:
    def __init__(
        self,
        snaps: list[list[str]],
        waits: list[bool],
        *,
        clock: Clock | None = None,
        advance: float = 0,
    ) -> None:
        self.snaps = deque(snaps)
        self.waits = deque(waits)
        self.clock = clock
        self.advance = advance
        self.commands: list[str] = []

    def __call__(self, command: str = "", command_status: str = "ok") -> dict[str, object]:
        self.commands.append(command)
        if command.startswith("Wait("):
            if self.waits.popleft():
                return {"command_output": [], "command_status": "ok", "terminal_status": ""}
            return {"command_output": ["Wait: Timed out"], "command_status": "any", "terminal_status": ""}
        if command == "Snap(Ascii)":
            if self.clock is not None:
                self.clock.now += self.advance
            return {"command_output": self.snaps.popleft(), "command_status": "ok", "terminal_status": ""}
        if command in {"Snap", "Clear"}:
            return {"command_output": [], "command_status": "ok", "terminal_status": ""}
        msg = f"unexpected command {command!r}"
        raise AssertionError(msg)


class ConsoleRecorder:
    def __init__(self) -> None:
        self.commands: list[str] = []

    def __call__(self, command: str = "", command_status: str = "ok") -> dict[str, object]:
        self.commands.append(command)
        return {"command_output": ["success"], "command_status": "ok", "terminal_status": ""}


def make_console(**variables: object) -> S3270:
    return S3270("x3270", {}, variables=variables)


def make_login_console() -> S3270:
    console = make_console()
    console.zvm_host = "host"
    console.guest_user = "guest"
    console.guest_login = "secret"
    return console


def install_expect(
    monkeypatch: pytest.MonkeyPatch,
    console: S3270,
    snaps: list[list[str]],
    waits: list[bool],
    *,
    advance: float = 0,
) -> tuple[ExpectResponder, Clock]:
    clock = Clock()
    responder = ExpectResponder(snaps, waits, clock=clock, advance=advance)
    monkeypatch.setattr(s3270, "_time", clock)
    console.send_3270 = responder  # type: ignore[method-assign]
    return responder, clock
