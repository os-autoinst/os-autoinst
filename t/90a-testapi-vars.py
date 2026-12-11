# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, log, testapi, testapi_vars, vars


@pytest.fixture(autouse=True)
def _reset_vars_state(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    testapi_vars._stash.clear()
    testapi_vars._username = None
    testapi_vars._password = None
    testapi_vars._serialdev = None
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})


def test_credentials_default_to_undef() -> None:
    assert testapi.get_username() is None
    assert testapi.get_password() is None
    testapi.set_realname("Custom Name")
    assert testapi.get_realname() == "Custom Name"
    testapi.set_username("custom_user")
    assert testapi.get_username() == "custom_user"
    testapi.set_password("custom_pass")
    assert testapi.get_password() == "custom_pass"


def test_serialdev_matches_perl_branches() -> None:
    assert testapi.get_serialdev() is None
    testapi.init()
    assert testapi.get_serialdev() == "ttyS0"

    vars.set_var("SERIALDEV", "ttyUSB0")
    testapi.init()
    assert testapi.get_serialdev() == "ttyUSB0"

    vars.set_var("OFW", 1)
    testapi.init()
    assert testapi.get_serialdev() == "hvc0"

    vars.set_var("OFW", 0)
    vars.set_var("BACKEND", "pvm_hmc")
    testapi.init()
    assert testapi.get_serialdev() == "hvc0"

    vars.set_var("BACKEND", "qemu")
    vars.set_var("ARCH", "s390x")
    testapi.init()
    assert testapi.get_serialdev() == "ttysclp0"

    vars.set_var("ARCH", "x86_64")
    testapi.init()
    assert testapi.get_serialdev() == "ttyUSB0"

    testapi.set_serialdev("ttyS1")
    assert testapi.get_serialdev() == "ttyS1"


def test_variables_and_stash() -> None:
    vars.set_var("FOO", "bar")
    assert testapi.get_var("FOO") == "bar"
    assert testapi.get_required_var("FOO") == "bar"
    with pytest.raises(RuntimeError, match="Variable UNSET is required"):
        testapi.get_required_var("UNSET")

    assert testapi.check_var("FOO", "bar")
    assert not testapi.check_var("FOO", "baz")
    assert not testapi.check_var("UNSET", "bar")

    testapi.set_var("NEW", "1", reload_needles=True)
    assert testapi.get_var("NEW") == "1"

    vars.set_var("LIST", "a, b; c")
    assert testapi.get_var_array("LIST") == ["a", " b", " c"]
    assert testapi.check_var_array("LIST", " b")
    assert not testapi.check_var_array("LIST", "z")
    assert testapi.get_var_array("NONEXIST") == []
    assert testapi.get_var_array("NONEXIST", "d, e") == ["d", " e"]
    vars.set_var("EMPTY", "")
    assert testapi.get_var_array("EMPTY", "f") == ["f"]
    vars.set_var("TRIM", "a,")
    assert testapi.get_var_array("TRIM") == ["a"]

    assert "http://" in testapi.autoinst_url("path/to/asset")

    testapi.stash("key1", "val1")
    assert testapi.stash("key1") == "val1"
    assert testapi.debug_stash() == {"key1": "val1"}
    assert testapi.stash() == {"key1": "val1"}
    assert testapi.delete_stash("key1") == "val1"
    assert testapi.delete_stash("key1") is None


def test_data_url_maps_repository_and_other_assets() -> None:
    vars.set_var("WORKER_HOSTNAME", "worker")
    vars.set_var("JOBTOKEN", "token")
    vars.set_var("REPO_0", "openSUSE-repo")
    vars.set_var("ASSET_0", "disk.qcow2")

    assert testapi.data_url("sample") == "http://worker:15223/token/data/sample"
    assert testapi.data_url("REPO_0") == "http://worker:15223/token/assets/repo/openSUSE-repo"
    assert testapi.data_url("ASSET_0") == "http://worker:15223/token/assets/other/disk.qcow2"


def test_hashed_string_matches_perl() -> None:
    assert testapi.hashed_string("test") == "CY9rz"
    assert testapi.hashed_string("test", 8) == "CY9rzUYh"
    assert len(testapi.hashed_string("anything")) == 5
    assert all(char not in "+/" for char in testapi.hashed_string("anything"))


def test_stash_and_diag() -> None:
    testapi.set_var("KEY", "val", reload_needles=False)
    assert testapi.get_var("KEY") == "val"
    testapi.diag("log message")
    assert testapi.query_isotovideo("echo") == {}


def test_log_call_shapes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log_path = tmp_path / "log.txt"
    monkeypatch.setattr(log.logger, "path", log_path)
    current = MagicMock()
    current.script = "tests/x.pm"
    current.category = None
    current.name = None
    current.test_count = None
    monkeypatch.setattr(autotest, "current_test", current)
    vars.set_var("CASEDIR", str(Path(__file__).resolve().parents[1]))

    log.log_call("single", fname="testapi::single")
    log.log_call("key", "value", "odd", fname="testapi::pair")
    log.log_call("secret", masked=["secret"], fname="testapi::masked")
    log.log_call("number", 1, masked=[1], fname="testapi::number")

    logged = log_path.read_text(encoding="utf-8")
    assert "[step:-,-,1]" in logged
    assert "<<< testapi::single('single')" in logged
    assert "secret" not in logged.replace("testapi::masked", "")
    assert "[masked]" in logged
    assert "<<< testapi::pair(" in logged
