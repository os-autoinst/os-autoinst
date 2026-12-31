# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

import io
import urllib.error
import urllib.request
from typing import Any

import pytest

from os_autoinst import mmapi, vars


class DummyHTTPResponse(io.BytesIO):
    def __init__(self, body: bytes, code: int = 200, headers: dict[str, str] | None = None) -> None:
        super().__init__(body)
        self.code = code
        self.headers = headers or {}

    def getcode(self) -> int:
        return self.code


class DummyOpener(urllib.request.OpenerDirector):
    def __init__(self, responses: list[Any]) -> None:
        super().__init__()
        self.responses = list(responses)
        self.calls: list[urllib.request.Request] = []

    def open(self, fullurl: Any, data: Any = None, timeout: Any = None) -> Any:
        req = fullurl if isinstance(fullurl, urllib.request.Request) else urllib.request.Request(fullurl)
        self.calls.append(req)
        if not self.responses:
            raise urllib.error.URLError("no dummy response")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def _setup_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    vars.set_var("OPENQA_URL", "openqa.example.com")
    vars.set_var("JOBTOKEN", "secret-token")
    monkeypatch.setenv("OS_AUTOINST_MMAPI_RETRY_COUNT", "2")
    monkeypatch.setenv("OS_AUTOINST_MMAPI_RETRY_INTERVAL", "0.001")
    monkeypatch.setenv("OS_AUTOINST_MMAPI_POLL_INTERVAL", "0.001")
    mmapi._set_custom_opener(None)


def test_env_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OS_AUTOINST_MMAPI_RETRY_COUNT", raising=False)
    monkeypatch.delenv("OS_AUTOINST_MMAPI_RETRY_INTERVAL", raising=False)
    monkeypatch.delenv("OS_AUTOINST_MMAPI_POLL_INTERVAL", raising=False)
    assert mmapi.get_retry_count() == 30
    assert abs(mmapi.get_retry_interval() - 10.0) < 1e-6
    assert abs(mmapi.get_poll_interval() - 1.0) < 1e-6


def test_response_and_transaction() -> None:
    res_empty = mmapi.Response(204, b"")
    assert res_empty.json() is None

    res = mmapi.Response(200, b'{"jobs": [1, 2], "nested": {"val": 42}}')
    assert res.json() == {"jobs": [1, 2], "nested": {"val": 42}}
    assert res.json("/jobs") == [1, 2]
    assert res.json("/nested/val") == 42
    assert res.json("/nonexistent") is None
    assert res.json("/nested/val/bad") is None

    req = mmapi.Request("http://test", {"X-Token": "123"})
    tx = mmapi.Transaction(req, res)
    assert tx.req.url == "http://test"
    assert tx.res.code == 200
    assert tx.error is None


def test_handle_api_error() -> None:
    req = mmapi.Request("http://test")
    res = mmapi.Response(200, b"")
    tx_ok = mmapi.Transaction(req, res)
    assert not mmapi.handle_api_error(tx_ok)

    tx_expected = mmapi.Transaction(req, mmapi.Response(409, b""), {"code": 409, "message": "conflict"})
    assert not mmapi.handle_api_error(tx_expected)

    tx_err_code = mmapi.Transaction(req, mmapi.Response(500, b""), {"code": 500, "message": "server error"})
    assert mmapi.handle_api_error(tx_err_code, "test_ctx")

    tx_err_conn = mmapi.Transaction(req, mmapi.Response(0, b""), {"code": 0, "message": "connection refused"})
    assert mmapi.handle_api_error(tx_err_conn, "test_ctx")

    req_nourl = mmapi.Request("")
    tx_nourl = mmapi.Transaction(req_nourl, mmapi.Response(500, b""), {"code": 500, "message": "server error"})
    assert mmapi.handle_api_error(tx_nourl, None)


def test_api_call_mandatory_options() -> None:
    vars.clear_vars()
    with pytest.raises(RuntimeError, match="Missing mandatory options"):
        mmapi.api_call_2("get", "test")


def test_set_app() -> None:
    mmapi.set_app("dummy_app")
    assert mmapi._app == "dummy_app"
    mmapi.set_app(None)


def test_api_call_success_and_retries() -> None:
    opener = DummyOpener([
        urllib.error.HTTPError("http://u", 500, "error", {}, io.BytesIO(b"err")),
        DummyHTTPResponse(b'{"jobs": [1]}', 200),
        DummyHTTPResponse(b"{}", 200),
    ])
    mmapi._set_custom_opener(opener)

    vars.set_var("OPENQA_URL", "http://openqa.example.com/subpath/")
    tx = mmapi.api_call_2("get", "jobs?existing=1", {"extra": "2"})
    assert tx.res.code == 200
    assert tx.res.json() == {"jobs": [1]}

    res = mmapi.api_call("get", "jobs")
    assert res.code == 200

    # Assert wire contract
    assert len(opener.calls) == 3
    first_call = opener.calls[0]
    assert first_call.full_url == "http://openqa.example.com/subpath/api/v1/jobs?existing=1&extra=2"
    assert first_call.headers["X-api-jobtoken"] == "secret-token"
    assert first_call.get_method() == "GET"


def test_find_worker_branches() -> None:
    workers: list[object] = [
        "not_a_dict",
        {"no_jobid": 1},
        {"jobid": 100, "host": "", "instance": 1},
        {"jobid": 100, "host": "h", "instance": None},
        {"jobid": 100, "host": "h", "instance": 1, "properties": "not_a_dict"},
        {"jobid": 100, "host": "h", "instance": 1, "properties": {"no_token": 1}},
    ]
    assert mmapi._find_worker(workers, 100) is None


def test_api_call_connection_error() -> None:
    opener = DummyOpener([
        urllib.error.URLError("connection failed"),
        urllib.error.URLError("connection failed"),
    ])
    mmapi._set_custom_opener(opener)

    tx = mmapi.api_call_2("get", "test")
    assert tx.res.code == 0
    assert tx.error is not None
    assert "connection failed" in tx.error["message"]


def test_get_children_and_parents() -> None:
    opener = DummyOpener([
        DummyHTTPResponse(b'{"jobs": [10, 20]}', 200),
        DummyHTTPResponse(b'{"jobs": {"1": "running"}}', 200),
        DummyHTTPResponse(b'{"jobs": [1]}', 200),
        DummyHTTPResponse(b"err", 500),
        DummyHTTPResponse(b"err", 500),
        DummyHTTPResponse(b"err", 500),
        DummyHTTPResponse(b"err", 500),
        DummyHTTPResponse(b"err", 500),
        DummyHTTPResponse(b"err", 500),
    ])
    mmapi._set_custom_opener(opener)

    assert mmapi.get_children_by_state("done") == [10, 20]
    assert mmapi.get_children() == {"1": "running"}
    assert mmapi.get_parents() == [1]

    assert mmapi.get_children_by_state("done") is None
    assert mmapi.get_children() is None
    assert mmapi.get_parents() is None


def test_get_job_info_and_id() -> None:
    opener = DummyOpener([
        DummyHTTPResponse(b'{"job": {"id": 100, "name": "test"}}', 200),
        DummyHTTPResponse(b"err", 500),
        DummyHTTPResponse(b"err", 500),
        DummyHTTPResponse(b'{"id": 42}', 200),
        DummyHTTPResponse(b"err", 500),
        DummyHTTPResponse(b"err", 500),
    ])
    mmapi._set_custom_opener(opener)

    assert mmapi.get_job_info(100) == {"id": 100, "name": "test"}
    assert mmapi.get_job_info(100) is None
    assert mmapi.get_current_job_id() == 42
    assert mmapi.get_current_job_id() is None


def test_get_job_autoinst_url_and_vars() -> None:
    workers_payload = b"""{
        "workers": [
            {
                "jobid": 101,
                "host": "worker1.lan",
                "instance": 2,
                "properties": {
                    "JOBTOKEN": "tok1",
                    "WORKER_HOSTNAME": "custom-host"
                }
            },
            {
                "jobid": 102,
                "host": "worker2.lan",
                "instance": 1,
                "properties": {
                    "JOBTOKEN": "tok2"
                }
            }
        ]
    }"""
    opener = DummyOpener([
        DummyHTTPResponse(workers_payload, 200),
        DummyHTTPResponse(workers_payload, 200),
        DummyHTTPResponse(workers_payload, 200),
        DummyHTTPResponse(b'{"vars": {"DESKTOP": "gnome"}}', 200),
        DummyHTTPResponse(workers_payload, 200),
        DummyHTTPResponse(workers_payload, 200),
        DummyHTTPResponse(workers_payload, 200),
        DummyHTTPResponse(b"err", 500),
        DummyHTTPResponse(b"err", 500),
    ])
    mmapi._set_custom_opener(opener)

    url1 = mmapi.get_job_autoinst_url(101)
    assert url1 == "http://custom-host:20023/tok1"

    url2 = mmapi.get_job_autoinst_url(102)
    assert url2 == "http://worker2.lan:20013/tok2"

    vars1 = mmapi.get_job_autoinst_vars(101)
    assert vars1 == {"DESKTOP": "gnome"}

    assert mmapi.get_job_autoinst_url(999) is None
    assert mmapi.get_job_autoinst_vars(999) is None
    assert mmapi.get_job_autoinst_vars(101) is None

    opener_err = DummyOpener([DummyHTTPResponse(b"err", 500), DummyHTTPResponse(b"err", 500)])
    mmapi._set_custom_opener(opener_err)
    assert mmapi.get_job_autoinst_url(101) is None


def test_wait_for_children() -> None:
    opener = DummyOpener([
        DummyHTTPResponse(b'{"jobs": {"1": "running", "2": "scheduled"}}', 200),
        DummyHTTPResponse(b'{"jobs": {"1": "done", "2": "cancelled"}}', 200),
    ])
    mmapi._set_custom_opener(opener)
    mmapi.wait_for_children()

    opener_fail = DummyOpener([DummyHTTPResponse(b"err", 500)])
    mmapi._set_custom_opener(opener_fail)
    with pytest.raises(RuntimeError, match="Failed to wait for children"):
        mmapi.wait_for_children()


def test_wait_for_children_to_start() -> None:
    opener = DummyOpener([
        DummyHTTPResponse(b'{"jobs": {"1": "scheduled"}}', 200),
        DummyHTTPResponse(b'{"jobs": {"1": "running"}}', 200),
    ])
    mmapi._set_custom_opener(opener)
    mmapi.wait_for_children_to_start()

    opener_fail = DummyOpener([DummyHTTPResponse(b"err", 500)])
    mmapi._set_custom_opener(opener_fail)
    with pytest.raises(RuntimeError, match="Failed to wait for children to start"):
        mmapi.wait_for_children_to_start()
