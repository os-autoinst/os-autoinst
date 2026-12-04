# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Synchronization API client matching lockapi.pm."""

from __future__ import annotations

import os
import time

from os_autoinst import log, mmapi

ONE_MINUTE = 60
HTTP_OK = 200
HTTP_CONFLICT = 409
HTTP_GONE = 410

ERR_MISSING_LOCK = "missing lock name"
ERR_MISSING_BARRIER = "missing barrier name"
ERR_MISSING_TASKS = "missing number of barrier task"
ARG_INDEX_NAME = 0
ARG_INDEX_WHERE = 1
ARG_INDEX_CHECK_DEAD = 2
ARG_INDEX_TIMEOUT = 3


def get_retry_count() -> int:
    """Return configured or default retry count for lock operations."""
    val = os.environ.get("OS_AUTOINST_LOCKAPI_RETRY_COUNT")
    return int(val) if val is not None else 7


def get_retry_interval() -> float:
    """Return configured or default retry interval in seconds."""
    val = os.environ.get("OS_AUTOINST_LOCKAPI_RETRY_INTERVAL")
    return float(val) if val is not None else 10.0


def get_poll_interval() -> float:
    """Return configured or default poll interval in seconds."""
    val = os.environ.get("OS_AUTOINST_LOCKAPI_POLL_INTERVAL")
    return float(val) if val is not None else 5.0


def _try_lock(lock_type: str, name: str, param: dict[str, object]) -> bool | None:
    """Attempt to acquire a lock, returning True, False, or None on network error."""
    log_ctx = f"acquiring {lock_type} '{name}'"
    expected_return_codes = {HTTP_OK: 1, HTTP_CONFLICT: 1, HTTP_GONE: 1}
    retry_count = get_retry_count()

    for attempt in range(1, retry_count + 1):
        tx = mmapi.api_call_2("post", f"{lock_type}/{name}", param, expected_return_codes)
        code = tx.res.code
        if mmapi.handle_api_error(tx, log_ctx, expected_return_codes):
            if not code:
                return None
            return False
        if code == HTTP_OK:
            return True
        if code == HTTP_CONFLICT:
            return False

        log.fctinfo(f"Retry {attempt} of {retry_count}")
        time.sleep(get_retry_interval())

    msg = f"{log_ctx}: lock owner already finished"
    raise RuntimeError(msg)


def _lock_action(name: str, where: int | str | None = None) -> bool | None:
    """Prepare and execute mutex lock action."""
    param: dict[str, object] = {"action": "lock"}
    if where:
        param["where"] = where
    return _try_lock("mutex", name, param)


def _log(
    name: str,
    where: int | str | None = None,
    info: str | None = None,
    amend: float | None = None,
) -> None:
    """Log informational record for mutex or barrier wait states."""
    if where:
        data = mmapi.get_job_info(where)
        job_info = data if isinstance(data, dict) else {}
        settings = job_info.get("settings")
        test_setting = settings.get("TEST", "?") if isinstance(settings, dict) else "?"
        job = f"{test_setting} #{where}"
    else:
        job = "parent job"

    msg = f"Wait for {name} (on {job})"
    if info:
        msg = f"{msg} - {info}"
    subject = "Paused"

    if amend is not None:
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        autotest.current_test.remove_last_result()  # type: ignore[union-attr]
        mins = int(amend // ONE_MINUTE)
        secs = int(amend % ONE_MINUTE)
        subject = f"{subject} {mins}m{secs}s"

    from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

    testapi.record_info(subject, msg)


def _api_call_with_logging_and_error_handling(
    log_ctx: str,
    method: str,
    action: str,
    params: dict[str, object] | None,
    expected_codes: dict[int, int] | None = None,
) -> bool:
    """Issue API call with diagnostics logging and error handling."""
    log.diag(log_ctx)
    tx = mmapi.api_call_2(method, action, params, expected_codes)
    if mmapi.handle_api_error(tx, log_ctx, expected_codes):
        return False
    return tx.res.code == HTTP_OK


def mutex_lock(name: str, where: int | str | None = None) -> bool:
    """Block until mutex is acquired."""
    if not name:
        raise RuntimeError(ERR_MISSING_LOCK)
    log.diag(f"mutex lock '{name}'")
    poll_interval = get_poll_interval()
    while True:
        res = _lock_action(name, where)
        if res:
            return True
        if res is None:
            msg = f"mutex lock '{name}' failed due to connection error"
            raise RuntimeError(msg)
        log.diag(f"mutex lock '{name}' unavailable, sleeping {poll_interval} seconds")
        time.sleep(poll_interval)


def mutex_try_lock(name: str, where: int | str | None = None, *_args: object) -> bool:
    """Try to acquire mutex once without blocking, returning False on conflict or failure."""
    if not name:
        raise RuntimeError(ERR_MISSING_LOCK)
    log.diag(f"mutex try lock '{name}'")
    res = _lock_action(name, where)
    return bool(res) if res is not None else False


def mutex_unlock(name: str, where: int | str | None = None) -> bool:
    """Release acquired mutex."""
    if not name:
        raise RuntimeError(ERR_MISSING_LOCK)
    param: dict[str, object] = {"action": "unlock"}
    if where:
        param["where"] = where
    return _api_call_with_logging_and_error_handling(f"mutex unlock '{name}'", "post", f"mutex/{name}", param)


def mutex_create(name: str, *_args: object) -> bool:
    """Create a new mutex by name."""
    if not name:
        raise RuntimeError(ERR_MISSING_LOCK)
    return _api_call_with_logging_and_error_handling(f"mutex create '{name}'", "post", "mutex", {"name": name})


def mutex_wait(name: str, where: int | str | None = None, info: str | None = None) -> None:
    """Wait for mutex by acquiring and immediately releasing it."""
    _log(name, where=where, info=info)
    start = time.time()
    mutex_lock(name, where)
    mutex_unlock(name, where)
    _log(name, where=where, info=info, amend=time.time() - start)


def barrier_create(name: str, tasks: int | None = None, *_args: object) -> bool:
    """Create a barrier with target task count."""
    if not name:
        raise RuntimeError(ERR_MISSING_BARRIER)
    if not tasks:
        raise RuntimeError(ERR_MISSING_TASKS)
    return _api_call_with_logging_and_error_handling(
        f"barrier create '{name}' for {tasks} tasks",
        "post",
        "barrier",
        {"name": name, "tasks": tasks},
    )


def _wait_action(
    name: str,
    where: int | str | None = None,
    check_dead_job: int | None = None,
) -> bool | None:
    """Execute barrier try-wait action against openQA."""
    param: dict[str, object] = {}
    if where:
        param["where"] = where
    if check_dead_job is not None:
        param["check_dead_job"] = check_dead_job
    return _try_lock("barrier", name, param)


def barrier_try_wait(name: str, where: int | str | None = None, *_args: object) -> bool:
    """Try to pass barrier once without blocking."""
    if not name:
        raise RuntimeError(ERR_MISSING_BARRIER)
    log.diag(f"barrier try wait '{name}'")
    res = _wait_action(name, where)
    return bool(res) if res is not None else False


def barrier_wait(*args: object, **kwargs: object) -> bool:
    """Wait until all tasks arrive at the barrier, or timeout occurs."""
    if len(args) == 1 and isinstance(args[0], dict):
        d = args[0]
        name = d.get("name")
        where = d.get("where")
        check_dead_job = d.get("check_dead_job")
        timeout = d.get("timeout")
    else:
        name = args[ARG_INDEX_NAME] if len(args) > ARG_INDEX_NAME else kwargs.get("name")
        where = args[ARG_INDEX_WHERE] if len(args) > ARG_INDEX_WHERE else kwargs.get("where")
        check_dead_job = (
            args[ARG_INDEX_CHECK_DEAD] if len(args) > ARG_INDEX_CHECK_DEAD else kwargs.get("check_dead_job")
        )
        timeout = args[ARG_INDEX_TIMEOUT] if len(args) > ARG_INDEX_TIMEOUT else kwargs.get("timeout")

    check_dead_val = 1 if (isinstance(check_dead_job, (int, float)) and check_dead_job) else 0
    timeout_val = float(timeout) if (isinstance(timeout, (int, float)) and timeout >= 0) else -1.0

    if not name:
        raise RuntimeError(ERR_MISSING_BARRIER)
    name_str = str(name)
    log.diag(f"barrier wait '{name_str}'")

    _log(name_str, where=where)  # type: ignore[arg-type]
    start = time.time()
    while True:
        res = _wait_action(name_str, where, check_dead_val)  # type: ignore[arg-type]
        if res:
            _log(name_str, where=where, amend=time.time() - start)  # type: ignore[arg-type]
            return True
        if res is None:
            msg = f"barrier '{name_str}' wait failed due to connection error"
            raise RuntimeError(msg)

        poll_interval = get_poll_interval()
        if timeout_val >= 0:
            elapsed = time.time() - start
            if elapsed >= timeout_val:
                msg = f"barrier '{name_str}' timeout after {elapsed} seconds"
                raise RuntimeError(msg)
            poll_interval = min(timeout_val - elapsed, poll_interval)

        log.diag(f"barrier '{name_str}' not released, sleeping {poll_interval} seconds")
        time.sleep(poll_interval)


def barrier_destroy(name: str, where: int | str | None = None) -> bool:
    """Destroy an existing barrier."""
    if not name:
        raise RuntimeError(ERR_MISSING_BARRIER)
    param: dict[str, object] | None = {"where": where} if where else None
    return _api_call_with_logging_and_error_handling(
        f"barrier destroy '{name}'",
        "delete",
        f"barrier/{name}",
        param,
        {HTTP_OK: 1},
    )
