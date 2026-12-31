# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, testapi, testapi_upload, vars


@pytest.fixture(autouse=True)
def _default_query(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})


def test_upload_logs_and_assets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cur = MagicMock()
    cur.name = "tests-upload"
    monkeypatch.setattr(autotest, "get_current_test", lambda: cur)
    recorded: list[tuple[Any, Any]] = []
    monkeypatch.setattr(testapi_upload, "record_info", lambda *args, **kwargs: recorded.append(args))
    commands: list[tuple[Any, Any]] = []
    monkeypatch.setattr(testapi_upload, "script_run", lambda cmd, *args, **kwargs: commands.append((cmd, args)) or 0)
    monkeypatch.setattr(
        testapi_upload, "assert_script_run", lambda cmd, *args, **kwargs: commands.append((cmd, args))
    ) or 0
    typed: list[str] = []
    monkeypatch.setattr(testapi_upload, "type_string", lambda text, **kwargs: typed.append(text))

    log_file = str(tmp_path / "my.log")
    asset_file = str(tmp_path / "image.qcow2")
    assert testapi.upload_logs(log_file) == "tests-upload-my.log"
    assert commands[-1][0] == (
        f"curl --form upload=@{log_file} --form upname=tests-upload-my.log http://localhost:15223//uploadlog/my.log"
    )

    testapi.upload_logs(log_file, log_name="custom.log", failok=1, timeout=20)
    assert "--max-time 20" in commands[-1][0]
    assert commands[-1][1] == (30,)

    vars.set_var("UPLOAD_METER", 1)
    testapi.set_serialdev("ttyS0")
    testapi.upload_logs(log_file)
    assert "-o /dev/ttyS0 " in commands[-1][0]
    vars.set_var("UPLOAD_METER", None)

    commands.clear()
    assert testapi.upload_asset(asset_file) is None
    assert "--form target=assets_public" not in commands[-1][0]
    testapi.upload_asset(asset_file, public=1)
    assert "--form target=assets_public" in commands[-1][0]
    testapi.upload_asset(asset_file, public=1, nocheck=1)
    assert "/upload_asset/image.qcow2" in typed[-1]

    vars.set_var("OFFLINE_SUT", 1)
    assert testapi.upload_logs(log_file) is None
    assert testapi.upload_asset(asset_file) is None
    assert len(recorded) == 2
    vars.set_var("OFFLINE_SUT", None)


def test_parse_extra_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cur = MagicMock()
    monkeypatch.setattr(autotest, "get_current_test", lambda: cur)
    monkeypatch.setattr(testapi_upload, "upload_logs", lambda path, **kwargs: "tests-junit.xml")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ulogs").mkdir()
    (tmp_path / "ulogs" / "tests-junit.xml").write_text(
        """<?xml version="1.0"?>
        <testsuites>
          <testsuite name="suite">
            <testcase classname="t/first.pm" name="first" time="1.5"/>
            <testcase classname="t/second.pm" name="second">
              <failure message="boom"/>
            </testcase>
            <testcase classname="t/third.pm" name="third">
              <skipped/>
            </testcase>
          </testsuite>
        </testsuites>
        """,
        encoding="utf-8",
    )

    testapi.parse_junit_log("junit.xml")
    registered = cur.register_extra_test_results.call_args.args[0]
    assert [(entry["name"], entry["result"]) for entry in registered] == [
        ("first", "ok"),
        ("second", "fail"),
        ("third", "skipped"),
    ]
    assert registered[0]["script"] == "t/first.pm"
    assert registered[0]["run_time"] == "1.5"

    with pytest.raises(RuntimeError, match="unsupported log format LTP"):
        testapi.parse_extra_log("LTP", "ltp.log")

    (tmp_path / "broken.xml").write_text("<testsuite>", encoding="utf-8")
    (tmp_path / "ulogs" / "tests-junit.xml").unlink()
    monkeypatch.setattr(testapi_upload, "upload_logs", lambda path, **kwargs: "broken.xml")
    (tmp_path / "ulogs" / "broken.xml").write_text("<testsuite>", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Could not parse"):
        testapi.parse_junit_log("broken.xml")

    monkeypatch.setattr(testapi_upload, "upload_logs", lambda path, **kwargs: None)
    assert testapi.parse_junit_log("offline.xml") is None


def test_parse_junit_without_current_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(autotest, "get_current_test", lambda: None)
    monkeypatch.setattr(testapi_upload, "upload_logs", lambda path, **kwargs: "results.xml")
    (tmp_path / "ulogs").mkdir(exist_ok=True)
    (tmp_path / "ulogs" / "results.xml").write_text(
        '<?xml version="1.0"?><testsuite><testcase classname="t/x.pm" name="x"/></testsuite>',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    testapi.parse_junit_log("results.xml")
