# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

import json
import textwrap
from pathlib import Path

import pytest

from os_autoinst import perl_host, testapi

VARS_READER_PM = textwrap.dedent(
    """
    package vars_reader;
    use feature 'signatures';
    use bmwqemu;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        return {from_file => $bmwqemu::vars{FROM_VARS_JSON}, from_python => $bmwqemu::vars{FROM_SET_VAR}};
    }
    1;
    """
).lstrip()


def test_host_start_loads_bmwqemu_vars_from_vars_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "vars.json").write_text(json.dumps({"FROM_VARS_JSON": "file_value"}), encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "vars_reader.pm").write_text(VARS_READER_PM, encoding="utf-8")

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        result = host.run_module("vars_reader", None, "tests/vars_reader.pm")
    finally:
        host.close()
    assert result["status"] == "ok", result.get("message")
    assert result["ret"]["from_file"] == "file_value"


def test_run_module_refreshes_bmwqemu_vars_after_python_set_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "vars_reader.pm").write_text(VARS_READER_PM, encoding="utf-8")

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        testapi.set_var("FROM_SET_VAR", "python_value")
        result = host.run_module("vars_reader", None, "tests/vars_reader.pm")
    finally:
        host.close()
    assert result["status"] == "ok", result.get("message")
    assert result["ret"]["from_python"] == "python_value"
