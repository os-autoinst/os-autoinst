# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH screen transport mirroring consoles/ssh_screen.pm."""

from __future__ import annotations

import time
from pathlib import Path
from typing import IO

from os_autoinst import log
from os_autoinst.console.serial_terminal import SerialScreen, SshScreenError, SshTimeoutError, logged_type_string

TYPE_STRING_TIMEOUT = 60.0
LIBSSH2_ERROR_EAGAIN = -37


def parse_ssh_error(err: object) -> tuple[int, str]:
    """Extract integer error code and string message from SSH error return."""
    if isinstance(err, tuple):
        code = err[0] if err else 0
        desc = str(err[-1]) if len(err) > 1 else ""
        return int(code), desc
    return (int(err), "") if isinstance(err, int) else (0, str(err))


class SshScreen(SerialScreen):
    """SSH transport screen wrapping an SSH connection and channel."""

    def __init__(
        self,
        args_or_connection: object = None,
        *,
        ssh_connection: object = None,
        ssh_channel: object = None,
        logfile: str | Path | None = None,
    ) -> None:
        """Create an SSH screen from connection and channel."""
        conn = ssh_connection
        chan = ssh_channel
        log_path = logfile
        if isinstance(args_or_connection, dict):
            conn = args_or_connection.get("ssh_connection", conn)
            chan = args_or_connection.get("ssh_channel", chan)
            log_path = args_or_connection.get("logfile", log_path)
        elif args_or_connection is not None and conn is None:
            conn = args_or_connection

        if conn is None:
            msg = "Missing parameter ssh_connection"
            raise ValueError(msg)
        if chan is None:
            msg = "Missing parameter ssh_channel"
            raise ValueError(msg)

        self.ssh_connection = conn
        self.ssh_channel = chan
        self.logfile = Path(log_path) if log_path else None
        self.loghandle: IO[str] | None = None
        if self.logfile:
            self.logfile.parent.mkdir(parents=True, exist_ok=True)
            self.loghandle = self.logfile.open("a", encoding="utf-8")

        super().__init__(fd_read=chan, fd_write=chan)

    def close(self) -> None:
        """Close logfile handle if open."""
        if self.loghandle is not None:
            self.loghandle.close()
            self.loghandle = None

    def _log_read_error(self, error_seen: set[object]) -> None:
        """Query connection error and log once per seen error code."""
        err_func = getattr(self.ssh_connection, "error", None)
        if not callable(err_func):
            return
        errcode, errstr = parse_ssh_error(err_func())
        if errcode not in error_seen:
            error_seen.add(errcode)
            log.diag(f"SSH read error: {errcode} {errstr}")

    def do_read(
        self,
        buffer_ref: list[str] | None = None,
        *,
        max_size: int = 2048,
        _timeout: float | None = None,
    ) -> tuple[int, str] | None:
        """Read data from non-blocking SSH channel."""
        blocking = getattr(self.ssh_channel, "blocking", None)
        if callable(blocking) and blocking():
            msg = "We expect to get a none blocking SSH channel"
            raise SshScreenError(msg)

        stime = self.thetime()
        error_seen: set[object] = {LIBSSH2_ERROR_EAGAIN}

        while _timeout is None or _timeout == 0 or self.elapsed(stime) < _timeout:
            read_res = self.ssh_channel.read(max_size)
            if read_res is not None:
                data = read_res if isinstance(read_res, str) else read_res.decode("utf-8", errors="replace")
                if self.loghandle:
                    self.loghandle.write(data)
                    self.loghandle.flush()
                if buffer_ref is not None:
                    buffer_ref[0] = data
                return len(data), data

            self._log_read_error(error_seen)
            if _timeout == 0:
                break
            time.sleep(0.25)

        return None

    def _handle_write_error(self, chunk: object) -> None:
        """Check SSH channel write error and sleep on EAGAIN."""
        if chunk is None:
            err_func = getattr(self.ssh_connection, "error", None)
            errcode, errstr = parse_ssh_error(err_func()) if callable(err_func) else (0, "")
            if errcode != LIBSSH2_ERROR_EAGAIN:
                msg = f"Lost SSH connection to SUT: {errcode} {errstr}"
                raise SshScreenError(msg)
            time.sleep(0.1)
        elif chunk != LIBSSH2_ERROR_EAGAIN:
            msg = f"Lost SSH connection to SUT: {chunk}"
            raise SshScreenError(msg)
        else:
            time.sleep(0.1)

    def type_string(self, nargs: dict[str, object]) -> None:
        """Send keystrokes or text over the SSH channel."""
        log.diag(f"type_string: {logged_type_string(nargs)}")
        text = str(nargs.get("text", ""))
        terminate_with = nargs.get("terminate_with", "")
        if terminate_with == "ETX":
            text += "\x03"

        written = 0
        stime = self.thetime()

        while written < len(text):
            elapsed = self.elapsed(stime)
            if elapsed > TYPE_STRING_TIMEOUT:
                msg = f"consoles::ssh_screen::type_string: Timed out after {elapsed} seconds."
                raise SshTimeoutError(msg)

            chunk = self.ssh_channel.write(text[written:])
            if chunk is None or (isinstance(chunk, int) and chunk < 0):
                self._handle_write_error(chunk)
            else:
                written += int(chunk)

        if terminate_with == "EOT":
            eof_fn = getattr(self.ssh_channel, "send_eof", None)
            if callable(eof_fn):
                eof_fn()
