# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test scheduling, execution and result aggregation matching autotest.pm."""

from __future__ import annotations

import importlib
import json
import os
import re
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from os_autoinst import ipc, log
from os_autoinst import vars as autoinst_vars

if TYPE_CHECKING:
    from os_autoinst.basetest import BaseTest
    from os_autoinst.distribution import Distribution

ERR_ISOTOVIDEO_NOT_INIT = (
    "isotovideo is not initialized. Ensure that you only call test API functions from test modules, not schedule code\n"
)
ERR_NO_TESTS_LOADED = "ERROR: no tests loaded"
ERR_ALWAYS_ROLLBACK = "always_rollback requested but snapshots are not supported by the backend\n"
current_test: BaseTest | None = None
distri: Distribution | None = None
tests: dict[str, BaseTest] = {}
testorder: list[BaseTest] = []
scheduled_basenames: dict[str, str] = {}
selected_console: str | None = None
last_milestone: BaseTest | None = None
last_milestone_console: str | None = None
last_milestone_active_consoles: list[str] = []
activated_consoles: list[str] = []
isotovideo: object = None
tests_running: bool = False
_failed_command: str | None = None


def set_current_test(test: BaseTest | None) -> None:
    """Set active test module and inform orchestrator."""
    global current_test  # ruff: ignore[global-statement]
    current_test = test
    try:
        if test:
            query_isotovideo("set_current_test", {"name": test.name, "full_name": test.fullname})
        else:
            query_isotovideo("set_current_test", {})
    except (RuntimeError, OSError):
        pass


def get_current_test() -> BaseTest | None:
    """Return active test module."""
    return current_test


def set_distri(d: Distribution) -> None:
    """Register active distribution instance."""
    global distri  # ruff: ignore[global-statement]
    distri = d


def get_distri() -> Distribution:
    """Return active distribution instance, creating default if unset."""
    global distri  # ruff: ignore[global-statement]
    if distri is None:
        from os_autoinst.distribution import Distribution  # ruff: ignore[import-outside-top-level]

        distri = Distribution()
    return distri


def query_isotovideo(cmd: str, args: dict[str, object] | None = None) -> object:
    """Send command query to isotovideo over JSON-RPC."""
    if isotovideo is None:
        raise RuntimeError(ERR_ISOTOVIDEO_NOT_INIT)

    msg: dict[str, object] = dict(args or {})
    msg["cmd"] = cmd
    token = ipc.send_json(isotovideo, msg)  # type: ignore[arg-type]
    rsp = ipc.read_json(isotovideo, token)  # type: ignore[arg-type]
    return rsp.get("ret") if isinstance(rsp, dict) else None


def pause_on_failure(reason: str, command: str | None = None) -> dict[str, object]:
    """Report failure to orchestrator and pause execution if enabled."""
    global _failed_command  # ruff: ignore[global-statement]
    if command is None and _failed_command:
        _failed_command = None
        return {}
    _failed_command = command

    try:
        rsp = query_isotovideo("pause_test_execution", {"due_to_failure": 1, "reason": reason})
        if isinstance(rsp, dict):
            if rsp.get("ignore_failure"):
                _failed_command = None
            return rsp
    except (RuntimeError, OSError):
        pass
    return {}


def find_script(script: str) -> Path:
    """Find script path in wheels, asset directory or casedir."""
    wheels_dir = autoinst_vars.get_var("WHEELS_DIR") or "."
    for match in Path(wheels_dir).glob(f"*/tests/{script}"):
        return match

    override = autoinst_vars.asset_path("other", script, assetdir=autoinst_vars.get_var("ASSETDIR"))
    if override.is_file():
        absolute = override.resolve()
        log.diag(f"Found override test module for {script}: {absolute}")
        return absolute

    casedir = autoinst_vars.get_var("CASEDIR")
    if casedir:
        return Path(str(casedir)) / script
    return Path(script)


def parse_test_path(script_path: str | Path) -> tuple[str, str]:
    """Extract test name and category from script path."""
    p_str = str(script_path)
    match = re.search(r"(\w+)/([^/]+)\.(p[my]|lua)$", p_str)
    if not match:
        msg = f"loadtest: script path '{p_str}' does not match required pattern"
        raise RuntimeError(msg)
    category = match.group(1)
    name = match.group(2)
    if category != "other":
        hier = re.search(r"(tests/[^/]+/)?tests/([\w/]+)/([^/]+)\.(p[my]|lua)$", p_str)
        if hier:
            category = hier.group(2)
    return name, category


def should_schedule(test: BaseTest) -> bool:
    """Evaluate inclusion/exclusion rules and test applicability."""
    cls_name = getattr(test, "class_name", test.name)
    full_name = getattr(test, "fullname", test.name)

    exclude = autoinst_vars.get_var("EXCLUDE_MODULES")
    if exclude:
        blocked = {s.strip() for s in str(exclude).split(",") if s.strip()}
        if cls_name in blocked or full_name in blocked:
            return False

    include = autoinst_vars.get_var("INCLUDE_MODULES")
    if include:
        allowed = {s.strip() for s in str(include).split(",") if s.strip()}
        if cls_name not in allowed and full_name not in allowed:
            return False

    exit_after = autoinst_vars.get_var("EXIT_AFTER_MODULE")
    if exit_after:
        exit_str = str(exit_after).strip()
        for t in testorder:
            if exit_str in {t.class_name, t.fullname}:
                return False

    return test.is_applicable()


def write_test_order() -> None:
    """Write scheduled test order metadata to test_order.json."""
    from os_autoinst.basetest import result_dir  # ruff: ignore[import-outside-top-level]

    records = [
        {
            "name": t.name,
            "category": t.category,
            "flags": t.test_flags(),
            "script": getattr(t, "script", f"tests/{t.name}.py"),
        }
        for t in testorder
    ]
    path = result_dir() / "test_order.json"
    path.write_text(json.dumps(records, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _ensure_perl_module(script: str, script_path: Path) -> None:
    """Compile a Perl test module in the host and surface its load error."""
    response = _perl_host.load_module(_host_script(script_path))
    if response.get("status") == "error":
        msg = f"error on {script}: {response.get('message')}"
        log.fctwarn(msg)
        raise RuntimeError(msg)


def loadtest(
    script: str,
    name: str | None = None,
    run_args: object = None,
) -> BaseTest | None:
    """Schedule test module from script path."""
    script_path = find_script(script)
    mod_name, category = parse_test_path(script_path)
    abs_path = str(script_path.resolve()) if script_path.exists() else str(script_path)

    if mod_name in scheduled_basenames and scheduled_basenames[mod_name] != abs_path:
        msg = f"The test module basename '{mod_name}' is already used by '{scheduled_basenames[mod_name]}'"
        raise RuntimeError(msg)

    fullname = f"{category}-{mod_name}"
    if script_path.suffix == ".pm" and _perl_host is not None:
        _ensure_perl_module(script, script_path)
        test: BaseTest = _perl_module_test(_host_script(script_path), category)
    elif script_path.suffix == ".lua":
        test = _lua_test(script_path, category)
    else:
        try:
            test = _python_test(script_path, mod_name, category, script)
        except (ImportError, AttributeError) as err:
            from os_autoinst import state  # ruff: ignore[import-outside-top-level]

            message = f"unable to load {script}, check the log for the cause (e.g. syntax error)"
            state.serialize_state("tests", message)
            msg = f"error on {script}: {err}"
            log.fctwarn(msg)
            raise RuntimeError(msg) from err

    scheduled_basenames[mod_name] = abs_path
    test.name = mod_name
    test.class_name = mod_name
    test.script = script
    test.fullname = fullname
    if run_args is not None:
        test.run_args = run_args

    nr = 0
    candidate_key = fullname
    candidate_name = mod_name
    while candidate_key in tests:
        nr += 1
        candidate_name = f"{mod_name}#{nr}"
        candidate_key = f"{category}-{mod_name}{nr}"
        test.name = candidate_name
        test.fullname = f"{category}-{candidate_name}"

    if name:
        test.name = name

    tests[candidate_key] = test
    if not should_schedule(test):
        return None

    testorder.append(test)
    if tests_running:
        write_test_order()
    log.diag(f"scheduling {test.name} {script}")
    return test


def _python_test(script_path: Path, mod_name: str, category: str, script: str) -> BaseTest:
    try:
        mod = importlib.import_module(f"tests.{mod_name}")
        test_cls = getattr(mod, mod_name)
        return test_cls(category=category)
    except (ImportError, AttributeError):
        if script_path.suffix != ".py":
            raise
    module = _load_python_file(script_path, mod_name)
    test_cls = getattr(module, mod_name, None)
    if isinstance(test_cls, type):
        return test_cls(category=category)
    test = _python_module_test(module, category)
    test.script = script
    return test


def _load_python_file(script_path: Path, mod_name: str) -> object:
    import importlib.util  # ruff: ignore[import-outside-top-level]
    import sys  # ruff: ignore[import-outside-top-level]

    spec = importlib.util.spec_from_file_location(mod_name, script_path)
    if spec is None or spec.loader is None:
        msg = f"Unable to load {script_path}"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    package_dir = str(Path(__file__).resolve().parent)
    if package_dir not in sys.path:
        sys.path.insert(0, package_dir)
    spec.loader.exec_module(module)
    return module


def _python_module_test(module: object, category: str) -> BaseTest:
    from os_autoinst.basetest import BaseTest  # ruff: ignore[import-outside-top-level]

    class PythonModuleTest(BaseTest):
        def run(self, run_args: object = None) -> None:
            del run_args
            module.run(self)  # type: ignore[attr-defined]

        def test_flags(self) -> dict[str, object]:
            flags = getattr(module, "test_flags", None)
            return dict(flags(self)) if callable(flags) else {}

        def post_fail_hook(self) -> int:
            hook = getattr(module, "post_fail_hook", None)
            return int(hook(self)) if callable(hook) else 1

    return PythonModuleTest(category=category)


def _lua_test(script_path: Path, category: str) -> BaseTest:
    from os_autoinst.basetest import BaseTest  # ruff: ignore[import-outside-top-level]
    from os_autoinst.lua_host import LuaHost  # ruff: ignore[import-outside-top-level]

    class LuaTestProxy(BaseTest):
        def run(self, run_args: object = None) -> None:  # ruff: ignore[no-self-use]
            del run_args
            response = LuaHost(autoinst_vars.get_var("CASEDIR")).run_script(script_path)
            if response.get("status") != "ok":
                msg = str(response.get("stdout") or f"lua test {script_path} failed")
                raise RuntimeError(msg)

    return LuaTestProxy(category=category)


def _host_script(script: str | Path, casedir: str | Path | None = None) -> str:
    """Return the module path relative to the case directory the Perl host imports."""
    base = Path(casedir) if casedir else Path(str(autoinst_vars.get_var("CASEDIR") or ""))
    base_abs = (base if base.is_absolute() else Path.cwd() / base).absolute()
    path_abs = (Path(script) if Path(script).is_absolute() else Path.cwd() / script).absolute()
    try:
        return str(path_abs.relative_to(base_abs))
    except ValueError:
        return str(script)


def _perl_module_test(script: str, category: str) -> BaseTest:
    response = _perl_host.load_module(_host_script(script))  # type: ignore[attr-defined]
    if response.get("status") != "ok":
        msg = f"error on {script}: {response.get('message')}"
        raise RuntimeError(msg)
    return _perl_test_proxy(category)


def _perl_test_proxy(category: str) -> BaseTest:
    from os_autoinst.basetest import BaseTest  # ruff: ignore[import-outside-top-level]

    host = _perl_host

    class PerlTestProxy(BaseTest):
        def test_flags(self) -> dict[str, object]:
            return host.test_flags(self.class_name, self.script)  # type: ignore[attr-defined]

        def is_applicable(self) -> bool:
            return host.is_applicable(self.class_name, self.script)  # type: ignore[attr-defined]

        def run(self, run_args: object = None) -> None:
            response = host.run_module(  # type: ignore[attr-defined]
                self.class_name, run_args, self.script, category=self.category, name=self.name
            )
            if response.get("status") != "ok":
                msg = str(response.get("message") or f"test module {self.class_name} failed")
                raise RuntimeError(msg)

        def post_fail_hook(self) -> int:
            host.post_fail_hook(  # type: ignore[attr-defined]
                self.class_name, self.script, category=self.category, name=self.name
            )
            return 1

    return PerlTestProxy(category=category)


def make_snapshot(sname: str) -> object:
    """Create VM snapshot in orchestrator."""
    log.diag(f"Creating a VM snapshot {sname}")
    return query_isotovideo("backend_save_snapshot", {"name": sname})


def load_snapshot(sname: str) -> object:
    """Restore VM snapshot in orchestrator."""
    log.diag(f"Loading a VM snapshot {sname}")
    cmd_res = query_isotovideo("backend_load_snapshot", {"name": sname})
    if cmd_res == "vmware_fixup":
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        testapi.select_console("sut")
        query_isotovideo("backend_stop_serial_grab")
        query_isotovideo("backend_start_serial_grab")
    return cmd_res


def rollback_activated_consoles() -> None:
    """Reset consoles activated after last milestone snapshot."""
    global activated_consoles  # ruff: ignore[global-statement]
    for c in list(activated_consoles):
        if c not in last_milestone_active_consoles:
            query_isotovideo("backend_reset_console", {"testapi_console": c})
    activated_consoles = []
    if last_milestone_console:
        query_isotovideo("backend_select_console", {"testapi_console": last_milestone_console})


def _execute_single_test(
    t: BaseTest,
    testindex: int,
    snapshots_supported: bool,  # ruff: ignore[boolean-type-hint-positional-argument]
    fatal_reason: str | None,
) -> tuple[str | None, BaseTest | None]:
    """Run one scheduled test module and evaluate failure / snapshot actions."""
    global last_milestone, last_milestone_console  # ruff: ignore[global-statement]
    flags = t.test_flags()
    t.start()
    if snapshots_supported and autoinst_vars.get_var("MAKETESTSNAPSHOTS"):
        make_snapshot(t.fullname or t.name)

    error: Exception | None = None
    try:
        t.runtest()
    except Exception as err:  # ruff: ignore[blind-except]
        error = err
    t.save_test_result()
    next_t = testorder[testindex + 1] if testindex + 1 < len(testorder) else None

    if error:
        log.diag(f"test error: {error}")
        if t.fatal_failure or flags.get("fatal") or not snapshots_supported:
            fatal_reason = "after a fatal test failure"
        elif next_t and not flags.get("no_rollback") and last_milestone:
            load_snapshot("lastgood")
            next_t.record_resultfile("Snapshot", f"Loaded snapshot because '{t.name}' failed", result="ok")
            rollback_activated_consoles()
    else:
        if next_t and not flags.get("no_rollback") and last_milestone and flags.get("always_rollback"):
            load_snapshot("lastgood")
            next_t.record_resultfile("Snapshot", f"Loaded snapshot after '{t.name}' (always_rollback)", result="ok")
            rollback_activated_consoles()
        if snapshots_supported and flags.get("milestone"):
            make_snapshot("lastgood")
            last_milestone = t
            last_milestone_console = selected_console

    return fatal_reason, next_t


def runalltests() -> int:
    """Execute all scheduled test modules sequentially."""
    if not testorder:
        raise RuntimeError(ERR_NO_TESTS_LOADED)

    snapshots_supported = bool(query_isotovideo("backend_can_handle", {"function": "snapshots"}))
    log.diag(f"Snapshots are {'supported' if snapshots_supported else 'not supported'}")
    write_test_order()

    fatal_reason: str | None = None
    firsttest = autoinst_vars.get_var("SKIPTO") or (testorder[0].fullname if testorder else "")
    vmloaded = False

    for testindex, t in enumerate(testorder):
        flags = t.test_flags()
        if flags.get("always_rollback") and not snapshots_supported:
            raise RuntimeError(ERR_ALWAYS_ROLLBACK)

        if not vmloaded and (firsttest in {t.fullname, t.name}):
            if autoinst_vars.get_var("SKIPTO"):
                load_snapshot(str(firsttest))
            vmloaded = True

        if not vmloaded or (fatal_reason and not flags.get("always_run")):
            log.diag(f"skipping {t.fullname or t.name}")
            t.skip_if_not_running()
            t.save_test_result()
            continue

        fatal_reason, _ = _execute_single_test(t, testindex, snapshots_supported, fatal_reason)
        if fatal_reason:
            break

    if fatal_reason:
        log.diag(f"stopping overall test execution {fatal_reason}")
        return 0
    return 1


def _load_schedule_for_autotest() -> None:
    if testorder or not autoinst_vars.get_var("CASEDIR"):
        return
    from os_autoinst.isotovideo import utils  # ruff: ignore[import-outside-top-level]

    _ensure_perl_host()
    utils.load_test_schedule()


def run_all() -> None:
    """Top-level test runner loop communicating with orchestrator."""
    global tests_running  # ruff: ignore[global-statement]
    tests_running = True
    died = 0
    completed = 0
    try:
        _load_schedule_for_autotest()
        completed = runalltests()
    except Exception as err:  # ruff: ignore[blind-except]
        log.fctwarn(f"runalltests failed: {err}")
        died = 1

    if isotovideo is not None:
        try:
            log.diag("Sending tests_done")
            query_isotovideo("tests_done", {"died": died, "completed": completed})
        except (RuntimeError, OSError):
            pass


class AutotestProcess:
    """Handle of one spawned Python autotest process."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        """Store the child process."""
        self.process = process
        self.pid = process.pid

    def is_running(self) -> bool:
        """Return whether the child is still running."""
        return self.process.poll() is None

    def stop(self) -> None:
        """Terminate and reap the child."""
        if self.is_running():
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


_perl_host: object = None


def _ensure_perl_host() -> object:
    global _perl_host  # ruff: ignore[global-statement]
    if _perl_host is None:
        from os_autoinst.perl_host import PerlHost  # ruff: ignore[import-outside-top-level]

        host = PerlHost(
            casedir=autoinst_vars.get_var("CASEDIR"),
            productdir=autoinst_vars.get_var("PRODUCTDIR"),
        )
        host.start()
        _perl_host = host
    return _perl_host


def ensure_perl_host() -> object:
    """Return the persistent Perl host, creating it when needed."""
    return _ensure_perl_host()


def close_perl_host() -> None:
    """Close and forget the persistent Perl host."""
    global _perl_host  # ruff: ignore[global-statement]
    if _perl_host is not None:
        _perl_host.close()  # type: ignore[attr-defined]
        _perl_host = None


def load_main(main_path: str | Path) -> object:
    """Load main.pm through the persistent Perl host."""
    return _ensure_perl_host().load_main(main_path)  # type: ignore[attr-defined]


def _child_main() -> int:
    descriptor = int(os.environ["OS_AUTOINST_AUTOTEST_FD"])
    sock = socket.socket(fileno=descriptor)
    line = b""
    while not line.endswith(b"\n"):
        chunk = sock.recv(1)
        if not chunk:
            return 0
        line += chunk
    global isotovideo  # ruff: ignore[global-statement]
    isotovideo = sock
    log.diag(f"GOT {line.decode().strip()}")
    vars_path = Path(os.environ.get("OS_AUTOINST_WORKDIR", "."), "vars.json")
    loaded = autoinst_vars.load_vars(vars_path)
    log.diag(
        f"Python autotest vars {vars_path} loaded={loaded} cwd={Path.cwd()} CASEDIR={autoinst_vars.get_var('CASEDIR')}"
    )
    from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

    testapi.init()
    run_all()
    return 0


def start_process() -> tuple[AutotestProcess, socket.socket]:
    """Spawn ``python -m os_autoinst.autotest`` and return its handle and socket."""
    child, parent = socket.socketpair()
    package_parent = str(Path(__file__).resolve().parent.parent)
    env = dict(os.environ)
    env["OS_AUTOINST_AUTOTEST_FD"] = str(child.fileno())
    env["PYTHONPATH"] = package_parent + os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else package_parent
    process = subprocess.Popen(
        [sys.executable, "-c", "import sys; from os_autoinst.autotest import _child_main; sys.exit(_child_main())"],
        env=env,
        pass_fds=(child.fileno(),),
    )
    child.close()
    return AutotestProcess(process), parent
