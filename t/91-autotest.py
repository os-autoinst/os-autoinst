# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

import socket
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, basetest, distribution, ipc, state, testapi, vars


@pytest.fixture(autouse=True)
def _reset_autotest_state(tmp_path: Path) -> None:
    vars.clear_vars()
    autotest.current_test = None
    autotest.distri = None
    autotest.tests.clear()
    autotest.testorder.clear()
    autotest.scheduled_basenames.clear()
    autotest.selected_console = None
    autotest.last_milestone = None
    autotest.last_milestone_console = None
    autotest.last_milestone_active_consoles.clear()
    autotest.activated_consoles.clear()
    autotest.isotovideo = None
    autotest.tests_running = False
    autotest._failed_command = None
    vars.set_var("RESULT_DIR", str(tmp_path / "testresults"))


def test_current_test_and_distri(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, Any]] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: calls.append((cmd, payload)))

    t = basetest.BaseTest("sample")
    t.name = "sample"
    t.fullname = "cat-sample"
    autotest.set_current_test(t)
    assert autotest.get_current_test() is t
    assert calls[0][0] == "set_current_test"

    autotest.set_current_test(None)
    assert autotest.get_current_test() is None

    # query_isotovideo error ignored
    monkeypatch.setattr(autotest, "query_isotovideo", MagicMock(side_effect=RuntimeError("err")))
    autotest.set_current_test(t)

    assert isinstance(autotest.get_distri(), distribution.Distribution)
    custom_d = distribution.Distribution()
    autotest.set_distri(custom_d)
    assert autotest.get_distri() is custom_d


def test_query_isotovideo_and_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RuntimeError, match="isotovideo is not initialized"):
        autotest.query_isotovideo("test")

    pair = socket.socketpair()
    autotest.isotovideo = pair[0]

    def fake_send(sock: Any, msg: dict[str, object]) -> str:
        return "tok"

    def fake_read(sock: Any, token: str) -> dict[str, object]:
        return {"ret": {"status": "ok"}}

    monkeypatch.setattr(ipc, "send_json", fake_send)
    monkeypatch.setattr(ipc, "read_json", fake_read)

    res = autotest.query_isotovideo("echo", {"key": "val"})
    assert res == {"status": "ok"}

    # pause_on_failure
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: {"paused": True})
    p_res = autotest.pause_on_failure("died reason", command="failing_cmd")
    assert p_res.get("paused")
    assert autotest.pause_on_failure("ignored", command=None) == {}

    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: {"ignore_failure": True})
    assert autotest.pause_on_failure("ignore reason", command="ignore_cmd").get("ignore_failure")

    pair[0].close()
    pair[1].close()


def test_perl_module_load_failure_raises_with_script_name(monkeypatch: pytest.MonkeyPatch) -> None:
    class Host:
        @staticmethod
        def load_module(_script):
            return {"status": "error", "message": "compile failed"}

    monkeypatch.setattr(autotest, "_perl_host", Host())
    with pytest.raises(RuntimeError, match=r"error on tests/broken\.pm: compile failed"):
        autotest._perl_module_test("tests/broken.pm", "category")


def test_host_script_resolves_bare_module_names() -> None:
    assert autotest._host_script("/cases/module1.pm", "/cases") == "module1.pm"
    assert autotest._host_script("/cases/tests/module1.pm", "/cases") == "tests/module1.pm"
    assert autotest._host_script("my_cases/tests/module1.pm", "my_cases") == "tests/module1.pm"
    assert autotest._host_script("tests/module1.pm", "/cases") == "tests/module1.pm"
    assert autotest._host_script("/outside/module1.pm", "/cases") == "/outside/module1.pm"


def test_find_script_and_parse_test_path(tmp_path: Path) -> None:
    # wheels
    wheels_dir = tmp_path / "wheels"
    (wheels_dir / "wheel1" / "tests").mkdir(parents=True)
    (wheels_dir / "wheel1" / "tests" / "wheel_test.pm").write_text("1;", encoding="utf-8")
    vars.set_var("WHEELS_DIR", str(wheels_dir))
    assert vars.get_var("WHEELS_DIR") == str(wheels_dir)
    assert autotest.find_script("wheel_test.pm").is_file()

    # assetdir override
    asset_dir = tmp_path / "assets"
    (asset_dir / "other").mkdir(parents=True)
    (asset_dir / "other" / "override.pm").write_text("1;", encoding="utf-8")
    vars.set_var("ASSETDIR", str(asset_dir))
    assert autotest.find_script("override.pm") == asset_dir / "other" / "override.pm"

    # casedir
    case_dir = tmp_path / "casedir"
    case_dir.mkdir()
    vars.set_var("CASEDIR", str(case_dir))
    assert autotest.find_script("case.pm") == case_dir / "case.pm"


def test_find_script_prefers_pool_asset_and_returns_absolute_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = tmp_path / "pool"
    pool.mkdir()
    (pool / "asset_module.pm").write_text("1;", encoding="utf-8")
    asset_dir = tmp_path / "assets"
    (asset_dir / "other").mkdir(parents=True)
    (asset_dir / "other" / "asset_module.pm").write_text("1;", encoding="utf-8")
    monkeypatch.chdir(pool)
    vars.set_var("WHEELS_DIR", None)
    vars.set_var("ASSETDIR", str(asset_dir))
    vars.set_var("CASEDIR", str(tmp_path / "case"))
    assert autotest.find_script("asset_module.pm") == pool / "asset_module.pm"

    # parse_test_path
    name, cat = autotest.parse_test_path("tests/installation/boot.pm")
    assert name == "boot"
    assert cat == "installation"

    name_hier, cat_hier = autotest.parse_test_path("tests/sub/folder/step.pm")
    assert name_hier == "step"
    assert cat_hier == "sub/folder"

    name_simple, cat_simple = autotest.parse_test_path("cat/mod.pm")
    assert name_simple == "mod" and cat_simple == "cat"

    with pytest.raises(RuntimeError, match="does not match required pattern"):
        autotest.parse_test_path("badpath")


def test_should_schedule() -> None:
    t = basetest.BaseTest("sched")
    t.name = "test1"
    t.class_name = "test1"
    t.fullname = "cat-test1"

    assert autotest.should_schedule(t)

    vars.set_var("EXCLUDE_MODULES", "test1")
    assert not autotest.should_schedule(t)

    vars.set_var("EXCLUDE_MODULES", "other")
    vars.set_var("INCLUDE_MODULES", "test1")
    assert autotest.should_schedule(t)

    vars.set_var("INCLUDE_MODULES", "other")
    assert not autotest.should_schedule(t)

    vars.set_var("INCLUDE_MODULES", None)
    vars.set_var("EXIT_AFTER_MODULE", "prior")
    prior = basetest.BaseTest("prior")
    prior.class_name = "prior"
    autotest.testorder.append(prior)
    assert not autotest.should_schedule(t)


def test_loadtest_and_write_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vars.set_var("CASEDIR", str(tmp_path))
    test_file = tmp_path / "tests" / "cat" / "mod.pm"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("1;", encoding="utf-8")

    def fake_module(name: str) -> Any:
        module = MagicMock()
        module.mod = lambda category="unknown": basetest.BaseTest(category)
        return module

    monkeypatch.setattr(autotest.importlib, "import_module", fake_module)

    t1 = autotest.loadtest("tests/cat/mod.pm")
    assert t1 is not None
    assert t1.name == "mod"
    assert len(autotest.testorder) == 1

    # duplicate test name
    t2 = autotest.loadtest("tests/cat/mod.pm", name="custom_name")
    assert t2 is not None
    assert t2.name == "custom_name"

    # duplicate basename from different directory
    other_file = tmp_path / "tests" / "other_cat" / "mod.pm"
    other_file.parent.mkdir(parents=True)
    other_file.write_text("1;", encoding="utf-8")
    with pytest.raises(RuntimeError, match="already used"):
        autotest.loadtest("tests/other_cat/mod.pm")

    autotest.write_test_order()
    assert (tmp_path / "testresults" / "test_order.json").is_file()

    monkeypatch.setattr(
        autotest.importlib,
        "import_module",
        MagicMock(side_effect=ModuleNotFoundError("No module named 'tests.missing'")),
    )
    monkeypatch.setattr(state, "serialize_state", MagicMock())
    with pytest.raises(RuntimeError, match=r"error on tests/cat/missing\.pm: No module named 'tests.missing'"):
        autotest.loadtest("tests/cat/missing.pm")


def test_snapshots_and_rollback(monkeypatch: pytest.MonkeyPatch) -> None:
    queries: list[tuple[Any, Any]] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, payload=None: queries.append((cmd, payload)) or cmd)

    autotest.make_snapshot("snap1")
    assert queries[0][0] == "backend_save_snapshot"

    autotest.load_snapshot("snap1")
    assert queries[1][0] == "backend_load_snapshot"

    # vmware_fixup branch
    monkeypatch.setattr(
        autotest, "query_isotovideo", lambda cmd, payload=None: "vmware_fixup" if cmd == "backend_load_snapshot" else {}
    )
    monkeypatch.setattr(testapi, "select_console", lambda *args: {})
    autotest.load_snapshot("snap1")

    # rollback_activated_consoles
    autotest.activated_consoles = ["c1", "c2"]
    autotest.last_milestone_active_consoles = ["c1"]
    autotest.last_milestone_console = "sut"
    autotest.rollback_activated_consoles()
    assert autotest.activated_consoles == []


def test_runalltests_and_run_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RuntimeError, match="ERROR: no tests loaded"):
        autotest.runalltests()

    t1 = basetest.BaseTest("t1")
    t1.name = "t1"
    t1.fullname = "cat-t1"
    t2 = basetest.BaseTest("t2")
    t2.name = "t2"
    t2.fullname = "cat-t2"
    autotest.testorder = [t1, t2]

    # always_rollback without snapshots raises
    monkeypatch.setattr(t1, "test_flags", lambda: {"always_rollback": 1})
    monkeypatch.setattr(
        autotest, "query_isotovideo", lambda cmd, payload=None: 0 if cmd == "backend_can_handle" else {}
    )
    with pytest.raises(RuntimeError, match="always_rollback requested"):
        autotest.runalltests()

    # normal execution
    monkeypatch.setattr(t1, "test_flags", lambda: {"milestone": 1})
    monkeypatch.setattr(t2, "test_flags", lambda: {"always_rollback": 1})
    monkeypatch.setattr(
        autotest, "query_isotovideo", lambda cmd, payload=None: 1 if cmd == "backend_can_handle" else {}
    )
    vars.set_var("MAKETESTSNAPSHOTS", 1)
    autotest.last_milestone = t1
    assert autotest.runalltests() == 1

    # fatal failure execution
    t_fail = basetest.BaseTest("tf")
    t_fail.name = "tf"
    t_fail.fatal_failure = 1
    autotest.testorder = [t_fail, t2]
    monkeypatch.setattr(t_fail, "runtest", MagicMock(side_effect=RuntimeError("died")))
    assert autotest.runalltests() == 0

    # run_all top level
    pair = socket.socketpair()
    autotest.isotovideo = pair[0]
    monkeypatch.setattr(ipc, "send_json", lambda *args: "tok")
    monkeypatch.setattr(ipc, "read_json", lambda *args: {})
    autotest.run_all()
    pair[0].close()
    pair[1].close()


def test_autotest_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # pause_on_failure when command is None and _failed_command is None
    autotest._failed_command = None
    assert autotest.pause_on_failure("plain reason", command=None) == {}

    # pause_on_failure exception
    monkeypatch.setattr(autotest, "query_isotovideo", MagicMock(side_effect=RuntimeError("pause error")))
    assert autotest.pause_on_failure("err", "cmd") == {}

    # pause_on_failure when query_isotovideo returns non-dict
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: None)
    assert autotest.pause_on_failure("err", "cmd") == {}

    # parse_test_path with 'other' category
    name_other, cat_other = autotest.parse_test_path("other/test.pm")
    assert name_other == "test"
    assert cat_other == "other"

    # find_script without casedir
    vars.set_var("CASEDIR", None)
    vars.set_var("ASSETDIR", None)
    vars.set_var("WHEELS_DIR", None)
    assert autotest.find_script("plain.pm") == Path("plain.pm")

    # should_schedule with EXIT_AFTER_MODULE not matching
    t = basetest.BaseTest("t")
    t.name = "t"
    t.class_name = "t"
    t.fullname = "cat-t"
    t_other = basetest.BaseTest("other")
    t_other.class_name = "other"
    t_other.fullname = "cat-other"
    autotest.testorder = [t_other]
    vars.set_var("EXIT_AFTER_MODULE", "nonexistent")
    assert autotest.should_schedule(t)
    autotest.testorder = []

    # loadtest with mock importlib and duplicate collision
    def fake_import(name: str) -> Any:
        m = MagicMock()
        m.imported = lambda category="unknown": basetest.BaseTest(category)
        m.mod_args = lambda category="unknown": basetest.BaseTest(category)
        return m

    monkeypatch.setattr(autotest.importlib, "import_module", fake_import)
    (tmp_path / "tests" / "cat").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests" / "cat" / "imported.pm").write_text("1;", encoding="utf-8")
    t_imp1 = autotest.loadtest("tests/cat/imported.pm")
    assert t_imp1 is not None
    t_imp2 = autotest.loadtest("tests/cat/imported.pm")
    assert t_imp2 is not None and "#1" in t_imp2.name

    # loadtest with run_args and tests_running
    autotest.tests_running = True
    vars.set_var("CASEDIR", str(tmp_path))
    (tmp_path / "tests" / "cat" / "mod_args.pm").write_text("1;", encoding="utf-8")
    t_args = autotest.loadtest("tests/cat/mod_args.pm", run_args={"arg": 1})
    assert t_args is not None and t_args.run_args == {"arg": 1}

    # loadtest excluded by EXCLUDE_MODULES returns None
    vars.set_var("EXCLUDE_MODULES", "excluded_mod")
    (tmp_path / "tests" / "cat" / "excluded_mod.pm").write_text("1;", encoding="utf-8")
    assert autotest.loadtest("tests/cat/excluded_mod.pm") is None
    vars.set_var("EXCLUDE_MODULES", None)

    # rollback_activated_consoles without last_milestone_console
    autotest.last_milestone_console = None
    autotest.activated_consoles = []
    autotest.rollback_activated_consoles()


def test_autotest_execution_edge_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    # _execute_single_test error rollback to lastgood
    t_err = basetest.BaseTest("terr")
    t_err.name = "terr"
    monkeypatch.setattr(t_err, "runtest", MagicMock(side_effect=RuntimeError("fail")))
    t_next = basetest.BaseTest("tnext")
    t_next.name = "tnext"
    autotest.testorder = [t_err, t_next]
    autotest.last_milestone = t_err
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})
    fatal, _ = autotest._execute_single_test(t_err, 0, snapshots_supported=True, fatal_reason=None)
    assert fatal is None

    # _execute_single_test error when last_milestone is None
    autotest.last_milestone = None
    fatal_no_ms, _ = autotest._execute_single_test(t_err, 0, snapshots_supported=True, fatal_reason=None)
    assert fatal_no_ms is None

    # _execute_single_test always_rollback on success
    t_succ = basetest.BaseTest("tsucc")
    t_succ.name = "tsucc"
    monkeypatch.setattr(t_succ, "test_flags", lambda: {"always_rollback": 1})
    autotest.testorder = [t_succ, t_next]
    autotest.last_milestone = t_succ
    autotest._execute_single_test(t_succ, 0, snapshots_supported=True, fatal_reason=None)


def test_autotest_runall_edge_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    # runalltests with fatal_reason skipping subsequent tests
    t_fatal = basetest.BaseTest("tfatal")
    t_fatal.name = "tfatal"
    t_fatal.fatal_failure = 1
    t_skip_after = basetest.BaseTest("tskip")
    t_skip_after.name = "tskip"
    autotest.testorder = [t_fatal, t_skip_after]
    monkeypatch.setattr(t_fatal, "runtest", MagicMock(side_effect=RuntimeError("fatal death")))
    monkeypatch.setattr(
        autotest, "query_isotovideo", lambda cmd, payload=None: 1 if cmd == "backend_can_handle" else {}
    )
    assert autotest.runalltests() == 0

    # runalltests with SKIPTO and skipping tests
    vars.set_var("SKIPTO", "cat-tnext")
    t_succ = basetest.BaseTest("tsucc")
    t_succ.name = "tsucc"
    t_next = basetest.BaseTest("tnext")
    t_next.name = "tnext"
    autotest.testorder = [t_succ, t_next]
    t_next.fullname = "cat-tnext"
    monkeypatch.setattr(t_succ, "test_flags", dict)
    monkeypatch.setattr(t_next, "test_flags", dict)
    monkeypatch.setattr(
        autotest, "query_isotovideo", lambda cmd, payload=None: 1 if cmd == "backend_can_handle" else {}
    )
    assert autotest.runalltests() == 1
    vars.set_var("SKIPTO", None)

    # run_all top level with runalltests exception and query_isotovideo exception
    pair = socket.socketpair()
    autotest.isotovideo = pair[0]
    monkeypatch.setattr(autotest, "runalltests", MagicMock(side_effect=RuntimeError("runalltests blew up")))
    monkeypatch.setattr(autotest, "query_isotovideo", MagicMock(side_effect=RuntimeError("isotovideo blew up")))
    autotest.run_all()
    pair[0].close()
    pair[1].close()
    autotest.isotovideo = None
    autotest.run_all()

    # run_all top level
    pair = socket.socketpair()
    autotest.isotovideo = pair[0]
    monkeypatch.setattr(ipc, "send_json", lambda *args: "tok")
    monkeypatch.setattr(ipc, "read_json", lambda *args: {})
    autotest.run_all()
    pair[0].close()
    pair[1].close()
