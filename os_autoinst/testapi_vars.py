# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test variables, credentials, serial device and URL helpers matching testapi.pm."""

from __future__ import annotations

import base64
import hashlib
import re

from os_autoinst import log
from os_autoinst import vars as autoinst_vars

DEFAULT_MAX_INTERVAL = 250
DEFAULT_ASSERT_TIMEOUT = 30
DEFAULT_TIMEOUT = 90
DEFAULT_WAIT_TIMEOUT = 90
DEFAULT_SCREEN_CHANGE_TIMEOUT = 10
DEFAULT_SCREEN_CHANGE_SIMILARITY = 50
DEFAULT_STILL_SIMILARITY = 47
DEFAULT_SERIAL_TIMEOUT = 90
TIMEOUT_INCREASE = 10
ONE_MINUTE = 60

_realname: str = "Bernhard M. Wiedemann"
_username: str | None = None
_password: str | None = None
_serialdev: str | None = None
_stash: dict[str, object] = {}

cmd: dict[str, str] = {
    "ret": "\n",
    "spc": " ",
    "esc": "\x1b",
    "tab": "\t",
    "backspace": "\x08",
}


def get_realname() -> str:
    """Return configured realname credential."""
    return _realname


def set_realname(val: str) -> None:
    """Update configured realname credential."""
    global _realname  # ruff: ignore[global-statement]
    _realname = val


def get_username() -> str | None:
    """Return configured username credential."""
    return _username


def set_username(val: str | None) -> None:
    """Update configured username credential."""
    global _username  # ruff: ignore[global-statement]
    _username = val


def get_password() -> str | None:
    """Return configured password credential."""
    return _password


def set_password(val: str | None) -> None:
    """Update configured password credential."""
    global _password  # ruff: ignore[global-statement]
    _password = val


def _serialdev_default() -> str:
    """Derive the serial device name from the architecture variables."""
    if autoinst_vars.get_var("OFW") or re.search(r"s390x|pvm_hmc", str(autoinst_vars.get_var("BACKEND") or "")):
        return "hvc0"
    if check_var("ARCH", "s390x") and check_var("BACKEND", "qemu"):
        return "ttysclp0"
    return str(autoinst_vars.get_var("SERIALDEV") or "ttyS0")


def init() -> None:
    """Initialize the serial device from the job variables."""
    global _serialdev  # ruff: ignore[global-statement]
    _serialdev = _serialdev_default()


def get_serialdev() -> str | None:
    """Return configured serial device name."""
    return _serialdev


def set_serialdev(val: str | None) -> None:
    """Update configured serial device name."""
    global _serialdev  # ruff: ignore[global-statement]
    _serialdev = val


def get_var(key: str, default: object = None) -> object:
    """Retrieve test variable value."""
    return autoinst_vars.get_var(key, default)


def set_distribution(distri: object = None) -> None:
    """Register the distribution created by main.pm in the Python scheduler."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    current = autotest.get_distri()
    if isinstance(distri, dict):
        current.init()
    autotest.set_distri(current)


def get_distribution() -> object:
    """Return the distribution used by the Python scheduler."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    return autotest.get_distri()


def get_required_var(key: str) -> object:
    """Retrieve test variable, raising when unset."""
    val = autoinst_vars.get_var(key)
    if val is None:
        msg = f"Variable {key} is required but not set"
        raise RuntimeError(msg)
    return val


def check_var(key: str, value: object) -> bool:
    """Return True if variable equals value."""
    cur = autoinst_vars.get_var(key)
    return str(cur) == str(value) if cur is not None else False


def set_var(
    key: str,
    value: object,
    reload_needles: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
) -> None:
    """Set test variable and optionally request backend needle reload."""
    autoinst_vars.set_var(key, value)
    if reload_needles:
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        autoinst_vars.save_vars()
        autotest.query_isotovideo("backend_reload_needles", {"variables": autoinst_vars.to_dict()})


def _split_list(value: object) -> list[str]:
    """Split a variable on commas and semicolons, dropping trailing empties."""
    if not value:
        return []
    parts = re.split(r"[,;]", str(value))
    while parts and not parts[-1]:
        parts.pop()
    return parts


def get_var_array(key: str, default: object = None) -> list[str]:
    """Return the variable split on commas or semicolons, or the default list."""
    items = _split_list(autoinst_vars.get_var(key))
    return items or _split_list(default)


def check_var_array(key: str, value: object) -> bool:
    """Check if value is present in array variable."""
    items = get_var_array(key)
    return str(value) in items


def host_ip(**args: object) -> str:
    """Return the address the SUT uses to reach the worker."""
    inside_sut = args.get("inside_sut", 1)
    if autoinst_vars.get_var("BACKEND") == "qemu" and inside_sut:
        return str(autoinst_vars.get_var("QEMU_HOST_IP") or "10.0.2.2")
    return str(autoinst_vars.get_var("WORKER_HOSTNAME") or "localhost")


def autoinst_url(path: str = "", query: dict[str, object] | None = None, args: dict[str, object] | None = None) -> str:
    """Return URL for the worker HTTP server as seen from the SUT."""
    host = str(autoinst_vars.get_var("AUTOINST_URL_HOSTNAME") or host_ip(**(args or {})))
    port = int(autoinst_vars.get_var("QEMUPORT") or 15222) + 1
    token = str(autoinst_vars.get_var("JOBTOKEN") or "")
    url = f"http://{host}:{port}/{token}{path}"
    if query:
        url += "?" + "&".join(f"{key}={value}" for key, value in sorted(query.items()))
    return url


def data_url(name: str) -> str:
    """Return the URL for test data, repository assets or other assets."""
    if re.fullmatch(r"REPO_\d", name):
        path = f"/assets/repo/{autoinst_vars.get_var(name)}"
    elif re.fullmatch(r"ASSET_\d", name):
        path = f"/assets/other/{autoinst_vars.get_var(name)}"
    else:
        path = f"/data/{name}"
    return autoinst_url(path)


def stash(key: str | None = None, value: object = None) -> object:
    """Store or retrieve data in session stash."""
    if key is None:
        return dict(_stash)
    if value is not None:
        _stash[key] = value
    return _stash.get(key)


def delete_stash(key: str) -> object:
    """Remove key from session stash."""
    return _stash.pop(key, None)


def debug_stash() -> dict[str, object]:
    """Return copy of session stash."""
    return dict(_stash)


def hashed_string(string: str, count: int | None = None) -> str:
    """Return the truncated MD5 base64 digest with regex-safe characters."""
    digest = hashlib.md5(string.encode("utf-8"), usedforsecurity=False).digest()
    encoded = base64.b64encode(digest).decode("ascii").rstrip("=")
    encoded = encoded.replace("+", "_").replace("/", "~")
    return encoded[: count if count is not None else 5]


def is_serial_terminal() -> bool:
    """Return True if active console is a serial terminal."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    try:
        rsp = autotest.query_isotovideo("backend_is_serial_terminal")
        return bool(isinstance(rsp, dict) and rsp.get("yesorno"))
    except (RuntimeError, OSError):
        return False


def _scale_timeout(timeout: float) -> float:
    """Scale a timeout by the TIMEOUT_SCALE variable like bmwqemu::scale_timeout."""
    scale = autoinst_vars.get_var("TIMEOUT_SCALE") or 1
    return float(timeout) * float(scale)  # type: ignore[arg-type]


def diag(*args: object) -> None:
    """Log informational message."""
    log.diag(*args)


def query_isotovideo(cmd_str: str, args: dict[str, object] | None = None) -> object:
    """Send command query to isotovideo over JSON-RPC."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    return autotest.query_isotovideo(cmd_str, args)
