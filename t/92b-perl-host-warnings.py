# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[undocumented-public-function]

from pathlib import Path

import pytest

from os_autoinst import perl_host


def test_experimental_warning_is_logged_not_fatal(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PERL5OPT", "-Mwarnings=FATAL,experimental")
    casedir = Path(perl_host.__file__).resolve().parents[1] / "t/data/tests"
    host = perl_host.PerlHost(casedir=casedir)
    host.start()
    try:
        assert host.load_module("tests/experimental_signature_module.pm")["status"] == "ok"
    finally:
        host.close()
    assert "Implicit use of @_ in shift with signatured subroutine is experimental" in capfd.readouterr().err


def test_compile_error_names_the_module_and_line(tmp_path: Path) -> None:
    fixtures = Path(perl_host.__file__).resolve().parents[1] / "t/data/tests/tests"
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "syntax_error_module.pm").write_text(
        (fixtures / "syntax_error_module.pm.invalid").read_text(encoding="utf-8"), encoding="utf-8"
    )
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        reply = host.load_module("tests/syntax_error_module.pm")
    finally:
        host.close()
    assert reply["status"] == "error"
    message = str(reply["message"])
    assert "Failed to load tests/syntax_error_module.pm" in message
    assert "syntax_error_module.pm line" in message
