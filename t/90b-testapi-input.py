# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, log, testapi, vars


@pytest.fixture(autouse=True)
def _default_query(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})


def test_input_payloads_and_secret_masking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, Any]] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: calls.append((cmd, payload)))
    log_path = tmp_path / "autoinst-log.txt"
    monkeypatch.setattr(log.logger, "path", log_path)
    current = MagicMock()
    current.script = "tests/typing.pm"
    current.category = "tests"
    current.name = "typing"
    current.test_count = 3
    monkeypatch.setattr(autotest, "current_test", current)

    testapi.send_key("ret", do_wait=True, max_interval=100)
    assert calls[-1][0] == "backend_send_key"
    assert calls[-1][1] == {"key": "ret", "do_wait": 1, "max_interval": 100}

    testapi.send_key("ret", max_interval=10)
    assert calls[-1][1] == {"key": "ret", "do_wait": 1, "max_interval": 10}
    testapi.send_key("spc")
    assert calls[-1][1] == {"key": "spc", "do_wait": 1}

    testapi.type_string("hello", max_interval=50)
    assert calls[-1] == ("backend_type_string", {"text": "hello", "max_interval": 50})

    testapi.type_string("", terminate_with="ETX")
    assert calls[-1] == ("backend_type_string", {"text": "", "max_interval": 250, "terminate_with": "ETX"})

    testapi.enter_cmd("ls")
    assert calls[-1] == ("backend_type_string", {"text": "ls\n", "max_interval": 250})

    testapi.type_password("topsecret")
    assert calls[-1] == ("backend_type_string", {"text": "topsecret", "max_interval": 100})
    logged = log_path.read_text(encoding="utf-8")
    assert "topsecret" not in logged
    assert "[masked]" in logged
    assert "[step:" in logged
    assert "<<<" in logged

    testapi.hold_key("ctrl")
    testapi.release_key("ctrl")
    assert calls[-1][0] == "backend_release_key"

    assert not testapi.is_serial_terminal()
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {"yesorno": 1})
    assert testapi.is_serial_terminal()
    monkeypatch.setattr(autotest, "query_isotovideo", MagicMock(side_effect=RuntimeError("err")))
    assert not testapi.is_serial_terminal()


def test_serial_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    cur = MagicMock()
    monkeypatch.setattr(autotest, "get_current_test", lambda: cur)

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {"matched": 1, "string": "OK:0:"})
    assert testapi.wait_serial("OK:(.*):") == "OK:0:"
    assert cur.record_serialresult.called

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {"matched": 0})
    assert testapi.wait_serial("FAIL") is None

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {"matched": 1, "string": "out"})
    monkeypatch.setattr(autotest, "get_current_test", lambda: None)
    assert testapi.wait_serial("out", no_regex=1, quiet=1, record_output=1, buffer_size=10) == "out"


def test_serial_wait_normalises_crlf(monkeypatch: pytest.MonkeyPatch) -> None:
    cur = MagicMock()
    monkeypatch.setattr(autotest, "get_current_test", lambda: cur)
    monkeypatch.setattr(
        autotest,
        "query_isotovideo",
        lambda *args, **kwargs: {"matched": 1, "string": "line one\r\nline two\r\n"},
    )

    assert testapi.wait_serial("line two") == "line one\nline two\n"
    assert cur.record_serialresult.call_args.args[2] == "line one\nline two\n"


def test_serial_wait_positional_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, Any]] = []
    monkeypatch.setattr(
        autotest,
        "query_isotovideo",
        lambda cmd, payload=None: calls.append((cmd, payload)) or {"matched": 1, "string": "ok"},
    )
    monkeypatch.setattr(autotest, "get_current_test", lambda: None)

    assert testapi.wait_serial("prompt", 240) == "ok"
    assert calls[-1] == ("backend_wait_serial", {"regexp": "prompt", "timeout": 240})

    testapi.wait_serial("prompt", None, 0, no_regex=1)
    assert calls[-1][1] == {"regexp": "prompt", "timeout": 90, "no_regex": 1}


def test_audio(monkeypatch: pytest.MonkeyPatch) -> None:
    cur = MagicMock()
    cur.capture_filename.return_value = "audio.wav"
    cur.stop_audiocapture.return_value = {"audio": "audio.wav"}
    monkeypatch.setattr(autotest, "get_current_test", lambda: cur)

    testapi.start_audiocapture()
    testapi.assert_recorded_sound("sound_needle")
    testapi.check_recorded_sound("sound_needle")

    monkeypatch.setattr(autotest, "get_current_test", lambda: None)
    assert testapi.check_recorded_sound("sound_needle") is None
    testapi.start_audiocapture()
    testapi.assert_recorded_sound("sound")
