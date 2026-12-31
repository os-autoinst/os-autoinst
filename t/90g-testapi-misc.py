# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, testapi, vars


@pytest.fixture(autouse=True)
def _reset_misc_state(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})
    yield
    vars.clear_vars()


def test_consoles(monkeypatch: pytest.MonkeyPatch) -> None:
    testapi.select_console("sut")
    assert testapi.current_console() == "sut"
    assert testapi.console() is None
    console = autotest.get_distri().add_console("sut", "tty-console")
    assert autotest.get_distri().get_console("sut") is console
    testapi.reset_consoles()

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {"error": "no such console"})
    with pytest.raises(RuntimeError, match="no such console"):
        testapi.select_console("missing")


def test_records(monkeypatch: pytest.MonkeyPatch) -> None:
    cur = MagicMock()
    monkeypatch.setattr(autotest, "get_current_test", lambda: cur)

    testapi.record_soft_failure("soft reason")
    testapi.force_soft_failure("forced reason")
    assert cur.record_soft_failure_result.call_count == 2
    testapi.record_info("Info Title", "info body")
    assert cur.record_resultfile.call_args.args == ("Info Title", "info body")
    assert cur.record_resultfile.call_args.kwargs == {"result": "ok", "resultname": None}

    testapi.record_info("Legacy", "legacy body", "result", "fail")
    assert cur.record_resultfile.call_args.args == ("Legacy", "legacy body")
    assert cur.record_resultfile.call_args.kwargs == {"result": "fail", "resultname": None}

    testapi.record_info("Pairs", "pair body", [("result", "softfail"), ("resultname", "custom")])
    assert cur.record_resultfile.call_args.kwargs == {"result": "softfail", "resultname": "custom"}

    testapi.record_info("Flat Pairs", "flat body", ["result", "fail", "resultname", "flat"])
    assert cur.record_resultfile.call_args.kwargs == {"result": "fail", "resultname": "flat"}

    testapi.record_info("Hash", "hash body", {"result": "fail", "resultname": "hashname"})
    assert cur.record_resultfile.call_args.kwargs == {"result": "fail", "resultname": "hashname"}

    with pytest.raises(RuntimeError, match="unsupported"):
        testapi.record_info("Bad", "body", result="broken")
    with pytest.raises(TypeError, match="name/value pairs"):
        testapi.record_info("Bad", "body", "result")

    monkeypatch.setattr(autotest, "get_current_test", lambda: None)
    testapi.record_soft_failure("no current test")
    testapi.force_soft_failure("no current test")
    testapi.record_info("No current test")


def test_distribution_delegations(monkeypatch: pytest.MonkeyPatch) -> None:
    d = MagicMock(_mock_unsafe=True)
    d.script_run.return_value = 0
    d.assert_script_run.return_value = 0
    d.script_sudo.return_value = 0
    d.assert_script_sudo.return_value = 0
    d.background_script_run.return_value = "100"
    d.script_output.return_value = "output"
    d.validate_script_output.return_value = "output"
    monkeypatch.setattr(autotest, "get_distri", lambda: d)

    assert testapi.script_run("ls") == 0
    assert testapi.assert_script_run("ls") == 0
    assert testapi.script_sudo("ls") == 0
    assert testapi.assert_script_sudo("ls") == 0
    assert testapi.background_script_run("ls") == "100"
    assert testapi.script_output("ls") == "output"
    assert testapi.validate_script_output("ls", lambda s: True) == "output"

    testapi.become_root()
    testapi.become_user("user")
    testapi.x11_start_program("app")
    testapi.ensure_installed("pkg")


def test_test_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vars.set_var("RESULT_DIR", str(tmp_path / "testresults"))
    with monkeypatch.context() as patch:
        patch.chdir(tmp_path)
        assert Path(testapi.save_tmp_file("sample.txt", "content")).is_file()

    vars.set_var("CASEDIR", str(tmp_path))
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "data.txt").write_text("casedir data", encoding="utf-8")
    assert testapi.get_test_data("data.txt") == "casedir data"

    (tmp_path / "data" / "data.txt").unlink()
    assert "area" in testapi.get_test_data("bootmenu.ref.json")
