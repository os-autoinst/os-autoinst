# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, unused-method-argument, unused-lambda-argument, builtin-import-shadowing, magic-value-comparison]

from __future__ import annotations

import types
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, distribution, lua_host, perl_host, testapi_console, testapi_input, testapi_vars, vars


def test_lua_host_perl_helpers(monkeypatch, tmp_path):
    monkeypatch.setattr(lua_host.subprocess, "run", lambda *_args, **_kwargs: types.SimpleNamespace(stdout="names"))
    host = lua_host.LuaHost(tmp_path)
    assert host._dispatch_call("__perl_names", ["testapi"]) == "names"
    assert host._dispatch_call("__perl_call", ["module", "func", 1]) == "names"
    assert host._dispatch_call("missing", []) is None


def test_perl_host_json_and_dispatch(monkeypatch):
    assert perl_host._json_safe([1, {"a": object()}]) == [1, {"a": None}]
    assert perl_host._json_safe(object()) is None
    fake = MagicMock()
    fake.add_console.return_value = None
    monkeypatch.setattr(autotest, "get_distri", lambda: fake)
    host = perl_host.PerlHost()
    assert host._dispatch_call("distribution", "add_console", [1], {}) is None
    fake.add_console.side_effect = RuntimeError("Can't locate consoles/foo")
    assert host._dispatch_call("distribution", "add_console", [1], {}) is None
    fake.add_console.side_effect = RuntimeError("other")
    with pytest.raises(RuntimeError, match="other"):
        host._dispatch_call("distribution", "add_console", [1], {})
    monkeypatch.setattr(host, "request", lambda _cmd: {"ret": {"flag": 1}})
    assert host.test_flags("x") == {"flag": 1}
    monkeypatch.setattr(host, "request", lambda _cmd: {"ret": 1})
    assert host.is_applicable("x") is True
    monkeypatch.setattr(host, "request", lambda _cmd: {"status": "error", "message": "boom"})
    with pytest.raises(RuntimeError, match="error on x: boom"):
        host.is_applicable("x")
    assert host.test_flags("x") == {}


def test_testapi_input_and_vars(monkeypatch):
    calls = []
    monkeypatch.setattr("os_autoinst.autotest.query_isotovideo", lambda *_args: calls.append(True))
    monkeypatch.setattr("os_autoinst.testapi_screen.wait_screen_change", lambda **_kwargs: calls.append(True))
    monkeypatch.setattr("os_autoinst.testapi_screen.wait_still_screen", lambda *_args, **_kwargs: calls.append(True))
    testapi_input.type_string("secret", wait_screen_change=True, wait_still_screen=1)
    assert len(calls) == 3
    fake = MagicMock()
    monkeypatch.setattr(autotest, "get_distri", lambda: fake)
    testapi_vars.set_distribution({"a": 1})
    assert fake.init.called
    assert testapi_vars.get_distribution() is fake
    vars.set_var("BACKEND", "qemu")
    vars.set_var("QEMU_HOST_IP", "")
    assert testapi_vars.host_ip() == "10.0.2.2"
    assert "?a=1" in testapi_vars.autoinst_url("p", {"a": 1})


def test_select_console_sends_the_distribution_console_config(monkeypatch):
    distri = distribution.Distribution()
    distri.add_console("root-console", "tty-console", {"tty": 3})
    sent = []
    monkeypatch.setattr(autotest, "get_distri", lambda: distri)
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, args: sent.append((cmd, args)) or {"activated": True})
    assert testapi_console.select_console("root-console") == {"activated": True}
    assert sent == [
        (
            "backend_select_console",
            {"testapi_console": "root-console", "console_class": "tty-console", "console_args": {"tty": 3}},
        )
    ]


def test_select_console_keeps_current_console_on_backend_error(monkeypatch):
    distri = distribution.Distribution()
    distri.add_console("sut", "tty-console", {})
    monkeypatch.setattr(autotest, "get_distri", lambda: distri)
    monkeypatch.setattr(testapi_console, "_current_console", "sut")
    monkeypatch.setattr(autotest, "selected_console", "sut")
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, args: {"error": "broken"})
    with pytest.raises(RuntimeError, match="broken"):
        testapi_console.select_console("brokeniucv")
    assert testapi_console.current_console() == "sut"
    assert autotest.selected_console == "sut"


def _plain_object():
    return object()


def test_perl_host_non_callable_distribution_method(monkeypatch):
    monkeypatch.setattr(autotest, "get_distri", _plain_object)
    host = perl_host.PerlHost()
    with pytest.raises(RuntimeError, match="Undefined subroutine"):
        host._dispatch_call("distribution", "missing", [], {})


def test_testapi_input_wait_branches(monkeypatch):
    calls = []
    monkeypatch.setattr("os_autoinst.autotest.query_isotovideo", lambda *_args: None)
    monkeypatch.setattr("os_autoinst.testapi_screen.wait_screen_change", lambda **_kwargs: calls.append("change"))
    monkeypatch.setattr("os_autoinst.testapi_screen.wait_still_screen", lambda *_args, **_kwargs: calls.append("still"))
    testapi_input.type_string("x", wait_screen_change=True)
    testapi_input.type_string("x", wait_still_screen=1)
    assert calls == ["change", "still"]


def test_testapi_vars_set_distribution_without_dict(monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr(autotest, "get_distri", lambda: fake)
    testapi_vars.set_distribution(None)
    assert not fake.init.called
