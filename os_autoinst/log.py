# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Logging primitives with log.pm parity."""

import datetime as dt
import fcntl
import inspect
import os
import sys
from pathlib import Path

from os_autoinst.log_call import log_call, update_line_number

__all__ = [
    "diag",
    "fctinfo",
    "fctres",
    "fctwarn",
    "format_line",
    "init_logger",
    "log_call",
    "modstate",
    "update_line_number",
]

_CODES = {
    "reset": "\x1b[0m",
    "white": "\x1b[37m",
    "green": "\x1b[32m",
    "yellow": "\x1b[33m",
    "red": "\x1b[31m",
    "bold blue": "\x1b[1;34m",
}
ERR_MISSING_INPUT = "missing input"


def _color(name: str) -> str:
    """Return ANSI escape for name unless colours are disabled."""
    return "" if "NO_COLOR" in os.environ or "ANSI_COLORS_DISABLED" in os.environ else _CODES[name]


def _now() -> str:
    """Return the UTC ISO8601 timestamp with microseconds and a ``Z`` suffix."""
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def format_line(level: str, *items: object) -> str:
    """Format one log record with continuation lines indented by two spaces."""
    text = "\n".join([*map(str, items), ""])[:-1]
    lines = text.split("\n")
    body = "\n".join([lines[0], *[f"  {line}" for line in lines[1:]]])
    return f"[{_now()}] [{level}] [pid:{os.getpid()}] {body}\n"


def _short_module(module: str) -> str:
    """Return the caller package as Perl names it, with the API modules collapsed to ``testapi``."""
    prefix, _, rest = module.partition(".")
    if not rest or prefix != "os_autoinst":
        return module
    return "testapi" if rest.startswith("testapi") else rest


def _caller_name() -> str:
    """Return module::name of the caller's caller."""
    caller = inspect.stack(context=0)[2]
    module = caller.frame.f_globals.get("__name__", "")
    return f"{_short_module(module)}::{caller.function}"


class _Logger:
    """Minimal Mojo::Log replacement writing to stderr or a file."""

    def __init__(self, path: Path | str | None = None) -> None:
        """Initialize logger with optional file target."""
        self.path = Path(path) if path else None

    def emit(self, level: str, items: list[object]) -> None:
        """Write one formatted record to the configured target."""
        text = format_line(level, *items)
        if self.path is None:
            sys.stderr.write(text)
            sys.stderr.flush()
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                handle.write(text)
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


logger = _Logger()
direct_output = False


def init_logger() -> None:
    """Route log output to testresults/autoinst-log.txt unless direct output is on."""
    if not direct_output:
        logger.path = Path("testresults", "autoinst-log.txt")


def diag(*args: object) -> None:
    """Log a debug message, colouring the final argument white."""
    if not args:
        raise RuntimeError(ERR_MISSING_INPUT)
    items = [*args[:-1], f"{_color('white')}{args[-1]}{_color('reset')}"]
    logger.emit("debug", items)


def fctres(text: object, fname: str | None = None) -> None:
    """Log a test result line with the >>> marker."""
    name = fname or _caller_name()
    logger.emit("debug", [f"{_color('green')}>>> {name}: {text}{_color('reset')}"])


def fctinfo(text: object, fname: str | None = None) -> None:
    """Log an informational line with the ::: marker."""
    name = fname or _caller_name()
    logger.emit("info", [f"{_color('yellow')}::: {name}: {text}{_color('reset')}"])


def fctwarn(text: object, fname: str | None = None) -> None:
    """Log a warning line with the !!! marker."""
    name = fname or _caller_name()
    logger.emit("warn", [f"{_color('red')}!!! {name}: {text}{_color('reset')}"])


def modstate(*text: object) -> None:
    """Log a module state line with the ||| marker."""
    logger.emit("debug", [f"{_color('bold blue')}||| {' '.join(map(str, text))}{_color('reset')}"])
