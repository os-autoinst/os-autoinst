# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""3270 console mirroring consoles/s3270.pm.

The console runs the ``x3270`` emulator in script mode over pipes, sends it
commands and parses the response blocks: command output lines, the terminal
status line and the ``ok``/``error`` command status.
"""

from __future__ import annotations

import re
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time
from collections import deque
from dataclasses import dataclass
from typing import TypedDict, override

from os_autoinst import log
from os_autoinst.console.local_xvnc import LocalXvnc
from os_autoinst.regex import to_python

MORE = re.compile(r"MORE\.\.\.")
RUNNING = re.compile(r"RUNNING")
BLANK_LINES = re.compile(r"^ +$")
STATUS_RESPONSE = re.compile(r"^(?:ok|error)", re.MULTILINE)
WAIT_TIMED_OUT = re.compile(r"^Wait[^:]*: Timed out$")
MACHINE_IN_USE = re.compile(r"(?:RECONNECT|HCPLGA).*")
LOGIN_READY = re.compile(r"(?:(?:CP|VM) READ|RUNNING)")
LOGIN_PROMPT = "Fill in your USERID and PASSWORD and press ENTER"
ERR_NOT_RUNNING = "s3270 is not running"
ERR_RECLAIM = (
    "Could not reclaim guest despite hard_shutdown and retrying multiple times. this is odd.\n"
    "Is this machine possibly connected on another terminal?\n"
)
RECLAIM_WAIT_ATTEMPT = 2
RECLAIM_GIVE_UP_ATTEMPT = 3
# x3270 4.5 reports a successful Wait while the screen stays unchanged, e.g.
# after Clear. Back off instead of hammering the emulator until output arrives
# or the deadline expires.
UNCHANGED_CAPTURE_BACKOFF = 0.05
UNCHANGED_CAPTURE_BACKOFF_MAX = 0.5

STATUS_NAMES = (
    # keyboard_state: U unlocked, L locked, E operator error.
    "keyboard_state",
    # screen_formatting: F formatted, U unformatted or NVT mode.
    "screen_formatting",
    # field_protection: P protected field, U unprotected or unformatted.
    "field_protection",
    # connection_state: C(hostname) when connected, N otherwise.
    "connection_state",
    # emulator_mode: I 3270, L NVT line, C NVT character, P unnegotiated, N unconnected.
    "emulator_mode",
    "model_number",
    "number_of_rows",
    "number_of_columns",
    "cursor_row",
    "cursor_column",
    "window_id",
    "command_execution_time",
)
EMULATOR_ARGS = (
    "-script",
    "-charset",
    "us",
    "-xrm",
    "x3270.visualBell:true",
    "-xrm",
    "x3270.keypadOn:false",
    "-set",
    "screenTrace",
    "-xrm",
    "x3270.traceDir:.",
    "-trace",
    "-xrm",
    "x3270.traceMonitor:false",
    # Ancient terminals have no Alt key and send Esc + key instead. x3270
    # cannot send the Escape keysym, so hard code it (0x1b).
    "-xrm",
    "x3270.keymap.base.nvt:#replace\nAlt<Key>: Key(0x1b) Default()",
)

_time = time.time
_sleep = time.sleep


def _perl_number(value: float) -> str:
    """Format a number the way Perl stringifies it, e.g. 7 instead of 7.0."""
    return str(int(value)) if float(value).is_integer() else str(value)


def _python_pattern(value: str | re.Pattern[str]) -> str | re.Pattern[str]:
    """Translate a stringified Perl qr// while leaving compiled patterns alone."""
    return to_python(value) if isinstance(value, str) else value


class CommandResult(TypedDict):
    """The three parts of one s3270 command response."""

    command_status: str
    terminal_status: str
    command_output: list[str]


@dataclass(frozen=True)
class ExpectArgs:
    """The keyword arguments of one expect_3270 call."""

    buffer_full: str | re.Pattern[str]
    buffer_ready: str | re.Pattern[str]
    expected_status: str | re.Pattern[str]
    timeout: float
    output_delim: str | re.Pattern[str] | None
    delete_lines: str | re.Pattern[str] | None


@dataclass
class ExpectState:
    """The mutable progress of one expect_3270 call."""

    result: list[str]
    start_time: float
    screen: tuple[str, ...] | None = None
    stalled: int = 0


class S3270(LocalXvnc):
    """Local Xvnc console whose screen is an x3270 emulator window."""

    def __init__(
        self,
        testapi_console: str = "sut",
        args: dict[str, object] | None = None,
        *,
        backend: object = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create a 3270 console without a running emulator."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self.zvm_host = ""
        self.guest_user = ""
        self.guest_login = ""
        self.raw_expect_queue: deque[str] = deque()
        self.in_buffer = ""
        self.out = ""
        self.err = ""
        self.connection: subprocess.Popen[str] | None = None
        self.s3270: list[str] = []
        self.window_id: str | None = None

    def start(self) -> None:
        """Start the emulator and reset the pipes and the response queue."""
        self.raw_expect_queue = deque()
        self.in_buffer = ""
        self.out = ""
        self.err = ""
        self.connection = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            self.s3270,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def finish(self) -> None:
        """Close the emulator input and wait for the process to terminate."""
        if self.connection is None:
            return
        if self.connection.stdin is not None:
            self.connection.stdin.close()
        self.connection.wait()

    def __del__(self) -> None:
        """Finish the emulator process, mirroring the Perl DESTROY."""
        if getattr(self, "connection", None) is not None:
            self.finish()

    def _write_input(self, command: str) -> None:
        if self.connection is None or self.connection.stdin is None:
            raise RuntimeError(ERR_NOT_RUNNING)
        self.connection.stdin.write(f"{command}\n")
        self.connection.stdin.flush()

    def _pump_until_status(self) -> None:
        if self.connection is None or self.connection.stdout is None:
            raise RuntimeError(ERR_NOT_RUNNING)
        while not STATUS_RESPONSE.search(self.out):
            chunk = self.connection.stdout.read(1)
            if not chunk:
                return
            self.out += chunk

    def send_3270(self, command: str = "", command_status: str = "ok") -> CommandResult:
        """Send one command synchronously and return its status and output lines."""
        if command_status not in {"ok", "error", "any"}:
            msg = f"command_status must be 'ok' or 'error' or 'any', got {command_status}."
            raise RuntimeError(msg)

        self.in_buffer += f"{command}\n"
        self._write_input(command)
        self._pump_until_status()

        # IPC output only appends, so the captured output needs a flush here.
        out_string = self.out
        self.out = ""

        out_array = out_string.split("\n")
        while out_array and not out_array[-1]:
            out_array.pop()
        out = CommandResult(
            command_status=out_array.pop(),
            terminal_status=out_array.pop(),
            command_output=[line.removeprefix("data: ") for line in out_array],
        )
        # The emulator separates its response from the previous one with a
        # blank line, which is no command output and no screen row.
        while out["command_output"] and not out["command_output"][0]:
            out["command_output"].pop(0)
        if command_status != "any" and out["command_status"] != command_status:
            msg = f"expected command exit status {command_status}, got {out['command_status']}"
            raise RuntimeError(msg)
        return out

    def ensure_screen_update(self) -> None:
        """Capture the screen before clearing it so the video keeps its content."""
        if self.backend is not None:
            self.backend.request_screen_update()
        _sleep(0.005)
        if self.backend is not None:
            self.backend.capture_screenshot()
        self.send_3270("Clear")

    def _capture_screen(self, args: ExpectArgs) -> tuple[str, list[str]]:
        self.send_3270("Snap")
        snap = self.send_3270("Snap(Ascii)")
        command_output = list(snap["command_output"])
        status_line = command_output.pop()
        command_output.pop()
        output_area = command_output

        if args.delete_lines is not None:
            output_area = [line for line in output_area if not re.search(args.delete_lines, line)]
        return status_line, output_area

    @staticmethod
    def _track_screen_progress(state: ExpectState, status_line: str, output_area: list[str]) -> None:
        signature = (status_line, *output_area)
        if signature != state.screen:
            state.screen = signature
            state.stalled = 0
            return
        state.stalled += 1
        # x3270 4.5 reports Wait success for a screen that never changes, so
        # sleeping keeps the emulator responsive and the loop rate bounded.
        exponent = min(state.stalled - 1, 4)
        _sleep(min(UNCHANGED_CAPTURE_BACKOFF * 2**exponent, UNCHANGED_CAPTURE_BACKOFF_MAX))

    @staticmethod
    def _timeout_error(result: list[str], expected_status: str | re.Pattern[str]) -> RuntimeError:
        return RuntimeError(f"expect_3270: timed out.\n  waiting for {expected_status!r}\n  last output:\n{result!r}")

    def _wait_for_expected_status(self, state: ExpectState, status_line: str, args: ExpectArgs) -> bool:
        elapsed_time = _time() - state.start_time
        if elapsed_time < args.timeout and self.wait_output(args.timeout - elapsed_time):
            return True

        state.result.extend(self.raw_expect_queue)
        self.raw_expect_queue.clear()
        msg = (
            "expect_3270: timed out waiting for 'expected_status'.\n"
            f"  waiting for {args.expected_status!r}\n"
            f"  last output:\n{state.result!r}"
            f"{status_line}"
        )
        raise RuntimeError(msg)

    def _drain_until_delimiter(self, result: list[str], output_delim: str | re.Pattern[str]) -> bool:
        while self.raw_expect_queue:
            line = self.raw_expect_queue.popleft()
            result.append(line)
            if re.search(output_delim, line):
                return True
        return False

    def _wait_for_more_output(self, state: ExpectState, args: ExpectArgs) -> bool:
        elapsed_time = _time() - state.start_time
        if elapsed_time > args.timeout or not self.wait_output(args.timeout - elapsed_time):
            raise self._timeout_error(state.result, args.expected_status)
        return True

    def _handle_expect_3270_cycle(self, state: ExpectState, args: ExpectArgs) -> bool:
        we_had_new_output = False

        if self.wait_output():
            status_line, output_area = self._capture_screen(args)
            we_had_new_output = any(output_area)
            if we_had_new_output:
                self.raw_expect_queue.extend(output_area)
                log.diag("expect_3270 queue content:\n\t" + "\n\t".join(self.raw_expect_queue))
            self._track_screen_progress(state, status_line, output_area)

            # A full buffer means there is more pending output: redraw and grab it.
            if re.search(args.buffer_full, status_line):
                self.ensure_screen_update()
                return True

            if not re.search(args.expected_status, status_line):
                return self._wait_for_expected_status(state, status_line, args)

            if not re.search(args.buffer_ready, status_line):
                msg = "status line must match 'buffer_ready'"
                raise RuntimeError(msg)

        # No host output is pending; the queue may still hold earlier output.
        if args.output_delim is None:
            state.result.extend(self.raw_expect_queue)
            self.raw_expect_queue.clear()
            return False

        if self._drain_until_delimiter(state.result, args.output_delim):
            return False

        # The queue is empty. Clear the screen if the last grab produced output
        # so the next grab does not repeat those lines.
        if we_had_new_output:
            self.ensure_screen_update()
        return self._wait_for_more_output(state, args)

    def expect_3270(  # ruff: ignore[too-many-arguments]  # Perl API: expect_3270($self, %arg) carries seven keys
        self,
        *,
        buffer_full: str | re.Pattern[str] = MORE,
        buffer_ready: str | re.Pattern[str] = RUNNING,
        expected_status: str | re.Pattern[str] | None = None,
        timeout: float = 7,
        clear_buffer: bool = False,
        output_delim: str | re.Pattern[str] | None = None,
        delete_lines: str | re.Pattern[str] | None = BLANK_LINES,
    ) -> list[str]:
        """Wait for the expected screen state and return the output up to it."""
        buffer_full = _python_pattern(buffer_full)
        buffer_ready = _python_pattern(buffer_ready)
        expected_status = buffer_ready if expected_status is None else _python_pattern(expected_status)
        output_delim = None if output_delim is None else _python_pattern(output_delim)
        delete_lines = None if delete_lines is None else _python_pattern(delete_lines)

        if clear_buffer:
            pending = len(self.raw_expect_queue)
            if pending:
                for _ in range(pending):
                    self.raw_expect_queue.popleft()

        args = ExpectArgs(
            buffer_full=buffer_full,
            buffer_ready=buffer_ready,
            expected_status=expected_status,
            timeout=timeout,
            output_delim=output_delim,
            delete_lines=delete_lines,
        )
        state = ExpectState(result=[], start_time=_time())
        while self._handle_expect_3270_cycle(state, args):
            pass
        log.diag("expect_3270 result: " + repr(state.result))
        return state.result

    def wait_output(self, timeout: float = 0) -> bool:
        """Wait for host output, returning False when the wait timed out."""
        response = self.send_3270(f"Wait({_perl_number(timeout)},Output)", command_status="any")
        output = response["command_output"]
        if any(WAIT_TIMED_OUT.match(str(line)) for line in output):
            return False
        if response["command_status"] == "ok":
            return True
        msg = "has the s3270 wait timeout failure response changed?\n" + repr(response)
        raise RuntimeError(msg)

    def sequence_3270(self, *commands: str) -> None:
        """Send each command in order."""
        for command in commands:
            self.send_3270(command)

    @staticmethod
    def nice_3270_status(status_string: str) -> dict[str, str]:
        """Map the fields of an x3270 status line to their names."""
        return dict(zip(STATUS_NAMES, status_string.split(), strict=False))

    def _connect_3270(self, host: str) -> list[str]:
        sent = self.send_3270(f"Connect({host})")
        if not re.search(rf" C\({re.escape(host)}\) ", sent["terminal_status"]):
            msg = f"connect to host >{host}< failed.\n{sent!r}"
            raise RuntimeError(msg)
        self.send_3270("Wait(InputField)")
        lines = self.expect_3270()
        if not any(LOGIN_PROMPT in line for line in lines):
            msg = "doesn't look like zVM login prompt."
            raise RuntimeError(msg)
        return lines

    def _login_guest(self, guest: str, password: str) -> list[str]:
        match = re.match(r"(.*?)\..*$", guest)
        username = match.group(1) if match else ""
        self.send_3270(f"String({username})")
        self.send_3270(f"String({password})")
        self.send_3270("ENTER")
        self.send_3270("Wait(InputField)")
        # The guest returns different status lines depending on its application.
        return self.expect_3270(buffer_ready=LOGIN_READY)

    def cp_logoff_disconnect(self) -> None:
        """Log the guest off and disconnect from the host."""
        self.send_3270('String("#cp logoff")')
        self.send_3270("ENTER")
        self.send_3270("Wait(Disconnect)")

    def cp_disconnect(self) -> None:
        """Disconnect from the host without logging off."""
        self.send_3270('String("#cp disconnect")')
        self.send_3270("ENTER")
        self.send_3270("Wait(Disconnect)")

    def connect_and_login(self, *, reconnect_ok: bool = False) -> None:
        """Reconnect until the guest is free, then log in to it."""
        count = 0
        while True:
            self._connect_3270(self.zvm_host)
            lines = self._login_guest(self.guest_user, self.guest_login)

            # A guest that is still in use is reclaimed with a hard shutdown.
            if not any(MACHINE_IN_USE.search(line) for line in lines):
                break
            # The Perl warning names guest_login, which holds the password; log the
            # guest user instead so no credential reaches the log unmasked.
            log.fctwarn(
                f"connect_and_login: machine is in use ({self.zvm_host} {self.guest_user}):\n" + "\n".join(lines) + "\n"
            )

            if count == RECLAIM_WAIT_ATTEMPT:
                log.fctwarn("Still connected, it's s390, so ... let's wait a bit\n")
                _sleep(7)
            elif count == RECLAIM_GIVE_UP_ATTEMPT:
                raise RuntimeError(ERR_RECLAIM)
            if reconnect_ok:
                break
            log.fctwarn("trying hard shutdown and reconnect...\n")
            self.cp_logoff_disconnect()
            count += 1

    def new_3270_console(self) -> None:
        """Create the x3270 terminal and record its window id."""
        self.s3270 = [
            "x3270",
            "-display",
            getattr(self, "DISPLAY", ""),
            *EMULATOR_ARGS,
        ]
        self.start()
        status = self.send_3270()["terminal_status"]
        self.window_id = self.nice_3270_status(status).get("window_id")

    @override
    def activate(self) -> None:
        """Activate Xvnc, start x3270 and log in to the z/VM guest."""
        super().activate()
        self.zvm_host = str(self.variables.get("ZVM_HOST") or "")
        if not self.zvm_host:
            msg = "Need variable ZVM_HOST"
            raise RuntimeError(msg)
        self.guest_user = str(self.variables.get("ZVM_GUEST") or "")
        if not self.guest_user:
            msg = "Need variable ZVM_GUEST"
            raise RuntimeError(msg)
        self.guest_login = str(self.variables.get("ZVM_PASSWORD") or "")
        if not self.guest_login:
            msg = "Need variable ZVM_PASSWORD"
            raise RuntimeError(msg)
        self.new_3270_console()
        self.connect_and_login()

    @override
    def disable(self) -> None:
        """Log the guest off and disconnect."""
        self.cp_logoff_disconnect()
