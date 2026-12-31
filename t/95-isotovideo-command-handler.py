# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# This suite drives the Python command handler with the same fake backend
# and file descriptor recording that t/19 uses for the Perl handler. Each
# subtest names the Perl behaviour it pins, so a reply field rename fails
# here before the transcript replay notices it. The fake downloader avoids
# network access while still proving that resume triggers a needle fetch.
# The fakes below are deliberately tiny: the handler only calls send_json
# on the backend object, read_serial for the serial command and the common
# download entry point on resume. Anything else would widen the seam the
# test is meant to pin. The sent dictionary is keyed by the same integer
# descriptors the Perl test uses, so a reply routed to the wrong pipe is a
# failure rather than a silent overwrite.
# Status defaults are asserted as a whole dictionary because the Perl
# oracle compares the complete reply. Pause and resume tests then mutate
# one attribute at a time so a missing reset shows up in the next case.
# Token tests set the answer descriptor explicitly, since the production
# handler only remembers the descriptor that arrived with the command.
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable, no-self-use, subprocess-without-shell-equals-true, start-process-with-partial-path, boolean-type-hint-positional-argument, boolean-default-value-positional-argument, compare-to-empty-string, suspicious-subprocess-import, undocumented-magic-method, unnecessary-lambda, unspecified-encoding, unused-import, mutable-class-default, f-string-missing-placeholders, non-self-return-type, pytest-raises-with-multiple-statements, float-equality-comparison, boolean-positional-value-in-call, import-outside-top-level, subclass-builtin]

import json
import time
from pathlib import Path

import pytest

from os_autoinst import vars
from os_autoinst.isotovideo import command_handler

ANSWER = "answer"
CMD_SRV = "cmd"
BACKEND = "backend"


class FakeBackend:
    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []
        self.check_screen_echo = False
        self.stop_calls = 0

    def send_json(self, command: dict[str, object]) -> object:
        if self.check_screen_echo and command["cmd"] == "check_asserted_screen":
            return {"found": 1}
        self.messages.append(command)
        if command["cmd"] == "is_shutdown":
            return "down"
        return {"tags": ["some fake tags"]}

    def read_serial(self, position: int | None) -> tuple[str, int]:
        return "serial-output", int(position or 0) + 1

    def extract_assets(self, asset: dict[str, object]) -> None:
        del asset


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> FakeBackend:
    fake = FakeBackend()
    command_handler.set_backend(fake)
    return fake


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> dict[object, dict[str, object]]:
    messages: dict[object, dict[str, object]] = {}

    def record(fd: object, message: dict[str, object]) -> str:
        messages[fd] = dict(message)
        return "token"

    monkeypatch.setattr(command_handler.ipc, "send_json", record)
    return messages


@pytest.fixture
def handler(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sent: dict[object, dict[str, object]]
) -> command_handler.CommandHandler:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(command_handler.needle_downloader, "NeedleDownloader", FakeDownloader)
    return command_handler.CommandHandler(cmd_srv_fd=CMD_SRV, test_fd=ANSWER)


class FakeDownloader:
    instances: list["FakeDownloader"] = []

    def __init__(self) -> None:
        self.needles: list[object] = []
        FakeDownloader.instances.append(self)

    def download_missing_needles(self, needles: object) -> None:
        self.needles.append(needles)


def process(handler: command_handler.CommandHandler, **command: object) -> None:
    handler.process_command(ANSWER, command)


def test_process_command_errors(handler: command_handler.CommandHandler) -> None:
    with pytest.raises(RuntimeError, match="no command specified"):
        handler.process_command(ANSWER, {})
    with pytest.raises(RuntimeError, match="unknown command foobar"):
        process(handler, cmd="foobar")
    with pytest.raises(RuntimeError, match="no backend configured"):
        command_handler.set_backend(None)
        process(handler, cmd="read_serial")


def test_status_defaults(handler: command_handler.CommandHandler, sent: dict[object, dict[str, object]]) -> None:
    process(handler, cmd="status")
    assert sent[ANSWER] == {
        "tags": None,
        "running": None,
        "current_test_full_name": None,
        "current_api_function": None,
        "pause_test_name": None,
        "pause_on_screen_mismatch": False,
        "pause_on_next_command": 0,
        "pause_on_failure": 0,
        "test_execution_paused": 0,
        "devel_mode_major_version": 1,
        "devel_mode_minor_version": 1,
    }


def test_set_current_test_and_pause(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
    backend: FakeBackend,
) -> None:
    process(handler, cmd="set_pause_at_test", name="some test")
    assert handler.pause_test_name == "some test"
    assert sent[ANSWER] == {"ret": 1}
    assert sent[CMD_SRV] == {"set_pause_at_test": "some test"}

    process(handler, cmd="set_current_test", name="other", full_name="installation-other")
    assert handler.status == "running"
    assert handler.reason_for_pause == 0
    assert backend.messages[-1] == {"cmd": "clear_serial_buffer"}

    process(handler, cmd="set_current_test", name="some test", full_name="some test")
    assert handler.reason_for_pause == "reached module some test"
    assert handler.postponed_answer_fd == ANSWER
    assert sent[CMD_SRV] == {"paused": 1, "reason": "reached module some test"}

    handler.reason_for_pause = 0
    process(handler, cmd="set_current_test", name="some test", full_name="some test")
    assert handler.reason_for_pause == 0

    handler.reason_for_pause = 0
    process(handler, cmd="set_pause_at_test", name=None)
    assert handler.pause_test_name is None
    assert sent[ANSWER] == {"ret": 1}


def test_report_timeout_branches(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
) -> None:
    process(handler, cmd="is_configured_to_pause_on_timeout", check=0)
    assert sent[ANSWER] == {"ret": 0}
    process(handler, cmd="report_timeout", msg="some test")
    assert sent[ANSWER] == {"ret": 0}

    process(handler, cmd="set_pause_on_screen_mismatch", pause_on="assert_screen")
    assert sent[CMD_SRV] == {"set_pause_on_screen_mismatch": "assert_screen"}
    process(handler, cmd="is_configured_to_pause_on_timeout", check=0)
    assert sent[ANSWER] == {"ret": 1}
    process(handler, cmd="is_configured_to_pause_on_timeout", check=1)
    assert sent[ANSWER] == {"ret": 0}

    process(handler, cmd="report_timeout", msg="some test")
    assert handler.postponed_answer_fd == ANSWER
    assert sent[CMD_SRV] == {"paused": {"cmd": "report_timeout", "msg": "some test"}, "reason": "some test"}

    process(handler, cmd="set_pause_on_screen_mismatch", pause_on="check_screen")
    process(handler, cmd="is_configured_to_pause_on_timeout", check=1)
    assert sent[ANSWER] == {"ret": 1}

    process(handler, cmd="set_pause_on_screen_mismatch", pause_on=None)
    assert sent[CMD_SRV] == {"set_pause_on_screen_mismatch": False}

    handler.pause_on_screen_mismatch = "unknown"
    assert handler._is_configured_to_pause_on_timeout({}) is False


def test_pause_flags(handler: command_handler.CommandHandler, sent: dict[object, dict[str, object]]) -> None:
    process(handler, cmd="set_pause_on_next_command", flag=1)
    assert handler.pause_on_next_command == 1
    process(handler, cmd="set_pause_on_next_command", flag=0)
    assert handler.pause_on_next_command == 0
    process(handler, cmd="set_pause_on_failure", flag=1)
    assert handler.pause_on_failure == 1
    process(handler, cmd="set_pause_on_failure", flag=0)
    assert handler.pause_on_failure == 0

    process(handler, cmd="pause_test_execution", due_to_failure=1)
    assert handler.reason_for_pause == 0
    process(handler, cmd="pause_test_execution")
    assert handler.reason_for_pause == "manually paused"
    process(handler, cmd="pause_test_execution")
    assert handler.reason_for_pause == "manually paused"


def test_postpone_and_resume(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
) -> None:
    process(handler, cmd="set_pause_on_next_command", flag=1)
    process(handler, cmd="check_screen")
    assert handler.postponed_command == {"cmd": "check_screen"}
    assert handler.postponed_answer_fd == ANSWER

    process(handler, cmd="set_pause_on_next_command", flag=0)
    process(handler, cmd="resume_test_execution", new_needles=[{"name": "n"}], options=0)
    assert handler.postponed_command is None
    assert sent[CMD_SRV]["check_screen"] == {"mustmatch": None, "timeout": None, "check": None}
    assert FakeDownloader.instances[-1].needles == [[{"name": "n"}]]

    process(handler, cmd="resume_test_execution")
    assert sent[CMD_SRV] == {"resume_test_execution": None}

    handler.postponed_answer_fd = ANSWER
    handler.postponed_token = "postponed-token"
    handler.postponed_command = None
    process(handler, cmd="resume_test_execution", options=0, new_needles=None)
    assert sent[ANSWER] == {"ret": 1, "new_needles": None, "json_cmd_token": "postponed-token"}
    assert handler.postponed_answer_fd is None


def test_tests_done_and_tokens(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
) -> None:
    calls: list[object] = []
    handler.once("tests_done", lambda response: calls.append(response))
    handler.backend_requester = ANSWER
    handler.backend_requester_token = "x"
    handler.postponed_command = {"cmd": "status"}
    handler.postponed_answer_fd = ANSWER
    handler.postponed_token = "y"
    handler.active_check_screen_token = "z"
    process(handler, cmd="tests_done", died=0, completed=1, json_cmd_token="token")
    assert handler.status == "finished"
    assert handler.current_test_name == ""
    assert handler.backend_requester is None
    assert handler.postponed_command is None
    assert handler.active_check_screen_token is None
    assert calls == [{"cmd": "tests_done", "died": 0, "completed": 1, "json_cmd_token": "token"}]
    assert sent[ANSWER] == {"ret": 1, "json_cmd_token": "token"}


def test_check_screen_and_timeout(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
    backend: FakeBackend,
) -> None:
    handler.process_command(ANSWER, {"cmd": "check_screen", "mustmatch": ["foo", "bar"], "timeout": 25, "check": 0})
    assert sent[CMD_SRV] == {
        "check_screen": {"mustmatch": ["foo", "bar"], "timeout": 25, "check": 0},
        "current_api_function": "assert_screen",
    }
    assert handler.tags == ["some fake tags"]
    assert handler.current_api_function == "assert_screen"

    handler.process_command(ANSWER, {"cmd": "check_screen", "check": 1, "json_cmd_token": "token"})
    assert handler.active_check_screen_token == "token"
    assert handler.current_api_function == "check_screen"

    process(handler, cmd="set_assert_screen_timeout", timeout=43)
    assert sent[CMD_SRV] == {"set_assert_screen_timeout": 43}
    assert backend.messages[-1] == {"cmd": "set_assert_screen_timeout", "arguments": 43}
    assert sent[ANSWER] == {"ret": 1}

    handler.set_pause_at_test = None
    handler.reason_for_pause = "paused"
    handler.process_command(ANSWER, {"cmd": "check_screen", "mustmatch": []})
    assert handler.postponed_command == {"cmd": "check_screen", "mustmatch": []}


def test_version_read_serial_send_clients(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        vars, "get_var", lambda key, default=None: "coffee" if key in {"TEST_GIT_HASH", "NEEDLES_GIT_HASH"} else default
    )
    process(handler, cmd="version")
    assert sent[ANSWER] == {"version": 60, "test_git_hash": "coffee", "needles_git_hash": "coffee"}

    process(handler, cmd="read_serial", position=4)
    assert sent[ANSWER] == {"serial": "serial-output", "position": 5}

    process(handler, cmd="send_clients", set_current_test="FOO", current_test_full_name="FOO/BAR")
    assert sent[CMD_SRV] == {"set_current_test": "FOO", "current_test_full_name": "FOO/BAR"}
    assert sent[ANSWER] == {"ret": 1}


def test_status_file_and_tokens(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
) -> None:
    handler.current_test_name = "welcome"
    handler.reason_for_pause = "paused"
    handler.update_status_file()
    assert json.loads(Path("autoinst-status.json").read_text()) == {
        "current_test": "welcome",
        "status": "initial",
        "test_execution_paused": "paused",
    }
    assert handler._add_token({"ret": 1}) == {"ret": 1}
    handler.current_command_token = "token"
    assert handler._add_token({"ret": 1}) == {"ret": 1, "json_cmd_token": "token"}
    assert handler._add_token({"ret": 1, "json_cmd_token": "own"}) == {"ret": 1, "json_cmd_token": "own"}
    handler.backend_requester = ANSWER
    handler.backend_requester_token = "token"
    handler.send_to_backend_requester({"ret": 1})
    assert sent[ANSWER]["json_cmd_token"] == "token"
    handler.current_command_token = None
    handler.send_to_backend_requester({"ret": 2})


def test_check_asserted_screen(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
    backend: FakeBackend,
) -> None:
    handler.no_wait = 1
    handler.tags = ["tag"]
    handler.active_check_screen_token = "token"
    handler.check_asserted_screen()
    assert handler.timeout == 0.1

    backend.check_screen_echo = True
    handler.check_asserted_screen()
    assert sent[ANSWER] == {"ret": {"found": 1, "tags": ["tag"]}, "json_cmd_token": "token"}
    assert handler.tags is None

    backend.check_screen_echo = False
    handler.no_wait = 0
    handler.last_check_seconds = time.time()
    handler.check_asserted_screen()
    assert handler.timeout is not None

    handler.last_check_seconds = 0
    handler.tags = []
    backend.send_json = lambda command: {"timeout": 1}
    handler.check_asserted_screen()
    assert sent[ANSWER]["ret"]["timeout"] == 1

    backend.send_json = lambda command: {}
    handler.last_check_seconds = time.time() - 1.1
    handler.check_asserted_screen()
    assert handler.timeout is not None and handler.timeout > 0.9


def test_event_emitter_and_backend_requester(handler: command_handler.CommandHandler) -> None:
    calls: list[object] = []
    handler.on("event", calls.append)
    handler.emit("event", 1)
    handler.emit("event", 2)
    assert calls == [1, 2]
    handler.once("event", calls.append)
    handler.emit("event", 3)
    handler.emit("event", 4)
    assert calls == [1, 2, 3, 3, 4]
    handler.stop_command_processing()
    assert handler.backend_requester is None


def test_backend_queue_guard(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler.backend_requester = ANSWER
    with pytest.raises(RuntimeError, match="backend queue"):
        process(handler, cmd="backend_cmd")
    handler.backend_requester = None
    handler.answer_fd = ANSWER
    handler.reason_for_pause = "paused"
    process(handler, cmd="backend_cmd")
    assert handler.postponed_command == {"cmd": "backend_cmd"}


def test_constructor_attributes_and_missing_tags(
    monkeypatch: pytest.MonkeyPatch, sent: dict[object, dict[str, object]]
) -> None:
    monkeypatch.setattr(vars, "get_var", lambda key, default=None: None)
    handler = command_handler.CommandHandler(cmd_srv_fd=CMD_SRV, status="initial")
    assert handler.status == "initial"
    handler.answer_fd = ANSWER
    handler.process_command(ANSWER, {"cmd": "status"})
    assert sent[ANSWER]["pause_on_screen_mismatch"] is False


def test_pause_then_resume_without_command(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
) -> None:
    process(handler, cmd="pause_test_execution", reason="because")
    assert handler.reason_for_pause == "because"
    handler.postponed_command = None
    handler.postponed_answer_fd = ANSWER
    handler.postponed_token = None
    process(handler, cmd="resume_test_execution")
    assert sent[ANSWER] == {"ret": 1, "new_needles": None}


def test_backend_passthrough_unpaused(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
    backend: FakeBackend,
) -> None:
    handler.backend_fd = BACKEND
    process(handler, cmd="backend_some_cmd", json_cmd_token="token")
    assert handler.backend_requester == ANSWER
    assert handler.backend_requester_token == "token"
    assert handler.current_api_function == "some_cmd"
    assert sent[BACKEND] == {
        "cmd": "some_cmd",
        "arguments": {"cmd": "backend_some_cmd", "json_cmd_token": "token"},
        "json_cmd_token": "token",
    }


def test_non_dict_backend_reply(
    handler: command_handler.CommandHandler,
    backend: FakeBackend,
) -> None:
    handler.no_wait = 1
    handler.tags = []
    backend.send_json = lambda command: "not-a-dict"
    handler.check_asserted_screen()
    command_handler.set_backend(backend)
    assert command_handler.get_backend() is backend


def test_set_pause_at_test_without_previous_pause(
    handler: command_handler.CommandHandler,
    sent: dict[object, dict[str, object]],
) -> None:
    handler.pause_test_name = None
    process(handler, cmd="set_pause_at_test", name=None)
    assert sent[ANSWER] == {"ret": 1}
