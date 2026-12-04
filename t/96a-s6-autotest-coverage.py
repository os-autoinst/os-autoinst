# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, unused-method-argument, unused-lambda-argument, builtin-import-shadowing, magic-value-comparison]

from __future__ import annotations

import json
import socket
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, basetest, lua_host, vars


def test_basetest_records_serial_result(monkeypatch):
    test = basetest.BaseTest("serial")
    screenshots = []
    results = []
    monkeypatch.setattr("os_autoinst.testapi.is_serial_terminal", lambda: False)
    monkeypatch.setattr(test, "take_screenshot", lambda: screenshots.append(True))
    monkeypatch.setattr(test, "record_resultfile", lambda *args, **kwargs: results.append((args, kwargs)))
    test.record_serialresult("pattern", "ok", "output")
    assert screenshots == [True]
    assert results[0][1]["result"] == "ok"


def test_basetest_serial_terminal_path(monkeypatch):
    test = basetest.BaseTest("serial")
    results = []
    monkeypatch.setattr("os_autoinst.testapi.is_serial_terminal", lambda: True)
    monkeypatch.setattr(test, "take_screenshot", lambda: results.append("shot"))
    monkeypatch.setattr(test, "record_resultfile", lambda *args, **kwargs: results.append("result"))
    test.record_serialresult("pattern", "ok")
    assert results == ["result"]


def test_autotest_perl_and_lua_proxies(monkeypatch):
    host = MagicMock()
    host.test_flags.return_value = {"fatal": 1}
    host.is_applicable.return_value = True
    host.run_module.return_value = {"status": "ok"}
    host.post_fail_hook.return_value = {}
    monkeypatch.setattr(autotest, "_perl_host", host)
    proxy = autotest._perl_test_proxy("tests")
    proxy.class_name = "boot"
    proxy.script = "tests/boot.pm"
    assert proxy.test_flags() == {"fatal": 1}
    assert proxy.is_applicable() is True
    proxy.run()
    host.run_module.return_value = {"status": "error", "message": "module failed"}
    with pytest.raises(RuntimeError, match="module failed"):
        proxy.run()
    assert proxy.post_fail_hook() == 1

    class FakeLua:
        def __init__(self, _casedir):
            pass

        def run_script(self, _path):
            return {"status": "ok"}

    monkeypatch.setattr(lua_host, "LuaHost", FakeLua)
    lua_proxy = autotest._lua_test(Path("test.lua"), "tests")
    lua_proxy.run()

    class FailingLua(FakeLua):
        def run_script(self, _path):
            return {"status": "error", "stdout": "lua failed"}

    monkeypatch.setattr(lua_host, "LuaHost", FailingLua)
    with pytest.raises(RuntimeError, match="lua failed"):
        autotest._lua_test(Path("test.lua"), "tests").run()


def test_autotest_python_module_loading(tmp_path):
    script = tmp_path / "sample.py"
    script.write_text(
        "class sample:\n    def __init__(self, category=None):\n        self.category = category\n", encoding="utf-8"
    )
    loaded = autotest._python_test(script, "sample", "tests", "sample.py")
    assert loaded.category == "tests"
    module = types.SimpleNamespace(
        run=lambda self: None,
        test_flags=lambda self: {"fatal": 1},
        post_fail_hook=lambda self: 2,
    )
    wrapped = autotest._python_module_test(module, "tests")
    wrapped.run()
    assert wrapped.test_flags() == {"fatal": 1}
    assert wrapped.post_fail_hook() == 2
    module_no_hooks = types.SimpleNamespace(run=lambda self: None)
    wrapped = autotest._python_module_test(module_no_hooks, "tests")
    assert wrapped.test_flags() == {}
    assert wrapped.post_fail_hook() == 1


def test_autotest_schedule_and_run_all(monkeypatch, tmp_path):
    monkeypatch.setattr(autotest, "testorder", [])
    vars.set_var("CASEDIR", str(tmp_path))
    monkeypatch.setattr(autotest, "_perl_host", object())
    called = []
    monkeypatch.setattr("os_autoinst.isotovideo.utils.load_test_schedule", lambda: called.append(True))
    autotest._load_schedule_for_autotest()
    assert called == [True]
    monkeypatch.setattr(autotest, "_load_schedule_for_autotest", lambda: None)
    monkeypatch.setattr(autotest, "runalltests", lambda: 1)
    sent = []
    monkeypatch.setattr(autotest, "isotovideo", object())
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, args: sent.append((cmd, args)))
    autotest.run_all()
    assert sent == [("tests_done", {"died": 0, "completed": 1})]
    monkeypatch.setattr(autotest, "runalltests", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    autotest.run_all()
    assert sent[-1] == ("tests_done", {"died": 1, "completed": 0})


def test_autotest_process_and_child(monkeypatch, tmp_path):
    fake = MagicMock()
    fake.poll.return_value = None
    fake.pid = 12
    process = autotest.AutotestProcess(fake)
    assert process.is_running()
    process.stop()
    fake.terminate.assert_called_once()
    fake2 = MagicMock()
    fake2.poll.return_value = 1
    autotest.AutotestProcess(fake2).stop()
    fake3 = MagicMock()
    fake3.poll.return_value = None
    fake3.wait.side_effect = [autotest.subprocess.TimeoutExpired("x", 1), 0]
    autotest.AutotestProcess(fake3).stop()
    fake3.kill.assert_called_once()
    monkeypatch.setattr(autotest, "_perl_host", None)
    fake_host = MagicMock()
    monkeypatch.setattr("os_autoinst.perl_host.PerlHost", lambda **_kwargs: fake_host)
    assert autotest._ensure_perl_host() is fake_host
    monkeypatch.setattr(autotest, "_ensure_perl_host", lambda: fake_host)
    assert autotest.load_main("main.pm") == fake_host.load_main.return_value
    monkeypatch.setattr(autotest.subprocess, "Popen", lambda *_args, **_kwargs: fake)
    proc, parent = autotest.start_process()
    assert proc.pid == 12
    parent.close()
    vars_path = tmp_path / "vars.json"
    vars_path.write_text(json.dumps({"CASEDIR": str(tmp_path)}), encoding="utf-8")
    parent, child = socket.socketpair()
    monkeypatch.setenv("OS_AUTOINST_AUTOTEST_FD", str(child.fileno()))
    monkeypatch.setenv("OS_AUTOINST_WORKDIR", str(tmp_path))
    monkeypatch.setattr(autotest, "run_all", lambda: None)
    monkeypatch.setattr("os_autoinst.testapi.init", lambda: None)
    parent.sendall(b"GO\n")
    assert autotest._child_main() == 0
    parent.close()


def test_autotest_loadtest_pm_lua_and_python_fallback(monkeypatch, tmp_path):
    autotest.testorder.clear()
    autotest.tests.clear()
    autotest.scheduled_basenames.clear()
    autotest.tests_running = False
    (tmp_path / "tests").mkdir()
    pm = tmp_path / "tests" / "sample.pm"
    pm.write_text("1;\n", encoding="utf-8")
    lua = tmp_path / "tests" / "samplelua.lua"
    lua.write_text("", encoding="utf-8")
    py = tmp_path / "tests" / "plain.py"
    py.write_text("def run(self):\n    pass\n", encoding="utf-8")
    vars.set_var("CASEDIR", str(tmp_path))
    host = MagicMock()
    host.load_module.return_value = {"status": "ok"}
    host.test_flags.return_value = {}
    host.is_applicable.return_value = True
    monkeypatch.setattr(autotest, "_perl_host", host)
    assert autotest.loadtest("tests/sample.pm") is not None
    broken = tmp_path / "tests" / "broken.pm"
    broken.write_text("1;\n", encoding="utf-8")
    host.load_module.return_value = {"status": "error", "message": "compile failed"}
    with pytest.raises(RuntimeError, match=r"error on tests/broken\.pm: compile failed"):
        autotest.loadtest("tests/broken.pm")
    assert "broken" not in autotest.scheduled_basenames
    monkeypatch.setattr(autotest, "_perl_host", None)
    assert autotest.loadtest("tests/samplelua.lua") is not None
    assert autotest._python_test(py, "plain", "tests", "tests/plain.py") is not None
    monkeypatch.setattr("importlib.util.spec_from_file_location", lambda *_args: None)
    with pytest.raises(ImportError, match="Unable to load"):
        autotest._load_python_file(py, "plain")
    monkeypatch.undo()
    autotest._load_python_file(py, "plain")
    autotest._load_python_file(py, "plain")


def test_autotest_child_main_empty_socket(monkeypatch):
    parent, child = socket.socketpair()
    monkeypatch.setenv("OS_AUTOINST_AUTOTEST_FD", str(child.fileno()))
    parent.close()
    assert autotest._child_main() == 0


def test_close_perl_host_handles_a_missing_host(monkeypatch):
    host = MagicMock()
    monkeypatch.setattr(autotest, "_perl_host", host)
    autotest.close_perl_host()
    host.close.assert_called_once()
    assert autotest._perl_host is None
    autotest.close_perl_host()
    assert autotest._perl_host is None
