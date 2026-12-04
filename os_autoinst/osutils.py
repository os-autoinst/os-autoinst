# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Operating system helpers used by the ported QEMU components."""

import os
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from os_autoinst import log

SHELL = "/bin/sh"
SHELL_METACHARS = re.compile(r"""[\s|&;<>()$`\\"'*?\[\]{}~#=]""")
ERR_NO_DETAILS = "no details found"
ATTEMPT_INTERVAL_VAR = "OSUTILS_WAIT_ATTEMPT_INTERVAL"


def find_bin(directory: Path | str, *candidates: str) -> Path | None:
    """Return the first executable candidate inside directory."""
    for candidate in candidates:
        path = Path(directory, candidate)
        if path.exists() and os.access(path, os.X_OK):
            return path
    return None


def qv(string: str) -> list[str]:
    """Split a string into whitespace-separated words."""
    return string.split()


def quote(string: object) -> str:
    """Wrap a string in single quotes."""
    return f"'{string}'"


def gen_params(
    params: list[str],
    argument: str,
    parameter: object = None,
    *,
    prefix: str = "-",
    no_quotes: bool = False,
) -> list[str]:
    """Append one prefixed option and its value unless the value is falsy."""
    if not parameter:
        return params
    effective_prefix = prefix or "-"
    if isinstance(parameter, list):
        params.extend([f"{effective_prefix}{argument}", ",".join(map(str, parameter))])
        return params
    text = str(parameter)
    if not no_quotes and re.search(r"\s", text):
        text = quote(text)
    params.extend([f"{effective_prefix}{argument}", text])
    return params


def dd_gen_params(params: list[str], argument: str, parameter: object = None) -> list[str]:
    """Append one double-dash option and its value."""
    return gen_params(params, argument, parameter, prefix="--")


def run(*args: object) -> tuple[int, str]:
    """Run a command, return its exit status and output with stderr merged in."""
    cmd = [str(arg) for arg in args]
    log.diag(f"running `{' '.join(cmd)}`")
    combined = len(cmd) == 1 and bool(SHELL_METACHARS.search(cmd[0]))
    command = [SHELL, "-c", cmd[0]] if combined else cmd
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        command, check=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )
    return completed.returncode, completed.stdout.decode(errors="replace").removesuffix("\n")


def run_diag(*args: object) -> str | None:
    """Run a command and log its outcome without raising on failure."""
    joined = " ".join(map(str, args))
    try:
        status, output = run(*args)
    except OSError as err:
        log.diag(f"Fatal error in command `{joined}`: {err}")
        return None
    suffix = f"\n{output}" if output else ""
    log.diag(f"Command `{joined}` terminated with {status}{suffix}")
    return output


def runcmd_out(*cmd: object) -> tuple[int, str]:
    """Run a command, raising when it fails, and return exit status and output."""
    status, output = run(*cmd)
    if status != 0:
        details = f": '{output}'" if output else ""
        msg = f"runcmd '{' '.join(map(str, cmd))}' failed with exit code {status}{details}"
        raise RuntimeError(msg)
    return status, output.removesuffix("\n")


def runcmd(*cmd: object) -> int:
    """Run a command and log its output, returning the exit status."""
    status, output = runcmd_out(*cmd)
    if output:
        log.diag(output)
    return status


def wait_attempt() -> None:
    """Sleep for the configured attempt interval."""
    time.sleep(float(os.environ.get(ATTEMPT_INTERVAL_VAR, "1")))


def attempt(*args: object) -> None:
    """Retry a callback until a condition holds or the attempt budget runs out."""
    fallback: Callable[[], object] | None
    if args and isinstance(args[0], Mapping):
        spec = cast("Mapping[str, object]", args[0])
        total = cast("int", spec["attempts"])
        condition = cast("Callable[[], object]", spec["condition"])
        cb = cast("Callable[[], object]", spec["cb"])
        fallback = cast("Callable[[], object] | None", spec.get("or"))
    else:
        positional = list(args)
        total = cast("int", positional[0])
        condition = cast("Callable[[], object]", positional[1])
        cb = cast("Callable[[], object]", positional[2])
        rest = positional[3:]
        fallback = cast("Callable[[], object] | None", rest[0] if rest else None)
    attempts = 0
    while not condition() and attempts < total:
        log.diag(f"Waiting for {attempts} attempts")
        cb()
        wait_attempt()
        attempts += 1
    if fallback is not None and not condition():
        fallback()
    log.diag(f"Finished after {attempts} attempts")


def port_details(port: int | str) -> str:
    """Return ss output lines mentioning the port, or a placeholder."""
    command = ["ss", "-tlnp"]
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        command, check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    matches = [
        f"{line}\n"
        for line in completed.stdout.decode(errors="replace").splitlines()
        if re.search(rf"\b{port}\b", line)
    ]
    return "".join(matches) if matches else ERR_NO_DETAILS
