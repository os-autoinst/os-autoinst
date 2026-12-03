# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, undocumented-public-class, undocumented-public-method, undocumented-public-init, builtin-import-shadowing, unused-method-argument, unused-variable, no-self-use, boolean-type-hint-positional-argument, boolean-default-value-positional-argument]

# This suite pins the main dispatch, the shutdown and cleanup order, the
# legacy hand-off and the real null-backend run. Option parsing and the
# component registry live in t/95i-isotovideo-cli.py.

import os
import runpy
from pathlib import Path

import pytest
from os_autoinst import autotest, basetest, impl_switch, log, state, vars
from os_autoinst.isotovideo import cli, llm_analysis, utils
from os_autoinst.isotovideo import runner as runner_module
from port_helpers import free_port


@pytest.fixture(autouse=True)
def _restore_global_logger():
    """Keep the real init_logger call from leaking a file target into later tests."""
    yield
    log.logger.path = None


class FakeBackend:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.stopped = 0

    def stop(self) -> None:
        self.stopped += 1
        if self.fail:
            raise OSError("backend stop failed")


class FakeRunner:
    def __init__(self, *, exit_code: int = 0, backend: FakeBackend | None = None) -> None:
        self.backend = backend
        self.testfd: object = None
        self.command_handler = object()
        self.exit_code = exit_code
        self.calls: list[object] = []

    def init(self, args: list[str] | None = None, registry: dict[str, str] | None = None) -> None:
        self.calls.append(("init", args, registry))

    def handle_commands(self) -> None:
        self.calls.append("commands")

    def run(self) -> int:
        self.calls.append("run")
        return 0

    def exit_code_from_test_results(self) -> int:
        return self.exit_code

    def handle_shutdown(self, return_code: list[int]) -> object:
        self.calls.append("shutdown")
        return "down"

    def stop_commands(self, reason: str) -> None:
        self.calls.append(f"stop-commands:{reason}")

    def stop_autotest(self) -> None:
        self.calls.append("stop-autotest")


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    monkeypatch.setattr(utils, "git_rev_parse", lambda root: "c0ffee")
    monkeypatch.chdir(Path.cwd())


def _clear_impl_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("OS_AUTOINST_IMPL_"):
            monkeypatch.delenv(name, raising=False)


def _python_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_impl_env(monkeypatch)
    monkeypatch.setenv("OS_AUTOINST_IMPL_AUTOTEST", "python")
    monkeypatch.setenv("OS_AUTOINST_IMPL_BACKEND", "python")


def _python_registry(*_args: object, **_kwargs: object) -> dict[str, str]:
    return {"ISOTOVIDEO": "python", "AUTOTEST": "python", "BACKEND": "python"}


def test_handle_shutdown(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(vars, "load_vars", lambda: None)
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    monkeypatch.setattr(utils, "handle_generated_assets", lambda _handler, _clean: 0)
    monkeypatch.setattr(basetest, "result_dir", lambda: tmp_path)
    analysed: list[Path] = []
    monkeypatch.setattr(llm_analysis, "run", analysed.append)

    runner = FakeRunner()
    assert cli._handle_shutdown(runner, 0) == 0
    assert runner.calls == ["stop-commands:test execution ended", "shutdown"]

    class CloseFails:
        def close(self) -> None:
            raise OSError("closed")

    runner = FakeRunner()
    runner.testfd = CloseFails()
    assert cli._handle_shutdown(runner, 0) == 1
    assert "stop-autotest" in runner.calls

    runner = FakeRunner()
    runner.testfd = type("Fd", (), {"close": lambda self: None})()
    assert cli._handle_shutdown(runner, 0) == 1
    assert runner.calls == ["stop-commands:test execution ended", "stop-autotest", "shutdown"]

    runner = FakeRunner()
    runner.testfd = type("Fd", (), {"close": lambda self: None})()
    runner.eof_before_tests_done = True
    assert cli._handle_shutdown(runner, 0) == 0
    assert runner.calls == ["stop-commands:test execution ended", "stop-autotest", "shutdown"]

    monkeypatch.setattr(utils, "handle_generated_assets", lambda _handler, _clean: 1)
    assert cli._handle_shutdown(FakeRunner(), 0) == 1

    monkeypatch.setattr(utils, "handle_generated_assets", lambda _handler, _clean: 0)
    vars.set_var("LLM_FAILURE_ANALYSIS", 1)
    assert cli._handle_shutdown(FakeRunner(), 0) == 0
    assert analysed == [tmp_path]


def test_cleanup_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    warnings: list[str] = []
    monkeypatch.setattr(log, "fctwarn", warnings.append)
    runner = FakeRunner(backend=FakeBackend())
    cli._cleanup_runner(runner)
    assert runner.backend.stopped == 1
    assert runner.calls == ["stop-commands:test execution ended through exception", "stop-autotest"]
    runner = FakeRunner(backend=None)
    cli._cleanup_runner(runner)
    assert runner.calls == ["stop-commands:test execution ended through exception", "stop-autotest"]
    runner = FakeRunner(backend=FakeBackend(fail=True))
    cli._cleanup_runner(runner)
    assert warnings == ["unable to stop backend: backend stop failed"]


def test_main_python_stack(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[str] = []
    created: list[FakeRunner] = []

    def make_runner() -> FakeRunner:
        created.append(FakeRunner())
        return created[-1]

    monkeypatch.setattr(cli, "resolve_component_registry", _python_registry)
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    monkeypatch.setattr(log, "init_logger", lambda: calls.append("logger"))
    monkeypatch.setattr(utils, "spawn_debuggers", lambda: calls.append("debuggers"))
    monkeypatch.setattr(utils, "handle_generated_assets", lambda _handler, _clean: 0)
    monkeypatch.setattr(runner_module, "Runner", make_runner)
    monkeypatch.setattr(autotest, "close_perl_host", lambda: calls.append("close"))
    vars.set_var("CASEDIR", "/cases")
    assert cli.main(["casedir=/cases"]) == 0
    assert "debuggers" in calls
    assert calls[-1] == "close"
    assert created[0].calls[0] == ("init", ["casedir=/cases"], _python_registry())
    assert "EXIT 0" in capsys.readouterr().out


def test_main_python_stack_without_casedir(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[bool] = []
    monkeypatch.setattr(cli, "resolve_component_registry", _python_registry)
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    monkeypatch.setattr(log, "init_logger", lambda: None)
    monkeypatch.setattr(utils, "spawn_debuggers", lambda: None)
    monkeypatch.setattr(utils, "handle_generated_assets", lambda _handler, _clean: 0)
    monkeypatch.setattr(runner_module, "Runner", FakeRunner)
    monkeypatch.setattr(autotest, "close_perl_host", lambda: closed.append(True))
    assert cli.main([]) == 0
    assert closed == [True]


def test_main_calls_init_and_spawns_debuggers(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class LifecycleRunner(FakeRunner):
        def prepare(self) -> None:
            calls.append("prepare")

        def start_autotest(self) -> None:
            calls.append("autotest")

        def create_backend(self) -> None:
            calls.append("backend")

        def init(self, args: list[str] | None = None, registry: dict[str, str] | None = None) -> None:
            self.calls.append(("init", args, registry))
            self.prepare()
            self.start_autotest()
            self.create_backend()

    monkeypatch.setattr(cli, "resolve_component_registry", _python_registry)
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    monkeypatch.setattr(log, "init_logger", lambda: None)
    monkeypatch.setattr(log, "fctwarn", lambda *_args: None)
    monkeypatch.setattr(utils, "spawn_debuggers", lambda: calls.append("debuggers"))
    monkeypatch.setattr(utils, "handle_generated_assets", lambda _handler, _clean: 0)
    runner = LifecycleRunner()
    monkeypatch.setattr(runner_module, "Runner", lambda: runner)
    monkeypatch.setattr(autotest, "close_perl_host", lambda: None)
    assert cli.main([]) == 0
    assert "debuggers" in calls
    assert ("init", [], _python_registry()) in runner.calls


def test_main_debug_and_exit_status(monkeypatch: pytest.MonkeyPatch) -> None:
    logged: list[bool] = []
    monkeypatch.setattr(cli, "resolve_component_registry", _python_registry)
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    monkeypatch.setattr(log, "init_logger", lambda: logged.append(True))
    monkeypatch.setattr(utils, "spawn_debuggers", lambda: None)
    monkeypatch.setattr(utils, "handle_generated_assets", lambda _handler, _clean: 0)
    monkeypatch.setattr(runner_module, "Runner", lambda: FakeRunner(exit_code=101))
    monkeypatch.setattr(autotest, "close_perl_host", lambda: None)
    assert cli.main(["-e"]) == 101
    assert logged == [True]
    assert cli.main(["-d", "-e"]) == 101
    assert logged == [True]


def test_main_isoto_video_python_forces_stack(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    created: list[FakeRunner] = []

    def make_runner() -> FakeRunner:
        created.append(FakeRunner())
        return created[-1]

    _clear_impl_env(monkeypatch)
    monkeypatch.setenv("OS_AUTOINST_IMPL_ISOTOVIDEO", "python")
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    monkeypatch.setattr(log, "init_logger", lambda: None)
    monkeypatch.setattr(utils, "spawn_debuggers", lambda: None)
    monkeypatch.setattr(utils, "handle_generated_assets", lambda _handler, _clean: 0)
    monkeypatch.setattr(runner_module, "Runner", make_runner)
    monkeypatch.setattr(autotest, "close_perl_host", lambda: None)
    assert cli.main([]) == 0
    assert created[0].calls[0][2]["ISOTOVIDEO"] == "python"
    assert created[0].calls[0][2]["AUTOTEST"] == "python"
    assert "EXIT 0" in capsys.readouterr().out


def test_main_runner_exception(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    serialized: list[tuple[str, str]] = []

    class RaisingRunner(FakeRunner):
        def init(self, args: list[str] | None = None, registry: dict[str, str] | None = None) -> None:
            raise RuntimeError("broken")

    monkeypatch.setattr(cli, "resolve_component_registry", _python_registry)
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    monkeypatch.setattr(log, "init_logger", lambda: None)
    monkeypatch.setattr(log, "fctwarn", lambda *_args: None)
    monkeypatch.setattr(state, "serialize_state", lambda component, message: serialized.append((component, message)))
    monkeypatch.setattr(runner_module, "Runner", RaisingRunner)
    monkeypatch.setattr(autotest, "close_perl_host", lambda: None)
    assert cli.main([]) == 1
    assert serialized == [("isotovideo", "broken")]
    assert "EXIT 1" in capsys.readouterr().out


def test_main_registry_error_has_no_runner(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    serialized: list[tuple[str, str]] = []

    def fail_registry(*_args: object, **_kwargs: object) -> dict[str, str]:
        raise cli.ComponentRegistryError("invalid registry")

    monkeypatch.setattr(cli, "resolve_component_registry", fail_registry)
    monkeypatch.setattr(log, "fctwarn", lambda *_args: None)
    monkeypatch.setattr(state, "serialize_state", lambda component, message: serialized.append((component, message)))
    assert cli.main([]) == 1
    assert serialized == [("isotovideo", "invalid registry")]
    assert "EXIT 1" in capsys.readouterr().out


def test_main_system_exit_paths(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    class ExitingRunner(FakeRunner):
        def init(self, args: list[str] | None = None, registry: dict[str, str] | None = None) -> None:
            raise SystemExit(100)

    class StringExitRunner(FakeRunner):
        def init(self, args: list[str] | None = None, registry: dict[str, str] | None = None) -> None:
            raise SystemExit("bad")

    monkeypatch.setattr(cli, "resolve_component_registry", _python_registry)
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    monkeypatch.setattr(log, "init_logger", lambda: None)
    monkeypatch.setattr(autotest, "close_perl_host", lambda: None)

    monkeypatch.setattr(runner_module, "Runner", ExitingRunner)
    assert cli.main([]) == 100
    assert "EXIT 100" in capsys.readouterr().out

    monkeypatch.setattr(runner_module, "Runner", StringExitRunner)
    assert cli.main([]) == 1


def test_main_signal_path(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    real_runner_class = runner_module.Runner

    class SignalRunner(FakeRunner):
        def run(self) -> int:
            real_runner_class._on_signal_event(self, "test", "TERM")
            return 0

    backend = FakeBackend()
    monkeypatch.setattr(cli, "resolve_component_registry", _python_registry)
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    monkeypatch.setattr(log, "init_logger", lambda: None)
    monkeypatch.setattr(log, "fctwarn", lambda *_args: None)
    monkeypatch.setattr(utils, "spawn_debuggers", lambda: None)
    monkeypatch.setattr(runner_module, "Runner", lambda: SignalRunner(backend=backend))
    monkeypatch.setattr(autotest, "close_perl_host", lambda: None)
    assert cli.main([]) == 1
    assert backend.stopped == 1
    assert "EXIT" not in capsys.readouterr().out


def test_main_schedule_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    serialized: list[tuple[str, str]] = []

    def fail_schedule() -> None:
        raise RuntimeError("schedule broken")

    _python_env(monkeypatch)
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    monkeypatch.setattr(log, "init_logger", lambda: None)
    monkeypatch.setattr(log, "fctwarn", lambda *_args: None)
    monkeypatch.setattr(state, "serialize_state", lambda component, message: serialized.append((component, message)))
    monkeypatch.setattr(utils, "checkout_git_repo_and_branch", lambda _name: None)
    monkeypatch.setattr(utils, "checkout_git_refspec", lambda _case, _refspec: ("url", "hash"))
    monkeypatch.setattr(utils, "checkout_wheels", lambda _case, _wheels: None)
    monkeypatch.setattr(utils, "load_test_schedule", fail_schedule)
    assert cli.main([f"--workdir={tmp_path}", "casedir=/cases"]) == 1
    assert serialized == [("isotovideo", "schedule broken")]


def test_main_ignores_launch_dir_vars(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = tmp_path / "launch"
    workdir = tmp_path / "work"
    launch.mkdir()
    workdir.mkdir()
    (launch / "vars.json").write_text(
        '{"TESTS": "stray", "CASEDIR": "/stray", "OS_AUTOINST_IMPL_ISOTOVIDEO": "python"}', encoding="utf-8"
    )
    monkeypatch.chdir(launch)
    _python_env(monkeypatch)
    monkeypatch.delenv("RUN_VNCVIEWER", raising=False)
    monkeypatch.delenv("RUN_DEBUGVIEWER", raising=False)
    casedir = Path(__file__).resolve().parents[1] / "t" / "data" / "tests"
    args = [
        "--workdir",
        str(workdir),
        f"casedir={casedir}",
        "backend=null",
        "schedule=tests/noop",
        f"qemuport={free_port()}",
    ]
    assert cli.main(args) == 0
    assert vars.get_var("TESTS") is None
    assert vars.get_var("CASEDIR") == str(casedir)


def test_main_module_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "main", lambda: 0)
    path = Path(cli.__file__).with_name("__main__.py")
    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(path), run_name="__main__")
    assert error.value.code == 0


def test_cli_python_stack_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    casedir = Path(__file__).resolve().parents[1] / "t" / "data" / "tests"
    port = free_port()
    _python_env(monkeypatch)
    monkeypatch.delenv("RUN_VNCVIEWER", raising=False)
    monkeypatch.setenv("RUN_DEBUGVIEWER", "1")
    spawned: list[list[str]] = []
    real_run = utils.subprocess.run

    def fake_run(command: list[str], **kwargs: object) -> object:
        if command and str(command[0]).endswith("debugviewer"):
            spawned.append(command)
            return utils.subprocess.CompletedProcess(command, 0)
        return real_run(command, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(utils.subprocess, "run", fake_run)
    args = [
        "--workdir",
        str(tmp_path),
        f"casedir={casedir}",
        "backend=null",
        "schedule=tests/noop",
        f"qemuport={port}",
    ]
    assert cli.main(args) == 0
    assert (tmp_path / "os-autoinst.pid").is_file()
    assert (tmp_path / "testresults" / "result-noop.json").is_file()
    assert spawned
    assert Path(spawned[0][0]).is_file()


def test_cli_retained_legacy_values_warn_once_and_reach_exit_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    casedir = Path(__file__).resolve().parents[1] / "t" / "data" / "tests"
    variables = (
        "OS_AUTOINST_IMPL_AUTOTEST",
        "OS_AUTOINST_IMPL_BACKEND",
        "OS_AUTOINST_IMPL_CONSOLE_ROOT_CONSOLE",
        "OS_AUTOINST_IMPL_CONSOLE_X11",
    )
    impl_switch.reset_legacy_warnings()
    _clear_impl_env(monkeypatch)
    for variable in variables:
        monkeypatch.setenv(variable, "legacy")
    monkeypatch.delenv("RUN_VNCVIEWER", raising=False)
    monkeypatch.delenv("RUN_DEBUGVIEWER", raising=False)
    args = [
        "--workdir",
        str(tmp_path),
        f"casedir={casedir}",
        "backend=null",
        "schedule=tests/noop",
        f"qemuport={free_port()}",
    ]

    assert cli.main(args) == 0

    log_text = (tmp_path / "testresults" / "autoinst-log.txt").read_text(encoding="utf-8")
    for variable in variables:
        warning = impl_switch.warning_text(variable)
        assert log_text.count(warning) == 1
        assert f"Component registry: {variable}=python" in log_text
    assert (tmp_path / "testresults" / "result-noop.json").is_file()
