# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-Machine API client matching mmapi.pm."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from os_autoinst import log
from os_autoinst import vars as autoinst_vars

CODES_EXPECTED_BY_DEFAULT: dict[int, int] = {200: 1, 409: 1}
CODES_EXPECTED_BY_MMAPI: dict[int, int] = {200: 1}

HTTP_CLIENT_ERROR = 400
ERR_MISSING_OPTIONS = "Missing mandatory options"
ERR_WAIT_CHILDREN = "Failed to wait for children"
ERR_WAIT_CHILDREN_START = "Failed to wait for children to start"


def get_retry_count() -> int:
    """Return configured or default retry count for MMAPI requests."""
    val = os.environ.get("OS_AUTOINST_MMAPI_RETRY_COUNT")
    return int(val) if val is not None else 30


def get_retry_interval() -> float:
    """Return configured or default retry interval in seconds."""
    val = os.environ.get("OS_AUTOINST_MMAPI_RETRY_INTERVAL")
    return float(val) if val is not None else 10.0


def get_poll_interval() -> float:
    """Return configured or default poll interval in seconds."""
    val = os.environ.get("OS_AUTOINST_MMAPI_POLL_INTERVAL")
    return float(val) if val is not None else 1.0


class Response:
    """HTTP response container matching Mojo::Message::Response."""

    def __init__(self, code: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        """Initialize response with status code, body, and headers."""
        self.code = code
        self.body = body
        self.headers = headers or {}

    def json(self, pointer: str | None = None) -> object:
        """Parse JSON body, optionally looking up a slash-separated key pointer."""
        if not self.body:
            return None
        data = json.loads(self.body.decode("utf-8"))
        if not pointer:
            return data
        parts = [p for p in pointer.split("/") if p]
        curr: object = data
        for part in parts:
            if isinstance(curr, dict):
                curr = curr.get(part)
            else:
                return None
        return curr


class Request:
    """HTTP request container matching Mojo::Message::Request."""

    def __init__(self, url: str, headers: dict[str, str] | None = None) -> None:
        """Initialize request with URL and headers."""
        self.url = url
        self.headers = headers or {}


class Transaction:
    """HTTP transaction container matching Mojo::Transaction::HTTP."""

    def __init__(self, req: Request, res: Response, error: dict[str, object] | None = None) -> None:
        """Initialize transaction with request, response, and optional error dict."""
        self.req = req
        self.res = res
        self.error = error


_custom_opener: urllib.request.OpenerDirector | None = None
_app: object = None


def set_app(app_arg: object) -> None:
    """Set Mojolicious or WSGI app application reference matching mmapi.pm:53."""
    global _app  # ruff: ignore[global-statement]
    _app = app_arg


def _set_custom_opener(opener: urllib.request.OpenerDirector | None) -> None:
    """Set custom urllib opener director for test mocking."""
    global _custom_opener  # ruff: ignore[global-statement]
    _custom_opener = opener


def _execute_request(req: urllib.request.Request) -> Transaction:
    """Execute one urllib request and wrap outcome in a Transaction."""
    request_obj = Request(req.full_url, dict(req.headers))
    opener = _custom_opener or urllib.request.build_opener()
    try:
        with opener.open(req) as resp:
            code = resp.getcode()
            body = resp.read()
            headers = dict(resp.headers)
            err = {"code": code, "message": f"HTTP {code}"} if code >= HTTP_CLIENT_ERROR else None
            return Transaction(request_obj, Response(code, body, headers), err)
    except urllib.error.HTTPError as err:
        code = err.code
        body = err.read()
        headers = dict(err.headers)
        error_info: dict[str, object] = {"code": code, "message": str(err.reason)}
        return Transaction(request_obj, Response(code, body, headers), error_info)
    except (urllib.error.URLError, OSError) as err:
        error_info = {"code": 0, "message": str(err)}
        return Transaction(request_obj, Response(0, b"", {}), error_info)


def handle_api_error(
    tx: Transaction,
    log_ctx: str | None = None,
    expected_codes: dict[int, int] | None = None,
) -> bool:
    """Check if transaction has an unexpected error, logging it if log_ctx is given."""
    err = tx.error
    if not err:
        return False
    url = tx.req.url
    code = err.get("code")
    expected = expected_codes if expected_codes is not None else CODES_EXPECTED_BY_DEFAULT
    if code and expected.get(int(code)):
        return False
    msg = str(err.get("message", ""))
    if url:
        msg = f"{msg}; URL was {url}"
    if log_ctx:
        log_line = f"{log_ctx}: {code} response: {msg}" if code else f"{log_ctx}: Connection error: {msg}"
        log.diag(log_line)
    return True


def api_call_2(
    method: str,
    action: str,
    params: dict[str, object] | None = None,
    expected_codes: dict[int, int] | None = None,
) -> Transaction:
    """Query openQA multi-machine API with retries and return Transaction."""
    host = autoinst_vars.get_var("OPENQA_URL")
    secret = autoinst_vars.get_var("JOBTOKEN")
    if not method or not action or not host or not secret:
        raise RuntimeError(ERR_MISSING_OPTIONS)

    host_str = str(host)
    base_host = host_str if "/" in host_str else f"http://{host_str}"
    base_url = f"{base_host.rstrip('/')}/api/v1/"
    full_url = urllib.parse.urljoin(base_url, action.lstrip("/"))

    if params:
        query_string = urllib.parse.urlencode(params)
        sep = "&" if "?" in full_url else "?"
        full_url = f"{full_url}{sep}{query_string}"

    expected = expected_codes if expected_codes is not None else CODES_EXPECTED_BY_DEFAULT
    tries = max(1, get_retry_count())
    total_tries = tries
    tx: Transaction | None = None

    while tries > 0:
        tries -= 1
        req = urllib.request.Request(full_url, method=method.upper())  # ruff: ignore[suspicious-url-open-usage]
        req.add_header("X-API-JobToken", str(secret))
        tx = _execute_request(req)
        res_code = tx.res.code
        if res_code and expected.get(res_code):
            break
        if tries > 0:
            log.diag(f"api_call_2 failed, retries left: {tries} of {total_tries}")
            time.sleep(get_retry_interval())

    return tx  # type: ignore[return-value]


def api_call(
    method: str,
    action: str,
    params: dict[str, object] | None = None,
    expected_codes: dict[int, int] | None = None,
) -> Response:
    """Query openQA multi-machine API and return Response object."""
    return api_call_2(method, action, params, expected_codes).res


def get_children_by_state(state: str) -> object:
    """Return list of child job IDs in given state."""
    tx = api_call_2("get", f"mm/children/{state}", None, CODES_EXPECTED_BY_MMAPI)
    if handle_api_error(tx, "get_children_by_state", CODES_EXPECTED_BY_MMAPI):
        return None
    return tx.res.json("/jobs")


def get_children() -> object:
    """Return dictionary of child jobs mapping ID to state."""
    tx = api_call_2("get", "mm/children", None, CODES_EXPECTED_BY_MMAPI)
    if handle_api_error(tx, "get_children", CODES_EXPECTED_BY_MMAPI):
        return None
    return tx.res.json("/jobs")


def get_parents() -> object:
    """Return list of parent job IDs."""
    tx = api_call_2("get", "mm/parents", None, CODES_EXPECTED_BY_MMAPI)
    if handle_api_error(tx, "get_parents", CODES_EXPECTED_BY_MMAPI):
        return None
    return tx.res.json("/jobs")


def get_job_info(target_id: int | str) -> object:
    """Return dictionary containing job information for target ID."""
    tx = api_call_2("get", f"jobs/{target_id}", None, CODES_EXPECTED_BY_MMAPI)
    if handle_api_error(tx, "get_job_info", CODES_EXPECTED_BY_MMAPI):
        return None
    return tx.res.json("/job")


def _find_worker(workers: list[object], target_int: int) -> dict[str, object] | None:
    """Find worker dict matching given job target ID."""
    for worker in workers:
        if not isinstance(worker, dict) or not worker.get("jobid"):
            continue
        if target_int != int(worker.get("jobid")):  # type: ignore[arg-type]
            continue
        if not worker.get("host") or worker.get("instance") is None:
            continue
        props = worker.get("properties")
        if isinstance(props, dict) and props.get("JOBTOKEN"):
            return worker
    return None


def get_job_autoinst_url(target_id: int | str) -> str | None:
    """Return URL of os-autoinst webserver for given target job ID."""
    tx = api_call_2("get", "workers", None, CODES_EXPECTED_BY_MMAPI)
    if handle_api_error(tx, "get_job_autoinst_url", CODES_EXPECTED_BY_MMAPI):
        return None

    data = tx.res.json("/workers")
    workers = data if isinstance(data, list) else []
    target_int = int(target_id)
    matched = _find_worker(workers, target_int)
    if matched:
        props = matched["properties"]  # type: ignore[index]
        hostname = props.get("WORKER_HOSTNAME") or matched.get("host")  # type: ignore[union-attr]
        token = props.get("JOBTOKEN")  # type: ignore[union-attr]
        workerport = int(matched["instance"]) * 10 + 20002 + 1  # type: ignore[index]
        return f"http://{hostname}:{workerport}/{token}"

    log.diag(f"get_job_autoinst_url: No worker info for job {target_id} available.")
    return None


def get_job_autoinst_vars(target_id: int | str) -> object:
    """Return dictionary containing runtime variables of job target ID."""
    url = get_job_autoinst_url(target_id)
    if not url:
        return None

    target_url = f"{url.rstrip('/')}/vars"
    req = urllib.request.Request(target_url, method="GET")  # ruff: ignore[suspicious-url-open-usage]
    tx = _execute_request(req)
    if handle_api_error(tx, "get_job_autoinst_vars", CODES_EXPECTED_BY_MMAPI):
        return None
    return tx.res.json("/vars")


def wait_for_children() -> None:
    """Wait while any scheduled or running children exist."""
    while True:
        children = get_children()
        if children is None or not isinstance(children, dict):
            raise RuntimeError(ERR_WAIT_CHILDREN)
        active = sum(1 for state in children.values() if state not in {"done", "cancelled"})
        log.diag(f"Waiting for {active} jobs to finish")
        if not active:
            break
        time.sleep(get_poll_interval())


def wait_for_children_to_start() -> None:
    """Wait while any scheduled children have not started."""
    while True:
        children = get_children()
        if children is None or not isinstance(children, dict):
            raise RuntimeError(ERR_WAIT_CHILDREN_START)
        active = sum(1 for state in children.values() if state not in {"done", "cancelled", "running"})
        log.diag(f"Waiting for {active} jobs to start")
        if not active:
            break
        time.sleep(get_poll_interval())


def get_current_job_id() -> object:
    """Query openQA API to retrieve the current job ID."""
    tx = api_call_2("get", "whoami", None, CODES_EXPECTED_BY_MMAPI)
    if handle_api_error(tx, "whoami", CODES_EXPECTED_BY_MMAPI):
        return None
    return tx.res.json("/id")
