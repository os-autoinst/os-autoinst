# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, undocumented-public-class, undocumented-public-method, undocumented-public-init, builtin-import-shadowing, unused-method-argument, unused-variable, no-self-use, boolean-type-hint-positional-argument, boolean-default-value-positional-argument]

# This suite pins the Getopt::Long compatible option matrix, the option failure
# messages and the component registry. The dispatch cases live in
# t/95j-isotovideo-cli-dispatch.py so each file stays easy to read.

import os
from pathlib import Path

import pytest
from os_autoinst import vars
from os_autoinst.isotovideo import cli, utils


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    monkeypatch.setattr(utils, "git_rev_parse", lambda root: "c0ffee")
    monkeypatch.chdir(Path.cwd())


def _clear_impl_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("OS_AUTOINST_IMPL_"):
            monkeypatch.delenv(name, raising=False)


def test_version_and_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--version"]) == 0
    output = capsys.readouterr().out
    assert "Current version is c0ffee [interface v60]" in output
    assert "EXIT 0" in output

    assert cli.main(["-v"]) == 0
    assert cli.main(["--vers"]) == 0
    for flag in ("-h", "-?", "--help"):
        assert cli.main([flag]) == 0
        assert "Usage: isotovideo" in capsys.readouterr().out
        assert "101 test modules failed" in cli.USAGE


def test_version_string_explicit_root() -> None:
    assert cli._version_string(Path("/work/repo")) == "Current version is c0ffee [interface v60]"


def test_parse_accepts_perl_option_forms() -> None:
    options, params, error = cli._parse_args([
        "--vers",
        "-debug",
        "-workdir=/work/x",
        "--work=/work/y",
        "--color=no",
        "-e",
        "--",
        "-v",
        "foo=bar",
        "-",
    ])
    assert error is None
    assert options == {
        "debug": True,
        "workdir": "/work/y",
        "color": "no",
        "help": False,
        "version": True,
        "exit_status": True,
    }
    assert params == ["-v", "foo=bar", "-"]


def test_parse_value_forms() -> None:
    options, params, error = cli._parse_args(["--color", "yes", "--workdir", "/work/z"])
    assert error is None
    assert options["color"] == "yes"
    assert options["workdir"] == "/work/z"
    assert params == []
    options, params, error = cli._parse_args(["--"])
    assert error is None
    assert options["help"] is False
    assert params == []


def test_parse_option_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli._parse_args(["--bogus"])[2] == "Unknown option: --bogus"
    assert cli._parse_args(["-debug=1"])[2] == "Option --debug does not take an argument"
    assert cli._parse_args(["--workdir"])[2] == "Missing value for --workdir"
    assert cli._parse_args(["--color"])[2] == "Missing value for --color"
    assert cli._parse_args(["--workdir="])[2] == "Missing value for --workdir"
    assert cli._parse_args(["--color="])[2] == "Missing value for --color"
    assert cli._resolve_option("nope", 1) == (None, "Unknown option: -nope")
    monkeypatch.setattr(cli, "LONG_OPTIONS", ("debug", "debugger"))
    assert cli._resolve_option("debu", 2) == (None, "Option --debu is ambiguous (debug, debugger)")


def test_help_version_and_errors_skip_workdir(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_path: object) -> None:
        raise AssertionError("workdir must not change before help, version or a parse error")

    monkeypatch.setattr(cli.os, "chdir", fail)
    assert cli.main(["--workdir=/nonexistent", "--version"]) == 0
    assert cli.main(["--workdir=/nonexistent", "--help"]) == 0
    assert cli.main(["--workdir=/nonexistent", "--bogus"]) == 1


def test_parse_errors_through_main(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--bogus"]) == 1
    error = capsys.readouterr().err
    assert "Usage: isotovideo" in error
    assert "Unknown option: --bogus" in error


def test_apply_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    chdirs: list[str] = []
    monkeypatch.setattr(cli.os, "chdir", chdirs.append)
    monkeypatch.setenv("NO_COLOR", "1")
    cli._apply_environment({"color": None, "workdir": None})
    assert "NO_COLOR" not in os.environ
    assert chdirs == []
    cli._apply_environment({"color": "no", "workdir": str(tmp_path)})
    assert os.environ["ANSI_COLORS_DISABLED"] == "1"
    assert chdirs == [str(tmp_path)]
    cli._apply_environment({"color": "other", "workdir": None})
    assert os.environ["LC_ALL"] == "en_US.UTF-8"


def test_resolve_component_registry() -> None:
    defaults = cli.resolve_component_registry([], env={}, variables={})
    assert defaults["AUTOTEST"] == "legacy"
    assert defaults["VIDEOENCODER"] == "legacy"
    registry = cli.resolve_component_registry(
        ["OS_AUTOINST_IMPL_AUTOTEST=python", "not-a-param"],
        env={"OS_AUTOINST_IMPL_BACKEND": "python", "OS_AUTOINST_IMPL_CUSTOM": "rust"},
        variables={"OS_AUTOINST_IMPL_SND2PNG": "rust", "OS_AUTOINST_IMPL_AUTOTEST": "rust"},
    )
    assert registry["AUTOTEST"] == "python"
    assert registry["BACKEND"] == "python"
    assert registry["SND2PNG"] == "rust"
    assert registry["CUSTOM"] == "rust"
    variables = {"OS_AUTOINST_IMPL_SND2PNG": "rust"}
    cli.resolve_component_registry(["OS_AUTOINST_IMPL_AUTOTEST=python"], env={}, variables=variables)
    assert "OS_AUTOINST_IMPL_AUTOTEST" not in variables
    with pytest.raises(cli.ComponentRegistryError, match="Invalid implementation for OS_AUTOINST_IMPL_DEBUGVIEWER"):
        cli.resolve_component_registry([], env={}, variables={"OS_AUTOINST_IMPL_DEBUGVIEWER": "rust"})
    with pytest.raises(cli.ComponentRegistryError, match="Invalid implementation for OS_AUTOINST_IMPL_BACKEND"):
        cli.resolve_component_registry([], env={}, variables={"OS_AUTOINST_IMPL_BACKEND": "bogus"})


def test_resolve_component_registry_global_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_impl_env(monkeypatch)
    monkeypatch.setenv("OS_AUTOINST_IMPL_AUTOTEST", "rust")
    vars.set_var("OS_AUTOINST_IMPL_BACKEND", "python")
    registry = cli.resolve_component_registry()
    assert registry["AUTOTEST"] == "rust"
    assert registry["BACKEND"] == "python"
    registry = cli.resolve_component_registry([], env={}, variables=None)
    assert registry["AUTOTEST"] == "legacy"
    assert registry["BACKEND"] == "python"


def test_python_stack_selected() -> None:
    assert cli._python_stack_selected({"ISOTOVIDEO": "python", "AUTOTEST": "legacy", "BACKEND": "legacy"}) is True
    assert cli._python_stack_selected({"AUTOTEST": "python", "BACKEND": "python"}) is True
    assert cli._python_stack_selected({"AUTOTEST": "legacy", "BACKEND": "python"}) is False
    assert cli._python_stack_selected({"AUTOTEST": "python", "BACKEND": "legacy"}) is False
    assert cli._python_stack_selected({"AUTOTEST": "legacy", "BACKEND": "legacy"}) is False


def test_exec_legacy_missing_script(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(cli, "_root", lambda: tmp_path)
    monkeypatch.setattr(cli.shutil, "which", lambda _name: None)
    monkeypatch.delenv("OS_AUTOINST_LEGACY_ISOTOVIDEO", raising=False)
    with pytest.raises(RuntimeError, match="legacy isotovideo script not found"):
        cli._exec_legacy([])


def test_exec_legacy_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    script = tmp_path / "legacy-isotovideo"
    script.write_text("", encoding="utf-8")
    calls: list[list[str]] = []
    monkeypatch.setattr(
        cli.subprocess, "run", lambda command, check: calls.append(command) or type("P", (), {"returncode": 7})()
    )
    monkeypatch.setattr(cli.shutil, "which", lambda _name: None)
    monkeypatch.setenv("OS_AUTOINST_LEGACY_ISOTOVIDEO", str(script))
    monkeypatch.setenv("PERL", "/custom/perl")
    assert cli._exec_legacy(["--version"]) == 7
    assert calls == [["/custom/perl", str(script), "--version"]]


def test_exec_legacy_which_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    script = tmp_path / "installed-isotovideo"
    script.write_text("", encoding="utf-8")
    calls: list[list[str]] = []
    monkeypatch.setattr(cli, "_root", lambda: tmp_path / "missing")
    monkeypatch.setattr(
        cli.subprocess, "run", lambda command, check: calls.append(command) or type("P", (), {"returncode": 5})()
    )
    monkeypatch.setattr(cli.shutil, "which", lambda name: str(script) if name == "isotovideo" else None)
    monkeypatch.delenv("OS_AUTOINST_LEGACY_ISOTOVIDEO", raising=False)
    monkeypatch.setenv("PERL", "")
    assert cli._exec_legacy([]) == 5
    assert calls == [["/usr/bin/perl", str(script)]]
