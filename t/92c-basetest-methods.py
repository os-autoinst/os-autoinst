# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

import textwrap
from pathlib import Path

import pytest

from os_autoinst import autotest, basetest, perl_forwarders, perl_host, vars

ISOSIZE_PM = textwrap.dedent(
    """
    package isosize;
    use Mojo::Base 'basetest', -signatures;
    use testapi;

    sub run ($self) {
        my $size = 421527552;
        my $max = 737280000;
        my $result = $size > $max ? 'fail' : 'ok';
        record_info('isosize', "check if actual iso size $size fits $max: $result", result => $result);
        $self->record_resultfile('detail', 'body', result => 'softfail', resultname => 'custom');
        $self->record_testresult('softfail', force_status => 1);
        $self->write_resultfile('extra.txt', 'written');
        die 'next_resultname did not use the active module'
          unless $self->next_resultname('txt') =~ /\\Aisosize-\\d+\\.txt\\z/;
        die 'details did not reach the active module' unless ref $self->details eq 'ARRAY';
        die 'total_result_count did not reach the active module' unless $self->total_result_count > 0;
        die 'execution_time is not numeric' unless $self->execution_time(time) >= 0;
        $self->result($result);
        return $self->result;
    }
    1;
    """
).lstrip()


@pytest.fixture(autouse=True)
def _isolated_result_dir(tmp_path: Path):
    saved = dict(vars.to_dict())
    vars.clear_vars()
    vars.set_var("RESULT_DIR", str(tmp_path / "testresults"))
    yield
    vars.clear_vars()
    for key, value in saved.items():
        vars.set_var(key, value)


def test_isosize_call_shape_reaches_the_active_python_test(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "isosize.pm").write_text(ISOSIZE_PM, encoding="utf-8")
    current = basetest.BaseTest("installation")
    current.name = "isosize"
    current.script = "tests/isosize.pm"
    monkeypatch.setattr(autotest, "get_current_test", lambda: current)

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        response = host.run_module("isosize", None, "tests/isosize.pm")
    finally:
        host.close()

    assert response["status"] == "ok", response.get("message")
    assert current.result_value == "ok"
    assert current.test_count > 0
    assert any(detail.get("title") == "isosize" for detail in current.details)
    assert (tmp_path / "testresults" / "extra.txt").read_text(encoding="utf-8") == "written"


def test_forwarder_exposes_every_basetest_method_without_lifecycle_recursion() -> None:
    source = perl_forwarders.render("basetest")
    for name in perl_forwarders.BASETEST_METHODS:
        assert f"sub {name} ($self, @args)" in source
    for name in ("run", "runtest", "test_flags", "is_applicable", "post_fail_hook"):
        assert f"sub {name} ($self, @args)" not in source
