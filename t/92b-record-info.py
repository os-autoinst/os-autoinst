# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

import textwrap
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, perl_host

RECORDS_PM = textwrap.dedent(
    """
    package records;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        testapi::record_info('isosize', 'check if actual iso size 421527552 fits 737280000: ok', 'result', 'ok');
        testapi::record_info('named', 'detail', result => 'softfail', resultname => 'custom');
        testapi::record_info('minimalx', 1);
        testapi::record_info('empty');
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_record_info_distro_shapes_reach_the_python_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "records.pm").write_text(RECORDS_PM, encoding="utf-8")
    current = MagicMock()
    monkeypatch.setattr(autotest, "get_current_test", lambda: current)

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.run_module("records", None, "tests/records.pm")["status"] == "ok"
    finally:
        host.close()

    calls = current.record_resultfile.call_args_list
    assert calls[0].args == ("isosize", "check if actual iso size 421527552 fits 737280000: ok")
    assert calls[0].kwargs == {"result": "ok", "resultname": None}
    assert calls[1].args == ("named", "detail")
    assert calls[1].kwargs == {"result": "softfail", "resultname": "custom"}
    assert calls[2].args == ("minimalx", "1")
    assert calls[2].kwargs == {"result": "ok", "resultname": None}
    assert calls[3].args == ("empty", "")
    assert calls[3].kwargs == {"result": "ok", "resultname": None}
