# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Serial capture file handling."""

from __future__ import annotations

import re
import time
from pathlib import Path

from os_autoinst.regex import to_python


class SerialBackend:
    """Read and wait on the serial capture file."""

    def truncate_serial_file(self) -> None:
        """Truncate the serial capture file."""
        with Path(self.serialfile).open("w", encoding="utf-8"):
            pass

    def clear_serial_buffer(self, _args: object = None) -> int:
        """Set the serial offset to the current file size."""
        try:
            self.serial_offset = Path(self.serialfile).stat().st_size
        except FileNotFoundError:
            self.serial_offset = 0
        return self.serial_offset

    def read_serial(self, position: int, whence: int = 0) -> tuple[str, int]:
        """Read the serial capture file from a position and return data and offset."""
        path = Path(self.serialfile)
        if not path.exists():
            return "", position
        with path.open(encoding="utf-8", errors="replace", newline="") as handle:
            handle.seek(position, whence)
            data = handle.read()
            return data, handle.tell()

    def wait_serial(self, args: dict[str, object]) -> dict[str, object]:
        """Wait for a pattern in the serial capture file."""
        regexp = args.get("regexp")
        timeout = args.get("timeout", 0)
        console = self.current_console
        if console is not None and console.is_serial_terminal():
            return console_screen_read(self.current_screen, regexp, timeout, args)
        patterns = regexp if isinstance(regexp, list) else [regexp]
        initial_time = time.time()
        current_offset = self.serial_offset
        read_pos = self.serial_offset
        collected = ""
        matched = False
        while time.time() < initial_time + timeout:
            chunk, read_pos = self.read_serial(read_pos)
            collected += chunk
            for pattern in patterns:
                if args.get("no_regex"):
                    index = collected.find(pattern)
                    if index >= 0:
                        current_offset += len(pattern) + index
                        collected = collected[: index + len(pattern)]
                        matched = True
                        break
                else:
                    found = re.search(to_python(pattern), collected)
                    if found:
                        current_offset += found.end()
                        collected = collected[: found.end()]
                        matched = True
                        break
            if matched:
                break
            self.run_capture_loop(1)
        self.serial_offset = current_offset
        return {"matched": matched, "string": collected}


def console_screen_read(screen: object, regexp: object, timeout: float, args: dict[str, object]) -> object:
    """Forward a serial terminal read to the console screen."""
    options = {key: value for key, value in args.items() if key not in {"cmd", "json_cmd_token", "regexp", "timeout"}}
    return screen.read_until(regexp, timeout, **options)
