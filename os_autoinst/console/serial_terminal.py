# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Serial terminal screen base mirroring consoles/serial_screen.pm."""

from __future__ import annotations

import re
import time

from os_autoinst import log
from os_autoinst.backend.errors import BackendError
from os_autoinst.regex import to_python

SOCKET_READ_BUFFER_SIZE = 4096
LIBSSH2_ERROR_EAGAIN = -37
MASKED_TEXT = "[masked]"

ERR_TRYING_TO_USE_KEYS = (
    "Virtio terminal and svirt serial terminal do not support send_key. Use\n"
    "type_string (possibly with an ANSI/XTERM escape sequence), or switch to a\n"
    "console which sends key presses, not terminal codes.\n"
)


class SshScreenError(BackendError):
    """Error raised during SSH screen operations."""


class SshTimeoutError(BackendError, TimeoutError):
    """Timeout raised during SSH screen operations."""


def logged_type_string(nargs: dict[str, object]) -> dict[str, object]:
    """Return type_string arguments safe for logging, masking secrets."""
    if not nargs.get("secret"):
        return nargs
    return {**nargs, "text": MASKED_TEXT}


class SerialScreen:
    """Base class for stream-based terminal screens."""

    def __init__(self, fd_read: object, fd_write: object = None) -> None:
        """Initialize serial screen with read and write descriptors."""
        self.fd_read = fd_read
        self.fd_write = fd_write if fd_write is not None else fd_read
        self.carry_buffer = ""

    def __getitem__(self, key: str) -> object:
        """Allow dict-like access to attributes."""
        return getattr(self, key)

    def __setitem__(self, key: str, value: object) -> None:
        """Allow dict-like mutation of attributes."""
        setattr(self, key, value)

    @staticmethod
    def thetime() -> float:
        """Return current monotonic timestamp."""
        return time.monotonic()

    @classmethod
    def elapsed(cls, start: float) -> float:
        """Return seconds elapsed since start."""
        return cls.thetime() - start

    @classmethod
    def remaining(cls, start: float, timeout: float) -> float:
        """Return remaining seconds until timeout."""
        return timeout - cls.elapsed(start)

    def send_key(self, nargs: dict[str, object]) -> None:
        """Send a key event, only supporting ret as newline."""
        if nargs.get("key") != "ret":
            raise SshScreenError(ERR_TRYING_TO_USE_KEYS)
        args = dict(nargs)
        args["text"] = "\n"
        self.type_string(args)

    @staticmethod
    def hold_key(_args: dict[str, object]) -> None:
        """Raise error as hold_key is unsupported."""
        raise SshScreenError(ERR_TRYING_TO_USE_KEYS)

    @staticmethod
    def release_key(_args: dict[str, object]) -> None:
        """Raise error as release_key is unsupported."""
        raise SshScreenError(ERR_TRYING_TO_USE_KEYS)

    def type_string(self, nargs: dict[str, object]) -> None:
        """Write string to the write descriptor."""
        log.diag(f"type_string: {logged_type_string(nargs)}")
        text = str(nargs.get("text", ""))
        terminate_with = nargs.get("terminate_with")
        if terminate_with == "ETX":
            text += "\x03"
        elif terminate_with == "EOT":
            text += "\x04"
        write_fn = getattr(self.fd_write, "write", None)
        if callable(write_fn):
            write_fn(text)

    def do_read(
        self,
        buffer_ref: list[str] | None = None,
        *,
        max_size: int = 2048,
        _timeout: float | None = None,
    ) -> tuple[int, str] | None:
        """Read data from the read descriptor."""
        read_fn = getattr(self.fd_read, "read", None)
        if callable(read_fn):
            data = read_fn(max_size)
            if data is not None:
                text = data if isinstance(data, str) else data.decode("utf-8", errors="replace")
                if buffer_ref is not None:
                    buffer_ref[0] = text
                return len(text), text
        return None

    @staticmethod
    def _match_pattern(
        rbuf: str,
        pattern: str | list[str],
        *,
        no_regex: bool,
    ) -> tuple[str, str, str] | None:
        """Check for pattern in carry buffer, returning (match, prematch, postmatch) if matched."""
        if no_regex:
            patterns = pattern if isinstance(pattern, list) else [pattern]
            for p in patterns:
                idx = rbuf.find(p)
                if idx >= 0:
                    return p, rbuf[:idx], rbuf[idx + len(p) :]
            return None

        re_pattern = (
            re.compile("|".join(f"({to_python(p)})" for p in pattern))
            if isinstance(pattern, list)
            else re.compile(to_python(pattern))
        )
        m = re_pattern.search(rbuf)
        if m:
            return m.group(0), rbuf[: m.start()], rbuf[m.end() :]
        return None

    def read_until(  # ruff: ignore[too-many-arguments]
        self,
        pattern: str | list[str],
        timeout: float,
        *,
        buffer_size: int = SOCKET_READ_BUFFER_SIZE,
        record_output: bool = False,
        exclude_match: bool = False,
        no_regex: bool = False,
        **_ignored: object,
    ) -> dict[str, object] | str:
        """Monitor the serial console for a character sequence matching pattern."""
        buflen = buffer_size or SOCKET_READ_BUFFER_SIZE
        overflow: str | None = "" if record_output else None
        sttime = self.thetime()
        rbuf = self.carry_buffer
        loops = 0

        while True:
            loops += 1
            hit = self._match_pattern(rbuf, pattern, no_regex=no_regex)
            if hit is not None:
                match, prematch, self.carry_buffer = hit
                break

            if self.elapsed(sttime) >= timeout:
                self.carry_buffer = rbuf
                return {"matched": 0, "string": (overflow or "") + rbuf}

            rem = self.remaining(sttime, timeout)
            read_res = self.do_read(max_size=buflen // 2, _timeout=rem)
            if read_res is None:
                continue

            read_len, chunk = read_res
            if len(rbuf) + read_len > buflen:
                remove_len = read_len - (buflen - len(rbuf))
                if overflow is not None:
                    overflow += rbuf[:remove_len]
                rbuf = rbuf[remove_len:]
            rbuf += chunk

        elapsed = self.elapsed(sttime)
        log.fctinfo(f"Matched output from SUT in {loops} loops & {elapsed} seconds: {match}")
        out = overflow or ""
        if exclude_match:
            return out + prematch
        return {"matched": 1, "string": out + prematch + match}

    def peak(self, *, buffer_size: int = SOCKET_READ_BUFFER_SIZE) -> str:
        """Read and return pending data without consuming from carry buffer."""
        buflen = buffer_size
        total_read = 0
        while True:
            res = self.do_read(max_size=buflen, _timeout=0)
            if res is None:
                break
            count, text = res
            self.carry_buffer += text
            total_read += count
            if count == 0 or total_read >= buflen:
                break
        log.fctinfo(f"Peaked {total_read + len(self.carry_buffer)} bytes")
        return self.carry_buffer

    @staticmethod
    def current_screen() -> int:
        """Return 0 as serial screen has no graphical screen."""
        return 0

    @staticmethod
    def request_screen_update(*_args: object, **_kwargs: object) -> None:
        """Screen updates are no-op for serial screens."""
