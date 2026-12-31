# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keyboard, typing, serial wait and script execution helpers matching testapi.pm."""

from __future__ import annotations

from os_autoinst import log
from os_autoinst.testapi_vars import (
    DEFAULT_MAX_INTERVAL,
    DEFAULT_SERIAL_TIMEOUT,
    get_password,
)


def send_key(
    key: str,
    do_wait: bool = True,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
    max_interval: int | None = None,
) -> None:
    """Send key sequence to SUT."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    payload: dict[str, object] = {"key": key, "do_wait": int(do_wait)}
    if max_interval is not None:
        payload["max_interval"] = max_interval
    autotest.query_isotovideo("backend_send_key", payload)


def hold_key(key: str) -> None:
    """Press and hold key down."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    autotest.query_isotovideo("backend_hold_key", {"key": key})


def release_key(key: str) -> None:
    """Release held key."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    autotest.query_isotovideo("backend_release_key", {"key": key})


def type_string(  # ruff: ignore[too-many-arguments,too-many-positional-arguments]
    string: str,
    max_interval: int | None = None,
    wait_screen_change: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
    wait_still_screen: float | None = None,
    timeout: float | None = None,
    similarity_level: float | None = None,
    secret: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
    lf: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
    terminate_with: str | None = None,
) -> None:
    """Type string characters into SUT console, masking secrets in the log."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    text = f"{string}\n" if lf else string
    interval = max_interval if max_interval is not None else DEFAULT_MAX_INTERVAL
    log.log_call(
        "string",
        text,
        "max_interval",
        interval,
        "wait_screen_change",
        int(wait_screen_change),
        "wait_still_screen",
        wait_still_screen or 0,
        "timeout",
        timeout or 30,
        "similarity_level",
        similarity_level or 47,
        masked=[text] if secret else None,
    )
    payload: dict[str, object] = {"text": text, "max_interval": interval}
    if terminate_with:
        payload["terminate_with"] = terminate_with
    autotest.query_isotovideo("backend_type_string", payload)
    if wait_screen_change or wait_still_screen:
        from os_autoinst import testapi_screen  # ruff: ignore[import-outside-top-level]

        if wait_screen_change:
            testapi_screen.wait_screen_change(timeout=float(wait_screen_change))
        if wait_still_screen:
            testapi_screen.wait_still_screen(float(wait_still_screen), timeout=timeout)


def type_password(password: str | None = None, max_interval: int | None = None) -> None:
    """Type the password into the SUT without logging the string."""
    value = password if password is not None else (get_password() or "")
    type_string(value, max_interval=max_interval if max_interval is not None else 100, secret=True)


def enter_cmd(cmd_str: str, max_interval: int | None = None, **kwargs: object) -> None:
    """Type a command and finish it with a line feed."""
    type_string(cmd_str, max_interval=max_interval, lf=True, **kwargs)  # type: ignore[arg-type]


def wait_serial(regexp: object = None, *args: object, **kwargs: object) -> object:
    """Wait for serial console output matching regular expression."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    options = dict(kwargs)
    positional = list(args)
    if positional and "timeout" not in options:
        options["timeout"] = positional.pop(0)
    if positional and "expect_not_found" not in options:
        options["expect_not_found"] = positional.pop(0)
    timeout = options.get("timeout")
    payload: dict[str, object] = {
        "regexp": str(regexp) if regexp else "",
        "timeout": timeout if timeout is not None else DEFAULT_SERIAL_TIMEOUT,
    }
    for k in ("no_regex", "quiet", "record_output", "buffer_size", "record_command"):
        if k in options:
            payload[k] = options[k]
    rsp = autotest.query_isotovideo("backend_wait_serial", payload)
    if isinstance(rsp, dict) and rsp.get("matched"):
        string = str(rsp.get("string", "")).replace("\r\n", "\n")
        cur = autotest.get_current_test()
        if cur:
            cur.record_serialresult(str(regexp), "ok", string, **options)
        log.fctres(f"{regexp}: ok")
        return string
    return None


def script_run(cmd_str: str, *args: object, **kwargs: object) -> object:
    """Delegate script execution to active distribution."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    distri = autotest.get_distri()
    return distri.script_run(cmd_str, *args, **kwargs)


def assert_script_run(cmd_str: str, *args: object, **kwargs: object) -> object:
    """Delegate asserted script execution to active distribution."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    distri = autotest.get_distri()
    return distri.assert_script_run(cmd_str, *args, **kwargs)


def script_sudo(prog: str, wait: int = 10) -> object:
    """Delegate sudo execution to active distribution."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    distri = autotest.get_distri()
    return distri.script_sudo(prog, wait=wait)


def assert_script_sudo(prog: str, wait: int = 10) -> object:
    """Delegate asserted sudo execution to active distribution."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    distri = autotest.get_distri()
    return distri.assert_script_sudo(prog, wait=wait)


def background_script_run(cmd_str: str, **kwargs: object) -> str:
    """Delegate background script execution to active distribution."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    distri = autotest.get_distri()
    return distri.background_script_run(cmd_str, **kwargs)


def script_output(script_str: str, *args: object, **kwargs: object) -> str:
    """Delegate script stdout capture to active distribution."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    distri = autotest.get_distri()
    return distri.script_output(script_str, *args, **kwargs)


def validate_script_output(script_str: str, verify: object, *args: object, **kwargs: object) -> str:
    """Delegate validated script stdout capture to active distribution."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    distri = autotest.get_distri()
    return distri.validate_script_output(script_str, verify, *args, **kwargs)


def start_audiocapture() -> None:
    """Start audio recording in backend."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    cur = autotest.get_current_test()
    if cur:
        fn = cur.capture_filename()
        autotest.query_isotovideo("backend_start_audiocapture", {"filename": fn})


def assert_recorded_sound(mustmatch: object, _timeout: float | None = None) -> None:
    """Assert audio capture matches needle."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    cur = autotest.get_current_test()
    if cur:
        res = cur.stop_audiocapture()
        cur.verify_sound_image(str(res.get("audio")), mustmatch, check=False)


def check_recorded_sound(mustmatch: object, _timeout: float | None = None) -> object:
    """Check audio capture for needle match without fatal failure."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    cur = autotest.get_current_test()
    if cur:
        res = cur.stop_audiocapture()
        return cur.verify_sound_image(str(res.get("audio")), mustmatch, check=True)
    return None
