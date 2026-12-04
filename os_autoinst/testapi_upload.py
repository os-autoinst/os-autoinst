# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Log and asset upload plus result log parsing matching testapi.pm."""

from __future__ import annotations

from pathlib import Path

from os_autoinst import autotest, log
from os_autoinst.testapi_input import assert_script_run, script_run, type_string
from os_autoinst.testapi_records import record_info
from os_autoinst.testapi_vars import DEFAULT_TIMEOUT, TIMEOUT_INCREASE, autoinst_url, get_serialdev, get_var


def _show_curl_progress_meter() -> str:
    """Return the curl option that meters progress onto the serial device."""
    if get_var("UPLOAD_METER"):
        return f"-o /dev/{get_serialdev()} "
    return ""


def upload_logs(file: str | Path, **args: object) -> str | None:
    """Upload a log file from the SUT and return the upload name."""
    failok = args.get("failok") or 0
    timeout = args.get("timeout") or DEFAULT_TIMEOUT
    if get_var("OFFLINE_SUT"):
        record_info("upload skipped", f"Skipped uploading log file '{file}' as we are offline")
        return None
    log.log_call("file", str(file), "failok", failok, "timeout", timeout)
    basename = Path(str(file)).name

    current = autotest.get_current_test()
    upname = str(args.get("log_name") or f"{getattr(current, 'name', '')}-{basename}")
    command = f"curl --form upload=@{file} --form upname={upname} "
    if failok:
        command += f"--max-time {timeout} "
        timeout = float(timeout) + TIMEOUT_INCREASE  # type: ignore[arg-type]
    command += _show_curl_progress_meter()
    command += autoinst_url(f"/uploadlog/{basename}")
    if failok:
        script_run(command, timeout)
    else:
        assert_script_run(command, timeout)
    return upname


def upload_asset(file: str | Path, public: object = None, nocheck: object = None) -> object:
    """Upload an asset from the SUT, optionally public and without a check."""
    if get_var("OFFLINE_SUT"):
        record_info("upload skipped", f"Skipped uploading asset '{file}' as we are offline")
        return None
    log.log_call("file", str(file), "public", public, "nocheck", nocheck)
    command = f"curl --form upload=@{file} "
    if public:
        command += "--form target=assets_public "
    command += _show_curl_progress_meter()
    command += autoinst_url(f"/upload_asset/{Path(str(file)).name}")
    if nocheck:
        type_string(f"{command}\n")
        return None
    return assert_script_run(command)


def _parse_junit(path: Path) -> list[dict[str, object]]:
    """Parse a JUnit XML file into openQA extra test results."""
    from xml.etree import ElementTree as ET  # ruff: ignore[import-outside-top-level,suspicious-xml-etree-import]

    try:
        root = ET.parse(path).getroot()  # ruff: ignore[suspicious-xml-element-tree-usage]
    except (ET.ParseError, OSError) as err:
        msg = f"Could not parse {path}: {err}"
        raise RuntimeError(msg) from err
    results: list[dict[str, object]] = []
    for case in root.iter("testcase"):
        tags = {child.tag for child in case}
        result = "fail" if tags & {"failure", "error"} else "skipped" if "skipped" in tags else "ok"
        entry: dict[str, object] = {
            "name": case.get("name") or "",
            "script": case.get("classname") or case.get("file") or path.name,
            "result": result,
        }
        if case.get("time") is not None:
            entry["run_time"] = case.get("time")
        results.append(entry)
    return results


def parse_junit_log(path: str | Path) -> None:
    """Upload a JUnit log and register the per-suite results."""
    parse_extra_log("JUnit", path)


def parse_extra_log(format_name: str, file: str | Path, **args: object) -> None:
    """Upload a result log and register its per-suite results."""
    if format_name not in {"JUnit", "XUnit"}:
        msg = f"unsupported log format {format_name}"
        raise RuntimeError(msg)
    upname = upload_logs(file, **args)
    if upname is None:
        return
    uploaded = Path("ulogs") / upname
    path = uploaded if uploaded.is_file() else Path(str(file))

    current = autotest.get_current_test()
    if current:
        current.register_extra_test_results(_parse_junit(path))
