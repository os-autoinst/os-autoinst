# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# The Perl handler is a Mojo event emitter with a local command token.
# Every handler below mirrors the Perl argument names and reply fields.
# Tokens are restored around each dispatch so an interleaved reply keeps
# the token of the command that asked for it. A postponed command carries
# the token of the command that paused, which is why the reply path swaps
# the active token instead of reading the newest command. The status file
# is canonical and pretty because openQA reads it while a job is paused.
# Backend traffic goes through the driver protocol so no handler reaches
# into a backend object. Screen assertions keep their tags and timeout
# between polls so the runner can call check_asserted_screen in its loop.
"""Command loop of isotovideo, ported from ``OpenQA/Isotovideo/CommandHandler.pm``."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from os_autoinst import ipc, log
from os_autoinst import vars as runtime_vars
from os_autoinst.commands_protocol import DEVELOPER_MODE_MAJOR_VERSION, DEVELOPER_MODE_MINOR_VERSION, INTERFACE_VERSION
from os_autoinst.isotovideo import needle_downloader

AUTOINST_STATUSFILE = "autoinst-status.json"
ERR_NO_COMMAND = "isotovideo: no command specified"
ERR_UNKNOWN_COMMAND = "isotovideo: unknown command "
ERR_BACKEND_QUEUE = "isotovideo: we need to implement a backend queue"
DEFAULT_UNKNOWN_DELTA = 100
CHECK_DELTA_LIMIT = 0.05
ERR_NO_BACKEND = "isotovideo: no backend configured"
EVENT_CALLBACK = Callable[..., None]


class Backend(Protocol):
    """Backend operations the command handler drives."""

    def send_json(self, data: dict[str, object]) -> object:
        """Send one command to the backend and return its reply."""
        ...

    def read_serial(self, position: int | None) -> tuple[str, int]:
        """Return serial output since position and the new position."""
        ...

    def extract_assets(self, asset: dict[str, object]) -> object:
        """Ask the backend to extract one generated asset."""
        ...


_backend: Backend | None = None


def set_backend(backend: Backend | None) -> None:
    """Register the backend used for direct command-handler calls."""
    global _backend  # ruff: ignore[global-statement]
    _backend = backend


def registered_backend() -> Backend | None:
    """Return the registered backend, or None when this process does not own one."""
    return _backend


def get_backend() -> Backend:
    """Return the registered backend or fail when none is configured."""
    return _require_backend()


def _require_backend() -> Backend:
    if _backend is None:
        raise RuntimeError(ERR_NO_BACKEND)
    return _backend


class CommandHandler:
    """State machine answering the test API commands of one job."""

    def __init__(self, **attributes: object) -> None:
        """Initialize defaults matching the Perl attributes and job variables."""
        self.test_fd: object = None
        self.cmd_srv_fd: object = None
        self.backend_fd: object = None
        self.backend_out_fd: object = None
        self.answer_fd: object = None
        self.current_command_token: str | None = None
        self.backend_requester_token: str | None = None
        self.postponed_token: str | None = None
        self.active_check_screen_token: str | None = None
        self.current_test_name: str | None = None
        self.current_test_full_name: str | None = None
        self.current_api_function: str | None = None
        self.status = "initial"
        self.pause_test_name = runtime_vars.get_var("PAUSE_AT")
        self._paused_test_name: str | None = None
        self.pause_on_screen_mismatch = runtime_vars.get_var("PAUSE_ON_SCREEN_MISMATCH")
        self.pause_on_next_command = runtime_vars.get_var("PAUSE_ON_NEXT_COMMAND") or 0
        self.pause_on_failure = runtime_vars.get_var("PAUSE_ON_FAILURE") or 0
        self.reason_for_pause: object = 0
        self.postponed_answer_fd: object = None
        self.postponed_command: dict[str, object] | None = None
        self.timeout: float | None = None
        self.no_wait: object = None
        self.tags: list[str] | None = None
        self.backend_requester: object = None
        self.test_completed: object = 0
        self.test_died: object = 0
        self.last_check_seconds: float = 0
        self.last_check_microseconds: float = 0
        self._listeners: dict[str, list[EVENT_CALLBACK]] = {}
        for key, value in attributes.items():
            setattr(self, key, value)
        self._update_last_check()

    def on(self, event: str, callback: EVENT_CALLBACK) -> None:
        """Register a persistent event listener."""
        self._listeners.setdefault(event, []).append(callback)

    def once(self, event: str, callback: EVENT_CALLBACK) -> None:
        """Register an event listener that fires at most once."""

        def _once(*args: object) -> None:
            self._listeners[event].remove(_once)
            callback(*args)

        self._listeners.setdefault(event, []).append(_once)

    def emit(self, event: str, *args: object) -> None:
        """Notify all listeners of an event."""
        for callback in list(self._listeners.get(event, [])):
            callback(*args)

    def clear_tags_and_timeout(self) -> None:
        """Forget the pending screen tags and select timeout."""
        self.tags = None
        self.timeout = None
        self.active_check_screen_token = None

    def process_command(self, answer_fd: object, command_to_process: dict[str, object]) -> object:
        """Dispatch one command and send its reply through answer_fd."""
        cmd = command_to_process.get("cmd")
        if not cmd or not isinstance(cmd, str):
            raise RuntimeError(ERR_NO_COMMAND)
        self.answer_fd = answer_fd
        saved_token = self.current_command_token
        self.current_command_token = command_to_process.get("json_cmd_token")  # type: ignore[assignment]
        try:
            handler = getattr(self, f"_handle_command_{cmd}", None)
            if handler is not None:
                return handler(command_to_process)
            if cmd.startswith("backend_"):
                return self._pass_command_to_backend_unless_paused(command_to_process, cmd.removeprefix("backend_"))
            raise RuntimeError(ERR_UNKNOWN_COMMAND + cmd)
        finally:
            self.current_command_token = saved_token

    def stop_command_processing(self) -> None:
        """Tell the command server to stop processing further commands."""
        self._send_to_cmd_srv({"stop_processing_isotovideo_commands": 1})

    def _postpone_backend_command_until_resumed(self, response: dict[str, object]) -> bool:
        cmd = response.get("cmd")
        reason_for_pause = self.reason_for_pause

        if not reason_for_pause and self.pause_on_next_command:
            reason_for_pause = f"reached {cmd} and pause on next command enabled"
            self.reason_for_pause = reason_for_pause

        if not reason_for_pause:
            return False

        self._send_to_cmd_srv({"paused": response, "reason": reason_for_pause})
        self.update_status_file()
        log.diag(f"isotovideo: paused, so not passing {cmd} to backend")
        self.postponed_answer_fd = self.answer_fd
        self.postponed_token = self.current_command_token
        self.postponed_command = response
        return True

    def _send_to_cmd_srv(self, data: dict[str, object]) -> None:
        ipc.send_json(self.cmd_srv_fd, data)  # type: ignore[arg-type]

    def _send_to_backend(self, data: dict[str, object]) -> None:
        ipc.send_json(self.backend_fd, data)  # type: ignore[arg-type]

    def send_to_backend_requester(self, data: dict[str, object]) -> None:
        """Forward one backend reply to the client that requested it."""
        if not self.backend_requester:
            return
        saved_token = self.current_command_token
        self.current_command_token = self.backend_requester_token
        try:
            self._send_response(self.backend_requester, data)
        finally:
            self.current_command_token = saved_token
        self.backend_requester = None
        self.backend_requester_token = None

    def _add_token(self, data: dict[str, object]) -> dict[str, object]:
        token = self.current_command_token
        if not token or "json_cmd_token" in data:
            return data
        return {**data, "json_cmd_token": token}

    def _send_response(self, fd: object, data: dict[str, object]) -> None:
        ipc.send_json(fd, self._add_token(data))  # type: ignore[arg-type]

    def _respond(self, data: dict[str, object]) -> None:
        self._send_response(self.answer_fd, data)

    def _respond_ok(self) -> None:
        self._respond({"ret": 1})

    def _respond_ok_or_postpone_if_paused(self) -> None:
        reason_for_pause = self.reason_for_pause
        if not reason_for_pause:
            self._respond_ok()
            return
        self._send_to_cmd_srv({"paused": 1, "reason": reason_for_pause})
        self.postponed_answer_fd = self.answer_fd
        self.postponed_token = self.current_command_token
        self.postponed_command = None

    def _pass_command_to_backend_unless_paused(self, response: dict[str, object], backend_cmd: str) -> None:
        if self._postpone_backend_command_until_resumed(response):
            return
        if self.backend_requester:
            raise RuntimeError(ERR_BACKEND_QUEUE)
        self.backend_requester = self.answer_fd
        self.backend_requester_token = self.current_command_token
        self._send_to_cmd_srv({backend_cmd: response, "current_api_function": backend_cmd})
        self._send_to_backend(self._add_token({"cmd": backend_cmd, "arguments": response}))
        self.current_api_function = backend_cmd

    def _is_configured_to_pause_on_timeout(self, response: dict[str, object]) -> bool:
        pause_on_screen_mismatch = self.pause_on_screen_mismatch
        if not pause_on_screen_mismatch:
            return False
        if pause_on_screen_mismatch == "check_screen":
            return True
        if pause_on_screen_mismatch == "assert_screen":
            return not response.get("check")
        return False

    def _handle_command_report_timeout(self, response: dict[str, object]) -> None:
        if not self._is_configured_to_pause_on_timeout(response):
            self._respond({"ret": 0})
            return
        reason_for_pause = response.get("msg")
        self.reason_for_pause = reason_for_pause
        self._send_to_cmd_srv({"paused": response, "reason": reason_for_pause})
        self.update_status_file()
        log.diag(f"isotovideo: pausing test execution on timeout as requested at {self.current_test_full_name}")
        self.postponed_answer_fd = self.answer_fd
        self.postponed_token = self.current_command_token
        self.postponed_command = None

    def _handle_command_is_configured_to_pause_on_timeout(self, response: dict[str, object]) -> None:
        self._respond({"ret": 1 if self._is_configured_to_pause_on_timeout(response) else 0})

    def _handle_command_set_pause_at_test(self, response: dict[str, object]) -> None:
        pause_test_name = response.get("name")
        if pause_test_name:
            log.diag(f"isotovideo: test execution will be paused at test {pause_test_name}")
        elif self.pause_test_name:
            log.diag("isotovideo: test execution will no longer be paused at a certain test")
        self.pause_test_name = pause_test_name
        self._send_to_cmd_srv({"set_pause_at_test": pause_test_name})
        self._respond_ok()

    def _handle_command_set_pause_on_screen_mismatch(self, response: dict[str, object]) -> None:
        pause_on_screen_mismatch = response.get("pause_on")
        self.pause_on_screen_mismatch = pause_on_screen_mismatch
        self._send_to_cmd_srv({"set_pause_on_screen_mismatch": pause_on_screen_mismatch or False})
        self._respond_ok()

    def _handle_command_set_pause_on_next_command(self, response: dict[str, object]) -> None:
        value = 1 if response.get("flag") else 0
        self.pause_on_next_command = value
        self._send_to_cmd_srv({"set_pause_on_next_command": value})
        self._respond_ok()

    def _handle_command_set_pause_on_failure(self, response: dict[str, object]) -> None:
        value = 1 if response.get("flag") else 0
        self.pause_on_failure = value
        self._send_to_cmd_srv({"set_pause_on_failure": value})
        self._respond_ok()

    def _handle_command_pause_test_execution(self, response: dict[str, object]) -> None:
        if self.reason_for_pause:
            self._respond_ok()
            return
        if response.get("due_to_failure") and not self.pause_on_failure:
            self._respond_ok()
            return
        reason_for_pause = response.get("reason") or "manually paused"
        self.reason_for_pause = reason_for_pause
        self._send_to_cmd_srv({"paused": 1, "reason": reason_for_pause})
        self.postponed_answer_fd = self.answer_fd
        self.postponed_token = self.current_command_token
        self.postponed_command = None

    def _resume_without_postponed_command(
        self, response: dict[str, object], answer_fd: object, token: str | None
    ) -> None:
        saved_token = self.current_command_token
        self.current_command_token = token
        try:
            self._send_response(
                answer_fd, {"ret": response.get("options") or 1, "new_needles": response.get("new_needles")}
            )
        finally:
            self.current_command_token = saved_token
        self.postponed_answer_fd = None
        self.postponed_token = None

    def _handle_command_resume_test_execution(self, response: dict[str, object]) -> None:
        postponed_command = self.postponed_command
        postponed_answer_fd = self.postponed_answer_fd
        if self.reason_for_pause:
            log.diag("isotovideo: test execution will be resumed")
        else:
            log.diag("isotovideo: resuming test execution requested but not paused anyways")
        self._send_to_cmd_srv({"resume_test_execution": postponed_command})
        self.reason_for_pause = 0
        self.update_status_file()
        needle_downloader.NeedleDownloader().download_missing_needles(response.get("new_needles") or [])
        self._respond_ok()
        if postponed_answer_fd is None:
            return
        if not postponed_command:
            self._resume_without_postponed_command(response, postponed_answer_fd, self.postponed_token)
            return
        cmd = postponed_command.get("cmd")
        log.diag(f"isotovideo: resuming, continue passing {cmd} to backend")
        self.postponed_command = None
        self.postponed_answer_fd = None
        self.postponed_token = None
        self.process_command(postponed_answer_fd, postponed_command)

    def _handle_command_set_current_test(self, response: dict[str, object]) -> None:
        _require_backend().send_json({"cmd": "clear_serial_buffer"})
        test_name = response.get("name")
        full_test_name = response.get("full_name")
        pause_test_name = self.pause_test_name
        self.current_test_name = test_name  # type: ignore[assignment]
        self.status = "running"
        self.current_test_full_name = full_test_name  # type: ignore[assignment]
        self._send_to_cmd_srv({"set_current_test": test_name, "current_test_full_name": full_test_name})
        if (
            pause_test_name
            and test_name
            and full_test_name
            and pause_test_name in {test_name, full_test_name}
            and self._paused_test_name != test_name
        ):
            log.diag(
                f"isotovideo: pausing test execution of {pause_test_name} "
                "because we're supposed to pause at this test module"
            )
            self.reason_for_pause = f"reached module {pause_test_name}"
            self._paused_test_name = str(test_name)
        self.update_status_file()
        self._respond_ok_or_postpone_if_paused()

    def _handle_command_tests_done(self, response: dict[str, object]) -> None:
        self.test_died = response.get("died")
        self.test_completed = response.get("completed")
        self.clear_tags_and_timeout()
        self.backend_requester = None
        self.backend_requester_token = None
        self.postponed_command = None
        self.postponed_answer_fd = None
        self.postponed_token = None
        self._respond_ok()
        self.emit("tests_done", response)
        self.current_test_name = ""
        self.status = "finished"
        self.update_status_file()

    def _handle_command_check_screen(self, response: dict[str, object]) -> None:
        self.no_wait = response.get("no_wait") or 0
        if self._postpone_backend_command_until_resumed(response):
            return
        self.active_check_screen_token = self.current_command_token
        arguments = {
            "mustmatch": response.get("mustmatch"),
            "timeout": response.get("timeout"),
            "check": response.get("check"),
        }
        current_api_function = "check_screen" if response.get("check") else "assert_screen"
        self._send_to_cmd_srv({"check_screen": arguments, "current_api_function": current_api_function})
        tags_response = _require_backend().send_json(
            self._add_token({"cmd": "set_tags_to_assert", "arguments": arguments})
        )
        self.tags = (tags_response or {}).get("tags", []) if isinstance(tags_response, dict) else []
        self.current_api_function = current_api_function

    def _handle_command_set_assert_screen_timeout(self, response: dict[str, object]) -> None:
        timeout = response.get("timeout")
        self._send_to_cmd_srv({"set_assert_screen_timeout": timeout})
        _require_backend().send_json(self._add_token({"cmd": "set_assert_screen_timeout", "arguments": timeout}))
        self._respond_ok()

    def _handle_command_status(self, response: dict[str, object]) -> None:
        del response
        self._respond({
            "tags": self.tags,
            "running": self.current_test_name,
            "current_test_full_name": self.current_test_full_name,
            "current_api_function": self.current_api_function,
            "pause_test_name": self.pause_test_name,
            "pause_on_screen_mismatch": self.pause_on_screen_mismatch or False,
            "pause_on_next_command": self.pause_on_next_command,
            "pause_on_failure": self.pause_on_failure,
            "test_execution_paused": self.reason_for_pause,
            "devel_mode_major_version": DEVELOPER_MODE_MAJOR_VERSION,
            "devel_mode_minor_version": DEVELOPER_MODE_MINOR_VERSION,
        })

    def _handle_command_version(self, response: dict[str, object]) -> None:
        del response
        self._respond({
            "test_git_hash": runtime_vars.get_var("TEST_GIT_HASH"),
            "needles_git_hash": runtime_vars.get_var("NEEDLES_GIT_HASH"),
            "version": INTERFACE_VERSION,
        })

    def _handle_command_read_serial(self, response: dict[str, object]) -> None:
        serial, position = _require_backend().read_serial(response.get("position"))  # type: ignore[arg-type]
        self._respond({"serial": serial, "position": position})

    def _handle_command_send_clients(self, response: dict[str, object]) -> None:
        data = dict(response)
        data.pop("cmd", None)
        data.pop("json_cmd_token", None)
        self._send_to_cmd_srv(data)
        self._respond_ok()

    def update_status_file(self) -> None:
        """Write the pretty canonical status file atomically."""
        data = {
            "test_execution_paused": self.reason_for_pause,
            "status": self.status,
            "current_test": self.current_test_name,
        }
        payload = json.dumps(data, indent=3, sort_keys=True, separators=(",", " : ")) + "\n"
        tmp = f"{AUTOINST_STATUSFILE}.{os.getpid()}.tmp"
        Path(tmp).write_text(payload, encoding="utf-8")
        Path(tmp).replace(AUTOINST_STATUSFILE)

    def _calc_check_delta(self) -> float:
        delta = time.time() - self.last_check_seconds if self.last_check_seconds else DEFAULT_UNKNOWN_DELTA
        timeout = 1 - delta if delta > 0 else 0
        self.timeout = max(0, timeout)
        return delta

    def _update_last_check(self) -> None:
        now = time.time()
        self.last_check_seconds = now
        self.last_check_microseconds = (now - int(now)) * 1_000_000

    def check_asserted_screen(self) -> None:
        """Poll the backend for a match when a screen assertion is pending."""
        if self.no_wait:
            self.timeout = 0.1
        else:
            self._calc_check_delta()
            if self.timeout is not None and self.timeout > CHECK_DELTA_LIMIT:
                return
        self._update_last_check()
        reply = _require_backend().send_json({"cmd": "check_asserted_screen"}) or {}
        if not isinstance(reply, dict):
            reply = {}
        reply["tags"] = self.tags
        if reply.get("found") or reply.get("timeout"):
            self._send_check_screen_reply(reply)
        elif not self.no_wait:
            self._calc_check_delta()

    def _send_check_screen_reply(self, reply: dict[str, object]) -> None:
        saved_token = self.current_command_token
        self.current_command_token = self.active_check_screen_token
        try:
            self._send_response(self.test_fd, {"ret": reply})
        finally:
            self.current_command_token = saved_token
        self.clear_tags_and_timeout()
