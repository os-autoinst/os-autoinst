# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

import io
from typing import Any
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, lockapi, mmapi, testapi, vars


class DummyHTTPResponse(io.BytesIO):
    def __init__(self, body: bytes, code: int = 200, headers: dict[str, str] | None = None) -> None:
        super().__init__(body)
        self.code = code
        self.headers = headers or {}

    def getcode(self) -> int:
        return self.code


class DummyOpener:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[Any] = []

    def open(self, req: Any, data: Any = None, timeout: Any = None) -> Any:
        self.calls.append(req)
        if not self.responses:
            return DummyHTTPResponse(b"", 200)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def _setup_lockapi_env(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    vars.set_var("OPENQA_URL", "openqa.example.com")
    vars.set_var("JOBTOKEN", "secret-token")
    monkeypatch.setenv("OS_AUTOINST_LOCKAPI_RETRY_COUNT", "2")
    monkeypatch.setenv("OS_AUTOINST_LOCKAPI_RETRY_INTERVAL", "0.001")
    monkeypatch.setenv("OS_AUTOINST_LOCKAPI_POLL_INTERVAL", "0.001")
    monkeypatch.setattr(mmapi, "get_job_info", lambda where: {"settings": {"TEST": "job_1"}})
    mmapi._set_custom_opener(None)
    fake_cur = MagicMock()
    monkeypatch.setattr(autotest, "current_test", fake_cur)
    monkeypatch.setattr(testapi, "record_info", MagicMock())


def test_lockapi_env_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OS_AUTOINST_LOCKAPI_RETRY_COUNT", raising=False)
    monkeypatch.delenv("OS_AUTOINST_LOCKAPI_RETRY_INTERVAL", raising=False)
    monkeypatch.delenv("OS_AUTOINST_LOCKAPI_POLL_INTERVAL", raising=False)
    assert lockapi.get_retry_count() == 7
    assert abs(lockapi.get_retry_interval() - 10.0) < 1e-6
    assert abs(lockapi.get_poll_interval() - 5.0) < 1e-6


def test_try_lock_retries_and_exhaustion(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def fake_api_call_2(*_args: Any, **_kwargs: Any) -> mmapi.Transaction:
        nonlocal calls
        calls += 1
        req = mmapi.Request("http://test")
        res = mmapi.Response(410, b"owner finished")
        return mmapi.Transaction(req, res, None)

    monkeypatch.setattr(mmapi, "api_call_2", fake_api_call_2)
    with pytest.raises(RuntimeError, match="lock owner already finished"):
        lockapi._try_lock("mutex", "lock1", {})
    assert calls == 2


def test_try_lock_error_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_call_conn_err(*_args: Any, **_kwargs: Any) -> mmapi.Transaction:
        req = mmapi.Request("http://test")
        res = mmapi.Response(0, b"")
        return mmapi.Transaction(req, res, {"code": 0, "message": "connection refused"})

    monkeypatch.setattr(mmapi, "api_call_2", fake_call_conn_err)
    assert lockapi._try_lock("mutex", "lock1", {}) is None

    def fake_call_http_err(*_args: Any, **_kwargs: Any) -> mmapi.Transaction:
        req = mmapi.Request("http://test")
        res = mmapi.Response(500, b"")
        return mmapi.Transaction(req, res, {"code": 500, "message": "server error"})

    monkeypatch.setattr(mmapi, "api_call_2", fake_call_http_err)
    assert lockapi._try_lock("mutex", "lock1", {}) is False


def test_try_lock_success_and_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_call_200(*_args: Any, **_kwargs: Any) -> mmapi.Transaction:
        req = mmapi.Request("http://test")
        res = mmapi.Response(200, b"")
        return mmapi.Transaction(req, res, None)

    monkeypatch.setattr(mmapi, "api_call_2", fake_call_200)
    assert lockapi._try_lock("mutex", "lock1", {}) is True

    def fake_call_409(*_args: Any, **_kwargs: Any) -> mmapi.Transaction:
        req = mmapi.Request("http://test")
        res = mmapi.Response(409, b"")
        return mmapi.Transaction(req, res, {"code": 409, "message": "conflict"})

    monkeypatch.setattr(mmapi, "api_call_2", fake_call_409)
    assert lockapi._try_lock("mutex", "lock1", {}) is False


def test_real_lock_action_and_wait_action(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, Any]] = []

    def fake_call_200(method: str, action: str, params: Any = None, *_args: Any) -> mmapi.Transaction:
        calls.append((method, action, params))
        req = mmapi.Request("http://test")
        res = mmapi.Response(200, b"")
        return mmapi.Transaction(req, res, None)

    monkeypatch.setattr(mmapi, "api_call_2", fake_call_200)
    assert lockapi._lock_action("m1", where="parent") is True
    assert lockapi._lock_action("m1", where=None) is True
    assert lockapi._wait_action("b1", where="parent", check_dead_job=1) is True
    assert lockapi._wait_action("b1", where=None, check_dead_job=None) is True
    assert lockapi.barrier_destroy("b1", where=None) is True

    # Assert wire contract: method, action, params
    assert calls[0] == ("post", "mutex/m1", {"action": "lock", "where": "parent"})
    assert calls[1] == ("post", "mutex/m1", {"action": "lock"})
    assert calls[2] == ("post", "barrier/b1", {"where": "parent", "check_dead_job": 1})
    assert calls[3] == ("post", "barrier/b1", {})
    assert calls[4] == ("delete", "barrier/b1", None)


def test_mutex_create_unlock(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RuntimeError, match="missing lock name"):
        lockapi.mutex_create("")
    with pytest.raises(RuntimeError, match="missing lock name"):
        lockapi.mutex_unlock("")

    calls: list[tuple[str, str, Any]] = []

    def fake_api_call_2(method: str, action: str, params: Any = None, *_args: Any) -> mmapi.Transaction:
        calls.append((method, action, params))
        req = mmapi.Request("http://test")
        res = mmapi.Response(200, b"")
        return mmapi.Transaction(req, res, None)

    monkeypatch.setattr(mmapi, "api_call_2", fake_api_call_2)
    assert lockapi.mutex_create("my_mutex")
    assert lockapi.mutex_unlock("my_mutex", where=10)
    assert lockapi.mutex_unlock("my_mutex", where=None)

    assert calls[0] == ("post", "mutex", {"name": "my_mutex"})
    assert calls[1] == ("post", "mutex/my_mutex", {"action": "unlock", "where": 10})
    assert calls[2] == ("post", "mutex/my_mutex", {"action": "unlock"})

    def fake_api_call_err(*_args: Any, **_kwargs: Any) -> mmapi.Transaction:
        req = mmapi.Request("http://test")
        res = mmapi.Response(500, b"")
        return mmapi.Transaction(req, res, {"code": 500, "message": "error"})

    monkeypatch.setattr(mmapi, "api_call_2", fake_api_call_err)
    assert not lockapi.mutex_create("fail_mutex")


def test_lockapi_wire_contract_e2e() -> None:
    # Test through real mmapi with DummyOpener asserting URL, headers, and params
    opener = DummyOpener([DummyHTTPResponse(b"", 200), DummyHTTPResponse(b"", 200)])
    mmapi._set_custom_opener(opener)

    assert lockapi.mutex_create("e2e_mutex")
    assert len(opener.calls) >= 1
    req = opener.calls[0]
    assert req.full_url == "http://openqa.example.com/api/v1/mutex?name=e2e_mutex"
    assert req.headers["X-api-jobtoken"] == "secret-token"
    assert req.get_method() == "POST"


def test_mutex_lock_and_try_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RuntimeError, match="missing lock name"):
        lockapi.mutex_lock("")
    with pytest.raises(RuntimeError, match="missing lock name"):
        lockapi.mutex_try_lock("")

    attempts = [False, True]

    def fake_lock_action(name: str, where: Any = None) -> bool | None:
        return attempts.pop(0)

    monkeypatch.setattr(lockapi, "_lock_action", fake_lock_action)
    assert lockapi.mutex_lock("m1")

    monkeypatch.setattr(lockapi, "_lock_action", lambda name, where=None: None)
    with pytest.raises(RuntimeError, match="failed due to connection error"):
        lockapi.mutex_lock("m1")

    monkeypatch.setattr(lockapi, "_lock_action", lambda name, where=None: True)
    assert lockapi.mutex_try_lock("m1")
    monkeypatch.setattr(lockapi, "_lock_action", lambda name, where=None: None)
    assert not lockapi.mutex_try_lock("m1")


def test_mutex_wait_and_log(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lockapi, "mutex_lock", lambda name, where=None: True)
    monkeypatch.setattr(lockapi, "mutex_unlock", lambda name, where=None: True)

    fake_cur = MagicMock()
    monkeypatch.setattr(autotest, "current_test", fake_cur)
    mock_record_info = MagicMock()
    monkeypatch.setattr(testapi, "record_info", mock_record_info)

    monkeypatch.setattr(mmapi, "get_job_info", lambda where: {"settings": {"TEST": "my_job"}})
    lockapi.mutex_wait("m1", where=12, info="sync point")

    # Unconditional testapi::record_info and remove_last_result
    assert mock_record_info.call_count >= 2
    assert fake_cur.remove_last_result.called

    monkeypatch.setattr(mmapi, "get_job_info", lambda where: {})
    lockapi._log("m2", where=13)

    monkeypatch.setattr(mmapi, "get_job_info", lambda where: None)
    lockapi._log("m3", where=None)


def test_barrier_create_destroy(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RuntimeError, match="missing barrier name"):
        lockapi.barrier_create("")
    with pytest.raises(RuntimeError, match="missing number of barrier task"):
        lockapi.barrier_create("b1", tasks=None)
    with pytest.raises(RuntimeError, match="missing barrier name"):
        lockapi.barrier_destroy("")

    calls: list[tuple[str, str, Any]] = []

    def fake_api_call_2(method: str, action: str, params: Any = None, *_args: Any) -> mmapi.Transaction:
        calls.append((method, action, params))
        req = mmapi.Request("http://test")
        res = mmapi.Response(200, b"")
        return mmapi.Transaction(req, res, None)

    monkeypatch.setattr(mmapi, "api_call_2", fake_api_call_2)
    assert lockapi.barrier_create("b1", tasks=2)
    assert lockapi.barrier_destroy("b1", where=5)

    assert calls[0] == ("post", "barrier", {"name": "b1", "tasks": 2})
    assert calls[1] == ("delete", "barrier/b1", {"where": 5})


def test_barrier_try_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RuntimeError, match="missing barrier name"):
        lockapi.barrier_try_wait("")

    monkeypatch.setattr(lockapi, "_wait_action", lambda name, where=None: True)
    assert lockapi.barrier_try_wait("b1")

    monkeypatch.setattr(lockapi, "_wait_action", lambda name, where=None: None)
    assert not lockapi.barrier_try_wait("b1")


def test_barrier_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RuntimeError, match="missing barrier name"):
        lockapi.barrier_wait({"name": ""})

    attempts = [False, True, True]
    monkeypatch.setattr(lockapi, "_wait_action", lambda *args: attempts.pop(0))
    assert lockapi.barrier_wait({"name": "b1", "where": 1, "check_dead_job": 1, "timeout": 10})

    assert lockapi.barrier_wait("b2", 1, 0, 5)

    monkeypatch.setattr(lockapi, "_wait_action", lambda *args: None)
    with pytest.raises(RuntimeError, match="failed due to connection error"):
        lockapi.barrier_wait("b1")

    poll_attempts = [False, True, False, True]
    monkeypatch.setattr(lockapi, "_wait_action", lambda *args: poll_attempts.pop(0))
    assert lockapi.barrier_wait("b3", None, 0, 10.0)
    assert lockapi.barrier_wait("b4", None, None, None)

    monkeypatch.setattr(lockapi, "_wait_action", lambda *args: False)
    with pytest.raises(RuntimeError, match="timeout after"):
        lockapi.barrier_wait("b1", None, None, 0.001)
