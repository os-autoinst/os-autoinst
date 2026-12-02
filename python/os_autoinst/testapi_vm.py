# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shutdown polling and VM control helpers matching testapi.pm."""

from __future__ import annotations

import time

from os_autoinst import autotest, log
from os_autoinst.testapi_vars import ONE_MINUTE, _scale_timeout


def check_shutdown(timeout: float | None = None) -> bool:
    """Poll the backend until it reports shutdown or the timeout expires."""
    remaining = ONE_MINUTE if timeout is None else timeout
    log.log_call("timeout", remaining)
    remaining = _scale_timeout(remaining)
    while remaining >= 0:
        is_shutdown = int(autotest.query_isotovideo("backend_is_shutdown") or 0)  # type: ignore[call-overload]
        if is_shutdown < 0:
            log.diag("Backend does not implement is_shutdown - just sleeping")
            time.sleep(remaining)
        if is_shutdown:
            return True
        time.sleep(1)
        remaining -= 1
    return False


def assert_shutdown(timeout: float | None = None) -> None:
    """Assert that the SUT powers off, recording a screenshot either way."""
    cur = autotest.get_current_test()
    if check_shutdown(timeout):
        if cur:
            cur.take_screenshot("ok")
        return
    if cur:
        cur.take_screenshot("fail")
    msg = "Machine didn't shut down!"
    raise RuntimeError(msg)


def power(action: str) -> None:
    """Control SUT power state."""
    autotest.query_isotovideo("backend_power", {"action": action})


def eject_cd() -> None:
    """Eject CD-ROM medium."""
    autotest.query_isotovideo("backend_eject_cd")


def disconnect_usb() -> None:
    """Disconnect attached USB device."""
    autotest.query_isotovideo("backend_disconnect_usb")


def switch_network() -> None:
    """Toggle VM network device state."""
    autotest.query_isotovideo("backend_switch_network")


def save_memory_dump() -> None:
    """Save guest VM memory dump."""
    autotest.query_isotovideo("backend_save_memory_dump")


def freeze_vm() -> None:
    """Pause guest VM CPU execution."""
    autotest.query_isotovideo("backend_freeze_vm")


def resume_vm() -> None:
    """Resume guest VM CPU execution."""
    autotest.query_isotovideo("backend_resume_vm")


def save_storage() -> None:
    """Commit guest VM disks snapshot."""
    autotest.query_isotovideo("backend_save_storage")
