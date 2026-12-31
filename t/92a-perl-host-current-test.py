# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument]

import textwrap
from pathlib import Path

import pytest

from os_autoinst import autotest, perl_host

CURRENT_TEST_PM = textwrap.dedent(
    """
    package current_test_module;
    use Mojo::Base 'basetest', -signatures;
    use testapi;
    sub run ($self, $run_args = undef) {
        my $current = $autotest::current_test;
        die 'current_test is not the blessed test object' unless ref $current eq __PACKAGE__;
        die 'current_test name missing' unless ($current->{name} // '') eq 'current_test_module';
        die 'current_test category missing' unless ($current->{category} // '') eq 'kernel';
        $current->record_resultfile('cmd', 'output', result => 'ok');
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_run_module_sets_the_blessed_perl_current_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "current_test_module.pm").write_text(CURRENT_TEST_PM, encoding="utf-8")
    recorded: list[tuple[tuple[object, ...], dict[str, object]]] = []

    class Current:
        @staticmethod
        def record_resultfile(*args: object, **kwargs: object) -> dict[str, object]:
            recorded.append((args, kwargs))
            return {"result": "ok"}

    monkeypatch.setattr(autotest, "get_current_test", Current)
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        response = host.run_module(
            "current_test_module", None, "tests/current_test_module.pm", category="kernel", name="current_test_module"
        )
        assert response["status"] == "ok", response
        assert recorded == [(("cmd", "output"), {"result": "ok"})]
    finally:
        host.close()
