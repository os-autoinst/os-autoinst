# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Result recording, distribution hooks and data helpers matching testapi.pm."""

from __future__ import annotations

from pathlib import Path

from os_autoinst import autotest, log
from os_autoinst import vars as autoinst_vars

OPTION_PAIR_LENGTH = 2


def record_soft_failure(reason: str | None = None) -> None:
    """Record soft failure in active test module."""
    log.log_call("reason", reason)
    cur = autotest.get_current_test()
    if cur:
        cur.record_soft_failure_result(reason)


def force_soft_failure(reason: str | None = None) -> None:
    """Record forced soft failure overriding prior fail state."""
    log.log_call("reason", reason)
    cur = autotest.get_current_test()
    if cur:
        cur.record_soft_failure_result(reason, force_status=True)


def _record_info_options(args: tuple[object, ...], kwargs: dict[str, object]) -> dict[str, object]:
    """Merge the keyword and legacy name/value forms accepted by testapi.pm."""
    options = dict(kwargs)
    values = list(args)
    if len(values) == 1 and isinstance(values[0], dict):
        options = {**values[0], **options}
    elif len(values) == 1 and isinstance(values[0], (list, tuple)):
        pairs = values[0]
        if pairs and all(isinstance(pair, (list, tuple)) and len(pair) == OPTION_PAIR_LENGTH for pair in pairs):
            options = {**dict(pairs), **options}
        else:
            options = _record_info_options(tuple(pairs), options)
    else:
        if len(values) % 2:
            msg = "record_info expects name/value pairs after the output"
            raise TypeError(msg)
        options = {**dict(zip(values[0::2], values[1::2], strict=True)), **options}
    return options


def _record_text(value: object) -> str:
    """Stringify a Perl scalar the way legacy ``record_info`` writes it."""
    return "" if value is None else str(value)


def record_info(title: str, text: str | None = None, *args: object, **kwargs: object) -> None:
    """Record informational result file in active test module."""
    options = _record_info_options(args, kwargs)
    status = options.pop("result", None) or "ok"
    if status not in {"ok", "fail", "softfail"}:
        msg = f"unsupported $result '{status}'"
        raise RuntimeError(msg)
    resultname = options.pop("resultname", None)
    output = _record_text(text)
    logged: list[object] = ["title", title, "output", output, "result", status]
    if resultname is not None:
        logged.extend(["resultname", resultname])
    log.log_call(*logged)
    cur = autotest.get_current_test()
    if cur:
        cur.record_resultfile(title, output, result=status, resultname=resultname)


def become_root() -> None:
    """Delegate root elevation to active distribution."""
    autotest.get_distri().become_root()


def become_user(user: str) -> None:
    """Delegate user switch to active distribution."""
    autotest.get_distri().become_user(user)


def x11_start_program(*args: object, **kwargs: object) -> None:
    """Delegate GUI program startup to active distribution."""
    autotest.get_distri().x11_start_program(*args, **kwargs)


def ensure_installed(*args: str) -> None:
    """Delegate package installation to active distribution."""
    autotest.get_distri().ensure_installed(*args)


def save_tmp_file(filename: str, content: str) -> str:
    """Save a temporary file under the command server's hashed name."""
    from os_autoinst.testapi_vars import hashed_string  # ruff: ignore[import-outside-top-level]

    path = Path(hashed_string(filename))
    path.write_text(content, encoding="utf-8")
    return str(path)


def get_test_data(filename: str) -> str:
    """Read content from CASEDIR or test data file."""
    casedir = autoinst_vars.get_var("CASEDIR") or ""
    path = Path(str(casedir)) / "data" / filename
    if not path.is_file():
        path = Path("t/data") / filename
    return path.read_text(encoding="utf-8")
