# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Base test module lifecycle and results management matching basetest.pm.

The Perl host executes distribution test modules that inherit from the generated
``basetest`` package. The generated forwarder strips the Perl invocant and sends
every call here, where the active test module owns the state.

Two directions meet in this module:

* Python drives a Perl module through ``autotest``: ``runtest`` calls ``start``,
  ``run``, the hooks, ``save_test_result`` and ``done`` on the Python proxy.
* Perl calls back into Python for the shared API: ``result``, the record helpers,
  screenshots, serial access, extra-result bookkeeping and sound matching.

``BASETEST_METHODS`` in :mod:`os_autoinst.perl_forwarders` lists only the second
group. The lifecycle callbacks stay on the Python side because forwarding them
would send a request back into the Perl host that is already waiting for it.
"""

from __future__ import annotations

import base64
import json
import time
import traceback
from pathlib import Path

from os_autoinst import core, log
from os_autoinst import vars as autoinst_vars
from os_autoinst.needle import wrap_match

MAX_TITLE_LENGTH = 20
DEFAULT_MAX_STEPS = 50_000
FAIL_SEVERITY = {
    "": 0,
    "na": 0,
    "ok": 100,
    "softfail": 200,
    "fail": 300,
    "canceled": 800,
}

_total_result_count: int = 0
_serial_file_pos: int = 0


def get_total_result_count() -> int:
    """Return total number of results created across all test modules."""
    return _total_result_count


def total_result_count() -> int:
    """Return total number of results created across all test modules."""
    return _total_result_count


def details() -> list[dict[str, object]]:
    """Return the recorded result details of the active test module."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    current = autotest.get_current_test()
    return current.details if current else []


def execution_time(now: float) -> float:
    """Return seconds elapsed since the given start timestamp."""
    return time.time() - now


def reset_total_result_count() -> None:
    """Reset total result counter for test isolation."""
    global _total_result_count  # ruff: ignore[global-statement]
    _total_result_count = 0


def get_serial_file_pos() -> int:
    """Return active serial file read position."""
    return _serial_file_pos


def set_serial_file_pos(pos: int) -> None:
    """Set active serial file read position."""
    global _serial_file_pos  # ruff: ignore[global-statement]
    _serial_file_pos = pos


def result_dir() -> Path:
    """Return directory where results and artifacts are saved."""
    res = autoinst_vars.get_var("RESULT_DIR") or "testresults"
    path = Path(str(res))
    path.mkdir(parents=True, exist_ok=True)
    return path


def framenumber_to_timerange(frame: float | None) -> list[str] | None:
    """Convert frame number to 24fps media fragment time range."""
    if frame is None:
        return None
    start = f"{frame / 24.0:.2f}"
    end = f"{(frame + 1) / 24.0:.2f}"
    return [start, end]


def serialize_match(candidate: dict[str, object]) -> dict[str, object]:
    """Serialize needle match candidate to dictionary."""
    needle_val = candidate.get("needle")
    name = getattr(needle_val, "name", "") if needle_val else ""
    jsonfile = getattr(needle_val, "file", "") if needle_val else ""
    if isinstance(needle_val, dict):
        name = str(needle_val.get("name", ""))
        jsonfile = str(needle_val.get("file", ""))

    match_dict: dict[str, object] = {
        "name": name,
        "error": candidate.get("error"),
        "area": [],
        "json": jsonfile,
    }
    unreg = getattr(needle_val, "unregistered", None) or (
        needle_val.get("unregistered") if isinstance(needle_val, dict) else None
    )
    if unreg:
        match_dict["unregistered"] = unreg

    raw_areas = candidate.get("area")
    if isinstance(raw_areas, list):
        for area in raw_areas:
            if isinstance(area, dict):
                na = {k: area.get(k) for k in ("x", "y", "w", "h", "result")}
                sim = area.get("similarity", 0)
                sim_float = float(sim) if isinstance(sim, (int, float, str)) else 0.0
                na["similarity"] = int(sim_float * 100) if sim_float <= 1.0 else int(sim_float)
                if "click_point" in area:
                    na["click_point"] = area["click_point"]
                match_dict["area"].append(na)  # type: ignore[union-attr]
    return match_dict


def _save_backend_screenshot(filename: str, rsp: dict[str, object]) -> None:
    """Decode backend screenshot bytes into a PNG and its thumbnail."""
    path = result_dir() / filename
    if not core.Image.write_encoded_with_thumbnail(path, base64.b64decode(str(rsp["image"]))):
        log.fctwarn(f"Could not decode screenshot {filename}, kept the raw bytes")


class BaseTest:
    """Base test module matching basetest.pm."""

    def __init__(self, category: str = "unknown") -> None:
        """Initialize test module state and result attributes."""
        self.class_name = self.__class__.__name__
        self.name = self.class_name
        self.fullname: str | None = None
        self.script: str | None = None
        self.category = category
        self.lastscreenshot: object = None
        self.details: list[dict[str, object]] = []
        self.result_value: str | None = None
        self.running: int = 0
        self.test_count: int = 0
        self.screen_count: int = 0
        self.wav_fn: str | None = None
        self.recording_number: int = 0
        self.dents: int = 0
        self.post_fail_hook_running: int = 0
        self.timeoutcounter: int = 0
        self.serial_failures: list[dict[str, object]] = []
        self.autoinst_failures: list[dict[str, object]] = []
        self.fatal_failure: int = 0
        self.execution_time: float = 0
        self.test_start_time: float = 0
        self.flags: dict[str, object] = {}
        self.run_args: object = None
        self._result_forced: int = 0
        self.extra_test_results: list[dict[str, object]] | None = None

    def is_applicable(self) -> bool:  # ruff: ignore[no-self-use]
        """Return True if test should run, False to skip."""
        return True

    def test_flags(self) -> dict[str, object]:  # ruff: ignore[no-self-use]
        """Return dict of execution flags for module."""
        return {}

    def run(self, *args: object, **kwargs: object) -> None:
        """Execute test body."""

    def pre_run_hook(self) -> None:
        """Execute pre-run hook before test execution."""

    def post_run_hook(self) -> None:
        """Execute post-run hook after test execution."""

    def post_fail_hook(self) -> int:  # ruff: ignore[no-self-use]
        """Collect diagnostics after test failure."""
        return 1

    def _increment_test_count(self) -> int:
        """Increment test step counter, raising if limit is exceeded."""
        global _total_result_count  # ruff: ignore[global-statement]
        max_val = autoinst_vars.get_var("MAX_TEST_STEPS")
        max_steps = int(max_val) if max_val is not None else DEFAULT_MAX_STEPS
        if _total_result_count >= max_steps:
            msg = f"Maximum allowed test steps (MAX_TEST_STEPS={max_steps}) exceeded"
            self.fatal_failure = 1
            raise RuntimeError(msg)
        _total_result_count += 1
        self.test_count += 1
        return self.test_count

    def next_resultname(
        self,
        ext: str,
        name: str | None = None,
        inc: bool = True,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
    ) -> str:
        """Generate next artifact filename for module."""
        count = self._increment_test_count() if inc else self.test_count
        return f"{self.name}-{count}.{name}.{ext}" if name else f"{self.name}-{count}.{ext}"

    def write_resultfile(self, filename: str, output: str) -> None:  # ruff: ignore[no-self-use]
        """Write content to artifact file in result directory."""
        path = result_dir() / filename
        path.write_text(output, encoding="utf-8")

    def record_resultfile(
        self,
        title: str,
        output: str,
        result: str | None = None,
        resultname: str | None = None,
    ) -> None:
        """Record artifact file and register in test details."""
        filename = self.next_resultname("txt", resultname)
        detail: dict[str, object] = {
            "title": title,
            "result": result,
            "text": filename,
        }
        self.details.append(detail)
        self.write_resultfile(filename, output)

    def record_testresult(
        self,
        result: str | None = None,
        force_status: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
    ) -> dict[str, object]:
        """Record individual test result step and update overall module status."""
        status = result or "unk"
        if status == "fail":
            self.result_value = "fail"
        elif status == "softfail":
            if not self.result_value or self.result_value != "fail" or force_status:
                self.result_value = "softfail"
                if force_status:
                    self._result_forced = 1
        elif status == "ok":
            if not self.result_value:
                self.result_value = "ok"
        else:
            status = "unk"

        self._increment_test_count()
        detail: dict[str, object] = {"result": status}
        self.details.append(detail)
        return detail

    def record_serialresult(self, ref: str, res: str, string: str | None = None, **_args: object) -> None:
        """Record one wait_serial result file matching basetest.pm."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        if not testapi.is_serial_terminal():
            self.take_screenshot()
        output = f"# wait_serial expected: {ref}\n# Result:\n{string or ''}\n"
        self.record_resultfile("wait_serial", output, result=res)

    def record_soft_failure_result(self, reason: str | None = None, **kwargs: object) -> None:
        """Record soft failure result file and increment dent count."""
        reason_text = reason or "(no reason specified)"
        force = bool(kwargs.get("force_status"))
        result = self.record_testresult("softfail", force_status=force)
        filename = self.next_resultname("txt")
        result["title"] = "Soft Failed"
        result["text"] = filename
        self.write_resultfile(filename, f"# Soft Failure:\n{reason_text}\n")
        self.dents += 1

    def remove_last_result(self) -> dict[str, object] | None:
        """Remove and return the most recently recorded result detail."""
        global _total_result_count  # ruff: ignore[global-statement]
        if self.test_count > 0:
            _total_result_count -= 1
            self.test_count -= 1
        return self.details.pop() if self.details else None

    def register_extra_test_results(self, tests: list[dict[str, object]]) -> None:
        """Append externally produced test results with the module script as default."""
        self.extra_test_results = self.extra_test_results or []
        for test in tests:
            script = test.get("script")
            if script is None or script == "unk":
                test["script"] = self.script
            self.extra_test_results.append(test)

    def result(self, new_result: str | None = None) -> str:
        """Get or set overall test outcome."""
        if new_result:
            self.result_value = new_result
        return self.result_value or "na"

    def record_screenmatch(
        self,
        img: core.Image | None,
        match: dict[str, object],
        tags: list[str] | None = None,
        failed_needles: list[dict[str, object]] | None = None,
        frame: float | None = None,
    ) -> dict[str, object]:
        """Record successful needle match and save screenshot."""
        serialized = serialize_match(match)
        needle_obj = match.get("needle")
        props = getattr(needle_obj, "properties", None) or (
            needle_obj.get("properties") if isinstance(needle_obj, dict) else []
        )
        res: dict[str, object] = {
            "needle": serialized["name"],
            "area": serialized["area"],
            "error": serialized["error"],
            "json": serialized["json"],
            "tags": list(tags or []),
            "properties": list(props or []),  # type: ignore[arg-type]
            "frametime": framenumber_to_timerange(frame),
            "screenshot": self.next_resultname("png"),
            "result": "ok",
        }

        has_workaround = False
        if hasattr(needle_obj, "has_property"):
            has_workaround = bool(needle_obj.has_property("workaround"))  # type: ignore[union-attr]
        elif isinstance(needle_obj, dict):
            has_workaround = "workaround" in needle_obj.get("properties", [])

        if has_workaround:
            res["dent"] = 1
            res["result"] = "softfail"
            reason = (
                needle_obj.get_property_value("workaround")  # type: ignore[union-attr]
                if hasattr(needle_obj, "get_property_value")
                else "workaround"
            )
            self.record_soft_failure_result(str(reason))
            log.diag(f"needle '{serialized['name']}' is a workaround. The reason is {reason}")

        if failed_needles:
            res["needles"] = [serialize_match(cand) for cand in failed_needles]

        if img is not None:
            fn = result_dir() / str(res["screenshot"])
            img.write_with_thumbnail(fn)

        self.result_value = self.result_value or "ok"
        self.details.append(res)
        return res

    def record_screenfail(  # ruff: ignore[too-many-arguments,too-many-positional-arguments]
        self,
        img: core.Image | None = None,
        needles: list[dict[str, object]] | None = None,
        tags: list[str] | None = None,
        result: str = "fail",
        overall: str | None = None,
        frame: float | None = None,
    ) -> dict[str, object]:
        """Record needle search failure with screenshot and candidates."""
        res: dict[str, object] = {
            "screenshot": self.next_resultname("png"),
            "result": result,
            "frametime": framenumber_to_timerange(frame),
        }
        if needles:
            res["needles"] = [serialize_match(c) for c in needles]
        if tags:
            res["tags"] = list(tags)

        if img is not None:
            fn = result_dir() / str(res["screenshot"])
            img.write_with_thumbnail(fn)

        if overall:
            self.result_value = overall
        self.details.append(res)
        return res

    def take_screenshot(self, res: str | None = None) -> dict[str, object]:
        """Capture screenshot from backend and append to details."""
        status = res or "unk"
        detail = self.record_testresult(status)
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        try:  # ruff: ignore[too-many-statements-in-try-clause]
            rsp = autotest.query_isotovideo("backend_last_screenshot_data")
            if isinstance(rsp, dict) and rsp.get("image"):
                filename = self.next_resultname("png", inc=False)
                _save_backend_screenshot(filename, rsp)
                detail["screenshot"] = filename
                detail["frametime"] = framenumber_to_timerange(rsp.get("frame"))  # type: ignore[arg-type]
        except (RuntimeError, OSError):
            pass

        if not detail.get("screenshot"):
            self.remove_last_result()
        return detail

    def timeout_screenshot(self) -> None:
        """Take screenshot upon timeout."""
        self.timeoutcounter += 1
        self.take_screenshot(f"timeout-{self.timeoutcounter:02d}")

    def capture_filename(self) -> str:
        """Allocate next audio capture filename."""
        if self.wav_fn:
            msg = "audio capture already in progress. Stop it first!\n"
            raise RuntimeError(msg)
        self.recording_number += 1
        fn = f"{self.name}-{self.recording_number:03d}-captured.wav"
        self.wav_fn = fn
        return fn

    def stop_audiocapture(self) -> dict[str, object]:
        """Stop backend audio capture and record artifact detail."""
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        autotest.query_isotovideo("backend_stop_audiocapture")
        res: dict[str, object] = {"audio": self.wav_fn, "result": "unk"}
        self.details.append(res)
        self.wav_fn = None
        return res

    def verify_sound_image(
        self,
        imgpath: str,
        mustmatch: str,
        check: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
    ) -> dict[str, object] | None:
        """Match a captured audio image against a needle and record the outcome."""
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        response = autotest.query_isotovideo("backend_verify_image", {"imgpath": imgpath, "mustmatch": mustmatch})
        rsp = response if isinstance(response, dict) else {}
        img = core.Image.read(imgpath)
        found = rsp.get("found")
        if isinstance(found, dict):
            found = wrap_match(found)
            self.record_screenmatch(img, found, [mustmatch], rsp.get("candidates"))  # type: ignore[arg-type]
            log.fctres(f"found {mustmatch}")
            return found
        log.fctres(f"failed to find {mustmatch}")
        candidates = rsp.get("candidates")
        needles = candidates if isinstance(candidates, list) else None
        if check:
            self.record_screenfail(img=img, needles=needles, tags=[mustmatch], result="unk")
        else:
            self.record_screenfail(img=img, needles=needles, tags=[mustmatch], result="fail", overall="fail")
        return None

    def start(self) -> None:
        """Mark module running and set as current test in autotest."""
        self.running = 1
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        autotest.set_current_test(self)

    def done(self) -> None:
        """Complete test module execution."""
        self.running = 0
        self.result_value = self.result_value or "ok"
        if not self.test_count:
            self.take_screenshot()
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        autotest.set_current_test(None)

    def fail_if_running(self) -> None:
        """Mark test failed if active and clear current test."""
        if self.result_value and not self._result_forced:
            self.result_value = "fail"
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        autotest.set_current_test(None)

    def skip_if_not_running(self) -> None:
        """Mark test skipped if not started."""
        if not self.result_value:
            self.result_value = "skip"
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        autotest.set_current_test(None)

    def compute_test_execution_time(self) -> None:
        """Compute runtime duration in seconds."""
        if self.test_start_time > 0:
            self.execution_time = execution_time(self.test_start_time)
        else:
            self.execution_time = 0.0
        log.diag(f"finished {self.name} {self.category} (runtime: {int(self.execution_time)} s)")

    def run_post_fail(self, msg: str) -> None:
        """Run post fail hook diagnostics and raise termination error."""
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        full_name = f"{self.fullname or self.name} (post fail hook)"
        autotest.query_isotovideo("set_current_test", {"name": self.name, "full_name": full_name})
        hook_start = time.time()
        skip = autoinst_vars.get_var("_SKIP_POST_FAIL_HOOKS")
        if not skip:
            self.post_fail_hook_running = 1
            self.record_resultfile("Post-fail", "Entering post fail hook", result="unk")
            try:
                self.post_fail_hook()
            except Exception as err:  # ruff: ignore[blind-except]
                log.diag(f"post_fail_hook failed: {err}")
                self.record_resultfile("Post fail hook", f"# Failed: {err}", result="fail")
                self.result_value = "fail"
            self.post_fail_hook_running = 0

        self.fail_if_running()
        self.compute_test_execution_time()
        duration = time.time() - hook_start
        log.diag(f"post fail hooks runtime: {int(duration)} s")
        raise RuntimeError(msg)

    def runtest(self) -> None:
        """Execute test lifecycle hooks, test body and failure processing."""
        self.test_start_time = time.time()
        self.start()
        self.flags = self.test_flags()
        died = False
        error_message: str | None = None
        try:
            self.pre_run_hook()
            self.run(self.run_args)
            self.post_run_hook()
        except Exception as err:  # ruff: ignore[blind-except]
            died = True
            error_message = str(err)
            log.diag(traceback.format_exc())
            self.record_resultfile("Test", f"# Test died: {err}", result="fail")
            self.result_value = "fail"

        try:
            self.search_for_expected_serial_failures()
        except Exception as err:  # ruff: ignore[blind-except]
            log.diag(str(err))
            self.record_resultfile("Failed", str(err), result="fail")
            died = True
            error_message = str(err)

        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        ignore_error = False
        if error_message:
            rsp = autotest.pause_on_failure(f"test died: {error_message}")
            if isinstance(rsp, dict) and rsp.get("ignore_failure"):
                log.diag(f"ignoring failure via developer mode: {error_message}")
                ignore_error = True

        if not ignore_error:
            if died:
                self.run_post_fail(f"test {self.name} died")
            elif (self.result_value or "") == "fail":
                self.run_post_fail(f"test {self.name} failed")

        self.compute_test_execution_time()
        self.done()

    def save_test_result(self) -> dict[str, object]:
        """Save results summary JSON file into result directory."""
        res: dict[str, object] = {
            "details": self.details,
            "result": self.result(),
            "dents": self.dents,
            "execution_time": self.execution_time,
        }
        if self.extra_test_results:
            res["extra_test_results"] = self.extra_test_results

        fn = result_dir() / f"result-{self.name}.json"
        fn.write_text(json.dumps(res, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return res

    def get_new_serial_output(self) -> str:  # ruff: ignore[no-self-use]
        """Retrieve new serial console output from backend."""
        global _serial_file_pos  # ruff: ignore[global-statement]
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        rsp = autotest.query_isotovideo("read_serial", {"position": _serial_file_pos})
        if isinstance(rsp, dict):
            _serial_file_pos = int(rsp.get("position", _serial_file_pos))
            return str(rsp.get("serial", ""))
        return ""

    def search_for_expected_serial_failures(self) -> None:
        """Scan serial output for configured error patterns."""
        backend = autoinst_vars.get_var("BACKEND")
        if backend == "qemu":
            self.parse_serial_output_qemu()

    def parse_serial_output_qemu(self) -> None:
        """Match QEMU serial output lines against registered failure tables."""
        serial_text = self.get_new_serial_output()
        die_on_failure = False
        for line in serial_text.splitlines():
            for entry in self.serial_failures:
                pattern = str(entry.get("pattern", ""))
                msg = str(entry.get("message", "Serial failure"))
                fail_type = str(entry.get("type", "soft"))
                if not pattern or pattern not in line:
                    continue
                res_status = "ok" if fail_type == "info" else "fail" if fail_type in {"hard", "fatal"} else "softfail"
                if fail_type in {"hard", "fatal"}:
                    die_on_failure = True
                self.record_resultfile(msg, f"{msg} - Serial error: {line}", result=res_status)
                cur_sev = FAIL_SEVERITY.get(self.result_value or "", 0)
                new_sev = FAIL_SEVERITY.get(res_status, 0)
                if new_sev >= cur_sev:
                    self.result_value = res_status

        if die_on_failure:
            msg = "Got serial hard failure"
            raise RuntimeError(msg)
