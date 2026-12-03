# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Command line entry point for the Python isotovideo orchestrator."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

from os_autoinst import vars as runtime_vars
from os_autoinst.commands_protocol import INTERFACE_VERSION
from os_autoinst.isotovideo.exceptions import SignalExit

if TYPE_CHECKING:
    from os_autoinst.isotovideo.runner import Runner

EXIT_STATUS_OK = 0
EXIT_STATUS_ERR = 1
USAGE = """Usage: isotovideo [OPTIONS] [TEST PARAMETERS]

Options:
  -d, --debug                       Enable direct output to STDERR instead of autoinst-log.txt
  --workdir=DIR                     Change to DIR on startup
  --color=[yes|no]                  Enable or disable color output explicitly
  -v, --version                     Show the current program and test API version
  -e, -?, --exit-status-from-test-results
                                    Exit with the status derived from test results
  -h, -?, --help                    Show this help

Exit codes:
  0   success
  1   error
  100 no test modules scheduled (with --exit-status-from-test-results)
  101 test modules failed (with --exit-status-from-test-results)
"""
PARAM_RE = re.compile(r"^([\w\[\]\.]+)=(.+)")
LONG_OPTIONS = ("debug", "workdir", "color", "help", "version", "exit-status-from-test-results")
SHORT_OPTIONS = {"d": "debug", "h": "help", "?": "help", "v": "version", "e": "exit-status-from-test-results"}
VALUE_OPTIONS = {"workdir", "color"}
OPTION_TO_KEY = {
    "debug": "debug",
    "workdir": "workdir",
    "color": "color",
    "help": "help",
    "version": "version",
    "exit-status-from-test-results": "exit_status",
}
VALID_IMPLS = {"legacy", "rust", "python"}
COMPONENT_VALUES = {
    "VIDEOENCODER": {"rust"},
    "SND2PNG": {"rust"},
    "DEBUGVIEWER": {"python"},
}
COMPONENT_DEFAULTS = {"VIDEOENCODER": "rust", "SND2PNG": "rust", "DEBUGVIEWER": "python"}
BASE_COMPONENTS = {"AUTOTEST", "BACKEND", "COMMANDS", "ISOTOVIDEO", "VIDEOENCODER", "SND2PNG", "DEBUGVIEWER"}


class ComponentRegistryError(RuntimeError):
    """Raised when the component registry names an unsupported implementation."""


def _root() -> Path:
    return Path(__file__).resolve().parents[3]


def _version_string(root: Path | None = None) -> str:
    """Return the version line, preferring the packaged version over a git hash."""
    packaged = os.environ.get("OS_AUTOINST_VERSION")
    if packaged:
        return f"Current version is {packaged} [interface v{INTERFACE_VERSION}]"
    from os_autoinst.isotovideo import utils  # ruff: ignore[import-outside-top-level]

    return f"Current version is {utils.git_rev_parse(root or _root())} [interface v{INTERFACE_VERSION}]"


def _print_exit(code: int) -> None:
    sys.stdout.write(f"{os.getpid()}: EXIT {code}\n")


def _take_value(argv: list[str], index: int, arg: str) -> tuple[str | None, int, str | None]:
    if index + 1 >= len(argv):
        return None, index, f"Missing value for {arg}"
    return argv[index + 1], index + 1, None


def _resolve_option(name: str, dashes: int) -> tuple[str | None, str | None]:
    if dashes == 1 and name in SHORT_OPTIONS:
        return SHORT_OPTIONS[name], None
    if name in LONG_OPTIONS:
        return name, None
    matches = [option for option in LONG_OPTIONS if option.startswith(name)]
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return None, f"Option --{name} is ambiguous ({', '.join(matches)})"
    return None, f"Unknown option: {'-' * dashes}{name}"


def _parse_option(arg: str, argv: list[str], index: int, options: dict[str, object]) -> tuple[int, str | None]:
    dashes = 2 if arg.startswith("--") else 1
    name, separator, value = arg[dashes:].partition("=")
    resolved, error = _resolve_option(name, dashes)
    if error:
        return index, error
    resolved = cast("str", resolved)
    key = OPTION_TO_KEY[resolved]
    if resolved in VALUE_OPTIONS:
        if not separator:
            value, index, error = _take_value(argv, index, f"--{resolved}")
            if error:
                return index, error
        elif not value:
            return index, f"Missing value for --{resolved}"
        options[key] = value
        return index, None
    if separator:
        return index, f"Option --{resolved} does not take an argument"
    options[key] = True
    return index, None


def _parse_args(argv: list[str]) -> tuple[dict[str, object], list[str], str | None]:
    options: dict[str, object] = {
        "debug": False,
        "workdir": None,
        "color": None,
        "help": False,
        "version": False,
        "exit_status": False,
    }
    params: list[str] = []
    end_options = False
    index = 0
    while index < len(argv):
        arg = argv[index]
        if not end_options and arg == "--":
            end_options = True
        elif not end_options and arg.startswith("-") and arg != "-":
            index, error = _parse_option(arg, argv, index, options)
            if error:
                return options, params, error
        else:
            params.append(arg)
        index += 1
    return options, params, None


def _apply_environment(options: dict[str, object]) -> None:
    color = str(options["color"] or "yes")
    if color == "yes":
        os.environ.pop("NO_COLOR", None)
    elif color == "no":
        os.environ["ANSI_COLORS_DISABLED"] = "1"
    workdir = options["workdir"]
    if workdir:
        os.chdir(str(workdir))
    os.environ["LC_ALL"] = "en_US.UTF-8"
    os.environ["LANG"] = "en_US.UTF-8"


def resolve_component_registry(
    args: list[str] | None = None,
    *,
    env: dict[str, str] | None = None,
    variables: dict[str, object] | None = None,
) -> dict[str, str]:
    """Validate and return the implementation selected for every component."""
    source_env = os.environ if env is None else env
    source_vars = dict(runtime_vars.to_dict() if variables is None else variables)
    for arg in args or []:
        match = PARAM_RE.match(arg)
        if match:
            source_vars[match.group(1).upper()] = match.group(2)
    components = set(BASE_COMPONENTS)
    for name in list(source_env) + list(source_vars):
        match = re.match(r"^OS_AUTOINST_IMPL_([A-Z0-9_]+)$", name)
        if match:
            components.add(match.group(1))
    result: dict[str, str] = {}
    for component in sorted(components):
        variable = f"OS_AUTOINST_IMPL_{component}"
        default = COMPONENT_DEFAULTS.get(component, "python")
        value = str(source_env[variable] if variable in source_env else source_vars.get(variable, default))
        allowed = COMPONENT_VALUES.get(component, VALID_IMPLS)
        if value not in allowed:
            msg = f"FATAL: Invalid implementation for {variable}: '{value}'. Must be one of: "
            msg += ", ".join(sorted(allowed))
            raise ComponentRegistryError(msg)
        result[component] = value
    return result


def _python_stack_selected(registry: dict[str, str]) -> bool:
    return registry.get("ISOTOVIDEO") == "python" or (
        registry.get("AUTOTEST") == "python" and registry.get("BACKEND") == "python"
    )


def _exec_legacy(argv: list[str]) -> int:
    override = os.environ.get("OS_AUTOINST_LEGACY_ISOTOVIDEO")
    candidates = [Path(override)] if override else []
    candidates.append(_root() / "script" / "isotovideo")
    installed = shutil.which("isotovideo")
    if installed:
        candidates.append(Path(installed))
    for candidate in candidates:
        if candidate.is_file():
            perl = os.environ.get("PERL") or shutil.which("perl") or "/usr/bin/perl"
            return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
                [perl, str(candidate), *argv], check=False
            ).returncode
    msg = "legacy isotovideo script not found"
    raise RuntimeError(msg)


def _handle_shutdown(runner: Runner, code: int) -> int:
    from os_autoinst import basetest, log  # ruff: ignore[import-outside-top-level]
    from os_autoinst.isotovideo import llm_analysis, utils  # ruff: ignore[import-outside-top-level]

    log.diag("isotovideo starting handle_shutdown")
    runner.stop_commands("test execution ended")
    if runner.testfd is not None:
        code = EXIT_STATUS_ERR
        with contextlib.suppress(AttributeError, OSError):
            runner.testfd.close()  # type: ignore[union-attr]
        runner.stop_autotest()
    return_code = [code]
    clean_shutdown = runner.handle_shutdown(return_code)
    code = return_code[0]
    runtime_vars.load_vars()
    if not code:
        code = utils.handle_generated_assets(runner.command_handler, clean_shutdown)
    if runtime_vars.get_var("LLM_FAILURE_ANALYSIS"):
        llm_analysis.run(basetest.result_dir())
    log.diag(f"isotovideo completed handle_shutdown: {'failed' if code else 'done'}")
    return code


def _cleanup_runner(runner: Runner) -> None:
    from os_autoinst import log  # ruff: ignore[import-outside-top-level]

    try:
        if runner.backend is not None:
            runner.backend.stop()
    except Exception as err:  # ruff: ignore[blind-except]
        log.fctwarn(f"unable to stop backend: {err}")
    runner.stop_commands("test execution ended through exception")
    runner.stop_autotest()


def _run(
    options: dict[str, object],
    params: list[str],
    error: str | None,
    arguments: list[str],
    holder: list[Runner | None],
) -> tuple[int, bool]:
    if error:
        sys.stderr.write(USAGE)
        sys.stderr.write(error + "\n")
        return EXIT_STATUS_ERR, False
    if options["help"]:
        sys.stdout.write(USAGE)
        return EXIT_STATUS_OK, False
    if options["version"]:
        sys.stdout.write(_version_string() + "\n")
        return EXIT_STATUS_OK, False
    initial_registry = resolve_component_registry(params, variables={})
    if not _python_stack_selected(initial_registry):
        return _exec_legacy(arguments), True
    _apply_environment(options)
    runtime_vars.load_vars()
    registry = resolve_component_registry(params)
    from os_autoinst import autotest, log  # ruff: ignore[import-outside-top-level]
    from os_autoinst.isotovideo import runner as runner_module  # ruff: ignore[import-outside-top-level]
    from os_autoinst.isotovideo import utils  # ruff: ignore[import-outside-top-level]

    try:
        log.diag(_version_string())
        log.direct_output = bool(options["debug"])
        if not log.direct_output:
            log.init_logger()
        runner = runner_module.Runner()
        holder[0] = runner
        runner.init(params, registry)
        utils.spawn_debuggers()
        runner.handle_commands()
        runner.run()
        code = runner.exit_code_from_test_results() if options["exit_status"] else EXIT_STATUS_OK
        return _handle_shutdown(runner, code), False
    finally:
        autotest.close_perl_host()


def main(argv: list[str] | None = None) -> int:
    """Run the orchestrator CLI and return the process exit code."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    holder: list[Runner | None] = [None]
    code = EXIT_STATUS_ERR
    handed_off = False
    signal_exited = False
    try:
        options, params, error = _parse_args(arguments)
        code, handed_off = _run(options, params, error, arguments, holder)
    except SignalExit as err:
        code = int(err.code or EXIT_STATUS_ERR)
        signal_exited = True
    except SystemExit as err:
        code = int(err.code or 0) if isinstance(err.code, int) else EXIT_STATUS_ERR
    except Exception as err:  # ruff: ignore[blind-except]
        from os_autoinst import log, state  # ruff: ignore[import-outside-top-level]

        log.fctwarn(err, "main")
        state.serialize_state("isotovideo", str(err))
        code = EXIT_STATUS_ERR
    finally:
        if not signal_exited:
            if holder[0] is not None:
                _cleanup_runner(holder[0])
            if not handed_off:
                _print_exit(code)
    return code
