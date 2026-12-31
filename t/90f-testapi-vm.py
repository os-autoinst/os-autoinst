# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

from typing import Any
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, testapi, testapi_vm, vars


class _Clock:
    """Test double for time.sleep so the shutdown poll does not wait."""

    def __init__(self, sleeps: list[float]) -> None:
        self.sleeps = sleeps

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


@pytest.fixture(autouse=True)
def _reset_vm_state(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})


def test_shutdown_polling(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(testapi_vm, "time", _Clock(sleeps))
    cur = MagicMock()
    monkeypatch.setattr(autotest, "get_current_test", lambda: cur)

    answers = iter([0, 0, 1])
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: next(answers))
    assert testapi.check_shutdown()
    assert sleeps == [1, 1]

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: 1)
    testapi.assert_shutdown()
    assert cur.take_screenshot.call_args.args == ("ok",)

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: 0)
    assert not testapi.check_shutdown(timeout=0)
    with pytest.raises(RuntimeError, match="Machine didn't shut down!"):
        testapi.assert_shutdown(timeout=0)
    assert cur.take_screenshot.call_args.args == ("fail",)

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: -1)
    sleeps.clear()
    assert testapi.check_shutdown(timeout=0)
    assert sleeps == [0]

    monkeypatch.setattr(autotest, "get_current_test", lambda: None)
    testapi.assert_shutdown()

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: 0)
    assert not testapi.check_shutdown(timeout=0)
    with pytest.raises(RuntimeError, match="Machine didn't shut down!"):
        testapi.assert_shutdown(timeout=0)


def test_vm_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, Any]] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: calls.append((cmd, payload)))
    testapi.power("reset")
    assert calls[-1] == ("backend_power", {"action": "reset"})
    for function, command in (
        (testapi.eject_cd, "backend_eject_cd"),
        (testapi.disconnect_usb, "backend_disconnect_usb"),
        (testapi.switch_network, "backend_switch_network"),
        (testapi.save_memory_dump, "backend_save_memory_dump"),
        (testapi.freeze_vm, "backend_freeze_vm"),
        (testapi.resume_vm, "backend_resume_vm"),
        (testapi.save_storage, "backend_save_storage"),
    ):
        function()
        assert calls[-1][0] == command
