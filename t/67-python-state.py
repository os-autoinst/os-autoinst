# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

import json
from pathlib import Path

import pytest

from os_autoinst.state import BASE_STATE_FILE, STATUS_FILE, serialize_state


def _records(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_writes_one_json_object(tmp_path: Path) -> None:
    status = tmp_path / "autoinst-status.json"
    serialize_state("backend", "started", path=status)

    assert _records(status) == [{"component": "backend", "msg": "started"}]


def test_writes_legacy_base_state_with_module_record(tmp_path: Path) -> None:
    status = tmp_path / STATUS_FILE
    message = "unable to load main.pm, check the log for the cause (e.g. syntax error)"
    serialize_state("tests", message, path=status)

    base_state = tmp_path / BASE_STATE_FILE
    assert base_state.is_file()
    assert json.loads(base_state.read_text(encoding="utf-8")) == {"component": "tests", "msg": message}
    assert json.loads(status.read_text(encoding="utf-8")) == {"component": "tests", "msg": message}


def test_base_state_omits_the_log_only_error_flag(tmp_path: Path) -> None:
    status = tmp_path / STATUS_FILE
    serialize_state("backend", "unable to stop VM", error=True, path=status)

    assert json.loads(status.read_text(encoding="utf-8")) == {
        "component": "backend",
        "msg": "unable to stop VM",
        "error": True,
    }
    assert json.loads((tmp_path / BASE_STATE_FILE).read_text(encoding="utf-8")) == {
        "component": "backend",
        "msg": "unable to stop VM",
    }


def test_keeps_an_existing_status_file(tmp_path: Path) -> None:
    status = tmp_path / "autoinst-status.json"
    status.write_text('{"status": "running"}\n', encoding="utf-8")
    serialize_state("isotovideo", "received signal SIGTERM", error=True, path=status)

    assert _records(status) == [{"status": "running"}]


def test_default_path_is_in_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    serialize_state("isotovideo", "created")
    assert _records(tmp_path / STATUS_FILE) == [{"component": "isotovideo", "msg": "created"}]


def test_error_record_warns_and_marks_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status = tmp_path / "autoinst-status.json"
    serialize_state("backend", "unable to stop VM", error=True, path=status)
    err = capsys.readouterr().err
    assert "!!! " in err
    assert _records(status) == [{"component": "backend", "msg": "unable to stop VM", "error": True}]


def test_error_without_message_still_marks_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status = tmp_path / "autoinst-status.json"
    serialize_state("backend", error=True, path=status)
    assert len(capsys.readouterr().err) == 0
    assert _records(status) == [{"component": "backend", "error": True}]


def test_remote_termination_message_is_skipped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status = tmp_path / "autoinst-status.json"
    serialize_state("backend", "myjsonrpc: remote end terminated connection, stopping", error=True, path=status)
    assert not status.exists()
    assert "!!! " in capsys.readouterr().err
