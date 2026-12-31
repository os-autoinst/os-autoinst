# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

import datetime as dt
import os
import re
import sys
import types
from pathlib import Path

import pytest

import os_autoinst
from os_autoinst import autotest, basetest, log, log_call, testapi_records

PERL = "/usr/bin/perl"

PERL_ORACLE = r"""
  use strict;
  use warnings;
use lib ".";
use log;
use Mojo::Log;
$log::logger = Mojo::Log->new(level => 'debug', format => \&log::log_format_callback, path => $ARGV[0]);
log::diag("plain diag");
log::diag("multi\nline\ntext");
log::diag("first arg", "second arg");
log::fctres("result text", "my::func");
log::fctinfo("info text", "my::func");
log::fctwarn("warn text", "my::func");
log::modstate("state", "here");
"""


def _run_perl_to_file(script: str, out_path: Path) -> None:
    pid = os.fork()
    if pid == 0:
        try:
            os.execvp(PERL, [PERL, "-e", script, str(out_path)])  # ruff: ignore[start-process-with-no-shell]
        finally:
            os._exit(127)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0


def _emit_expected_lines() -> None:
    log.diag("plain diag")
    log.diag("multi\nline\ntext")
    log.diag("first arg", "second arg")
    log.fctres("result text", "my::func")
    log.fctinfo("info text", "my::func")
    log.fctwarn("warn text", "my::func")
    log.modstate("state", "here")


def _normalize(text: str) -> str:
    text = re.sub(r"^\[[^\]]+\]", "[TS]", text, flags=re.MULTILINE)
    return re.sub(r"\[pid:\d+\]", "[PID]", text)


@pytest.mark.parametrize(
    ("color_env", "disabled_var"),
    [("colors_on", None), ("colors_off", "ANSI_COLORS_DISABLED"), ("no_color", "NO_COLOR")],
)
def test_golden_lines_match_perl_oracle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    color_env: str,
    disabled_var: str | None,
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("ANSI_COLORS_DISABLED", raising=False)
    if disabled_var is not None:
        monkeypatch.setenv(disabled_var, "1")

    py_log = tmp_path / f"{color_env}_py.log"
    perl_log = tmp_path / f"{color_env}_perl.log"

    monkeypatch.setattr(log, "logger", type(log.logger)(py_log))
    _emit_expected_lines()
    _run_perl_to_file(PERL_ORACLE, perl_log)

    assert _normalize(py_log.read_text(encoding="utf-8")) == _normalize(perl_log.read_text(encoding="utf-8"))
    timestamp = r"\[\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z\] \[debug\] \[pid:\d+\] "
    assert re.match(timestamp, py_log.read_text(encoding="utf-8"))
    assert re.match(timestamp, perl_log.read_text(encoding="utf-8"))
    assert bool("\x1b[" in py_log.read_text(encoding="utf-8")) is (disabled_var is None)


def test_diag_writes_to_stderr_by_default(capsys: pytest.CaptureFixture[str]) -> None:
    log.logger.path = None
    try:
        log.diag("to stderr")
    finally:
        log.logger.path = None
    err = capsys.readouterr().err
    assert "to stderr" in err
    assert re.match(r"^\[\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z\] \[debug\] \[pid:\d+\] ", err)


def test_init_logger_targets_testresults_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(log, "logger", type(log.logger)())
    monkeypatch.setattr(log, "direct_output", False)
    log.init_logger()
    log.fctinfo("routed text", "my::func")
    written = (tmp_path / "testresults" / "autoinst-log.txt").read_text(encoding="utf-8")
    assert "::: my::func: routed text" in written


def test_init_logger_respects_direct_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(log, "logger", type(log.logger)())
    monkeypatch.setattr(log, "direct_output", True)
    log.init_logger()
    assert log.logger.path is None
    assert not (tmp_path / "testresults").exists()


def test_default_fname_uses_caller(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "caller.log"
    monkeypatch.setattr(log, "logger", type(log.logger)(target))
    log.fctinfo("caller text")
    assert re.search(r"::: .+::test_default_fname_uses_caller: caller text", target.read_text(encoding="utf-8"))


def test_diag_requires_input() -> None:
    with pytest.raises(RuntimeError, match="missing input"):
        log.diag()


def test_timestamp_is_utc_with_microseconds_and_z_suffix() -> None:
    match = re.match(r"\[([^\]]+)\]", log.format_line("debug", "plain"))
    assert match
    stamp = match.group(1)

    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z", stamp)
    parsed = dt.datetime.fromisoformat(stamp)
    assert parsed.tzinfo == dt.UTC
    assert parsed.strftime("%Y-%m-%dT%H:%M:%S.%fZ") == stamp


@pytest.mark.parametrize(
    ("module", "expected"),
    [
        ("os_autoinst.testapi", "testapi"),
        ("os_autoinst.testapi_input", "testapi"),
        ("os_autoinst.autotest", "autotest"),
        ("custom.module", "custom.module"),
    ],
)
def test_caller_module_is_shortened_like_perl(module: str, expected: str) -> None:
    assert log._short_module(module) == expected  # ruff: ignore[private-member-access]


def test_call_log_names_the_testapi_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "call.log"
    monkeypatch.setattr(log, "logger", type(log.logger)(target))
    monkeypatch.setattr(autotest, "current_test", None)

    testapi_records.record_soft_failure("flake")

    assert "<<< testapi::record_soft_failure(reason='flake')" in target.read_text(encoding="utf-8")


def test_result_log_names_the_basetest_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "result.log"
    monkeypatch.setattr(log, "logger", type(log.logger)(target))
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *_args, **_kwargs: {})

    basetest.BaseTest("boot").verify_sound_image("missing.png", "boot")

    assert ">>> basetest::verify_sound_image: failed to find boot" in target.read_text(encoding="utf-8")


def test_update_line_number_ignores_missing_autotest_module(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "os_autoinst.autotest", None)
    monkeypatch.delattr(os_autoinst, "autotest", raising=False)
    log_call.update_line_number()


def test_update_line_number_skips_empty_step_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    emitted: list[object] = []
    monkeypatch.setattr(log, "logger", types.SimpleNamespace(emit=lambda *_args: emitted.append(True)))
    monkeypatch.setattr(
        autotest,
        "current_test",
        types.SimpleNamespace(script="sample.pm", category="cat", name="sample", test_count=0),
    )
    token = log_call.set_step_frames([])
    try:
        log_call.update_line_number()
    finally:
        log_call.reset_step_frames(token)
    assert emitted == []
