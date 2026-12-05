# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""isotovideo main loop ported from ``OpenQA/Isotovideo/Runner.pm`` and ``script/isotovideo``."""

from __future__ import annotations

import json
import os
import re
import select
import signal
import sys
import time
import urllib.request
from contextlib import suppress
from pathlib import Path
from typing import cast

from os_autoinst import autotest, commands, ipc, log, needle, state, testapi
from os_autoinst import vars as runtime_vars
from os_autoinst.isotovideo import command_handler, driver, utils
from os_autoinst.isotovideo.exceptions import SignalExit

EXIT_STATUS_OK = 0
EXIT_STATUS_ERR = 1
EXIT_STATUS_ERR_NO_TESTS = 100
EXIT_STATUS_ERR_FROM_TEST_RESULTS = 101
ERR_NO_CASEDIR = "CASEDIR variable not set, unknown test case directory"
ERR_NOT_INITIALIZED = "isotovideo: runner not initialized"
ERR_NO_BACKEND_CREATED = "isotovideo: backend not created"
AUTOTEST_DRAIN_TIMEOUT = 1.0


def _write_stream(stream: object, data: bytes) -> None:
    if hasattr(stream, "sendall"):
        stream.sendall(data)  # type: ignore[attr-defined]
        return
    os.write(stream, data)  # type: ignore[arg-type]


def _fileno_of(stream: object) -> int:
    if hasattr(stream, "fileno"):
        return int(stream.fileno())  # type: ignore[attr-defined]
    return int(stream)  # type: ignore[arg-type]


class Runner:
    """Own the process tree, command loop and shutdown of one job."""

    def __init__(self) -> None:
        """Initialize an empty runner with a running loop."""
        self.cmd_srv_process: object = None
        self.cmd_srv_fd: object = None
        self.cmd_srv_port: int | None = None
        self.testprocess: object = None
        self.testfd: object = None
        self.eof_before_tests_done = False
        self.eof_fds: set[int] = set()
        self.backend: driver.Driver | None = None
        self.command_handler: command_handler.CommandHandler | None = None
        self.loop = 1

    def run(self) -> int:
        """Process messages from autotest, the command server and the backend."""
        if self.testfd is None or self.command_handler is None:
            raise RuntimeError(ERR_NOT_INITIALIZED)
        _write_stream(self.testfd, b"GO\n")
        handler = self.command_handler
        readers = [self.testfd, handler.cmd_srv_fd, handler.backend_out_fd]
        interleaved: list[list[object]] = []
        ipc.set_interleaved_command_handler(interleaved)
        while self.loop:
            ready_for_read, _, _ = select.select(readers, [], readers, handler.timeout)  # type: ignore[list-item]
            self._process_readable(ready_for_read, interleaved)
            for response, fd in interleaved:
                self._read_response(response, fd)
            interleaved.clear()
            if handler.tags is not None:
                handler.check_asserted_screen()
        self._await_autotest_completion()
        handler.stop_command_processing()
        return EXIT_STATUS_OK

    def _await_autotest_completion(self) -> None:
        """Let a completion already queued on the command server reach the handler."""
        handler = self.command_handler
        if handler is None or not self.eof_before_tests_done or self.testfd is None:
            return
        deadline = time.monotonic() + AUTOTEST_DRAIN_TIMEOUT
        while self.testfd is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            readers = [
                fd for fd in (self.testfd, handler.cmd_srv_fd) if fd is not None and _fileno_of(fd) not in self.eof_fds
            ]
            if not readers:
                return
            ready, _, _ = select.select(readers, [], [], remaining)
            if not ready:
                return
            for fd in ready:
                self._read_response(ipc.read_json(fd), fd)

    def _process_readable(self, ready_for_read: list[object], _interleaved: list[list[object]]) -> None:
        for readable in ready_for_read:
            response = ipc.read_json(readable)  # type: ignore[arg-type]
            self._read_response(response, readable)

    def _read_response(self, response: object, fd: object) -> None:
        handler = self.command_handler
        if handler is None:
            return
        if response is None:
            backend = self.backend
            if (
                fd is handler.backend_out_fd
                and backend is not None
                and backend.process is not None
                and backend.process.poll() is None
            ):
                log.fctwarn("backend response channel reported EOF while the backend is still running")
                return
            if fd is self.testfd:
                self.eof_before_tests_done = True
            self.eof_fds.add(_fileno_of(fd))
            log.fctwarn(
                f"THERE IS NOTHING TO READ {_fileno_of(fd)} {_fileno_of(self.testfd)} {_fileno_of(handler.cmd_srv_fd)}"
            )
            self.loop = 0
        elif fd is handler.backend_out_fd:
            handler.send_to_backend_requester({"ret": cast("dict[str, object]", response).get("rsp")})
        else:
            handler.process_command(fd, cast("dict[str, object]", response))

    def prepare(self) -> None:
        """Check out code, load the schedule and start the helper processes."""
        sys.stdout.flush()
        sys.stderr.flush()
        self.checkout_code()
        runtime_vars.save_vars()
        if runtime_vars.get_var("CASEDIR"):
            autotest.ensure_perl_host()
        self.load_schedule()
        self.start_server()
        testapi.init()
        needle.init()

    def load_schedule(self) -> None:  # ruff: ignore[no-self-use]
        """Load the distribution and the configured test schedule."""
        from os_autoinst import distribution  # ruff: ignore[import-outside-top-level]

        autotest.set_distri(distribution.Distribution())
        utils.load_test_schedule()

    def start_server(self) -> None:
        """Start the command server process before the backend."""
        port = int(runtime_vars.get_var("QEMUPORT") or 15222) + 1
        process, fd = commands.start_server(port)
        self.cmd_srv_process = process
        self.cmd_srv_fd = fd
        self.cmd_srv_port = process.port

    def start_autotest(self) -> None:
        """Spawn the autotest process selected by the component registry."""
        process, fd = autotest.start_process()
        self.testprocess = process
        self.testfd = fd

    def create_backend(self) -> None:
        """Spawn the backend through the exit-status driver."""
        self.backend = driver.Driver(str(runtime_vars.get_var("BACKEND") or "qemu"))
        command_handler.set_backend(self.backend)
        self.backend.start_vm()

    def handle_commands(self) -> None:
        """Create the command handler and wire its process events."""
        if self.backend is None:
            raise RuntimeError(ERR_NO_BACKEND_CREATED)

        def stop_loop(*_args: object) -> None:
            self.loop = 0

        self._watch(self.testprocess, stop_loop)
        self._watch(self.backend.process, stop_loop)
        self._watch(self.cmd_srv_process, stop_loop)
        handler = command_handler.CommandHandler(
            cmd_srv_fd=self.cmd_srv_fd,
            test_fd=self.testfd,
            backend_fd=self.backend.cmd_fd,
            backend_out_fd=self.backend.rsp_fd,
        )
        handler.on("tests_done", self._on_tests_done)
        handler.on("signal", self._on_signal_event)
        self.setup_signal_handler()
        self.command_handler = handler

    def _watch(self, process: object, callback: object) -> None:  # ruff: ignore[no-self-use]
        if process is None:
            return
        once = getattr(process, "once", None)
        if callable(once):
            try:
                once("collected", callback)
            except TypeError:
                once(callback)

    def _on_tests_done(self, *_args: object) -> None:
        if self.testfd is not None:
            with suppress(OSError, AttributeError):
                self.testfd.close()  # type: ignore[union-attr]
        self.testfd = None
        self.loop = 0
        self.stop_autotest()

    def _on_signal_event(self, _event: object, sig: object) -> None:
        if self.backend is not None:
            self.backend.stop()
        self.stop_commands(f"received signal {sig}")
        self.stop_autotest()
        raise SignalExit(EXIT_STATUS_ERR)

    def setup_signal_handler(self) -> None:
        """Install the TERM, INT and HUP handlers."""
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, lambda signum, _frame: self._signal_handler(signum))

    def _signal_handler(self, sig: int) -> None:
        name = signal.Signals(sig).name
        state.serialize_state("isotovideo", f"isotovideo received signal {name}", error=True)
        if self.loop:
            self.loop = 0
            return
        if self.command_handler is not None:
            self.command_handler.emit("signal", name)

    def stop_commands(self, reason: str) -> None:
        """Stop the command server, informing WebSocket clients when the test ended."""
        process = self.cmd_srv_process
        if process is None or not process.is_running():
            return
        pid = getattr(process, "pid", None) or getattr(getattr(process, "process", None), "pid", None)
        log.diag(f"stopping command server {pid} because {reason}")
        if self.cmd_srv_port and reason == "test execution ended":
            job_token = runtime_vars.get_var("JOBTOKEN")
            url = f"http://127.0.0.1:{self.cmd_srv_port}/{job_token}/broadcast"
            log.diag(f"isotovideo: informing websocket clients before stopping command server: {url}")
            request = urllib.request.Request(
                url,
                data=json.dumps({"stopping_test_execution": reason}).encode(),
                headers={"Content-Type": "application/json"},
            )
            try:
                urllib.request.urlopen(request, timeout=15).close()  # ruff: ignore[suspicious-url-open-usage]
            except OSError as err:
                log.diag(f"unable to inform websocket clients: {err}")
        process.stop()
        self.cmd_srv_process = None
        log.diag("done with command server")

    def stop_autotest(self) -> None:
        """Stop the autotest process if it is still running."""
        process = self.testprocess
        if process is None:
            return
        if process.is_running():
            process.stop()
        self.testprocess = None
        log.diag("done with autotest process")

    def checkout_code(self) -> None:  # ruff: ignore[no-self-use]
        """Check out CASEDIR, NEEDLES_DIR and wheels with the configured refspecs."""
        utils.checkout_git_repo_and_branch("CASEDIR")
        if not runtime_vars.get_var("PRODUCTDIR"):
            runtime_vars.set_var("PRODUCTDIR", runtime_vars.get_var("CASEDIR"))
        utils.checkout_git_repo_and_branch("NEEDLES_DIR")
        _ensure_valid_vars()
        url, git_hash = utils.checkout_git_refspec(runtime_vars.get_var("CASEDIR"), "TEST_GIT_REFSPEC")
        runtime_vars.set_var("TEST_GIT_URL", url)
        runtime_vars.set_var("TEST_GIT_HASH", git_hash)
        log.diag(f"TEST_GIT_HASH={git_hash} TEST_GIT_URL={url}")
        utils.checkout_wheels(
            str(runtime_vars.get_var("CASEDIR") or ""),
            str(runtime_vars.get_var("WHEELS_DIR")) if runtime_vars.get_var("WHEELS_DIR") else None,
        )

    def _init_bmwqemu(self, args: list[str]) -> None:  # ruff: ignore[no-self-use]
        runtime_vars.load_vars()
        for arg in args:
            match = re.match(r"^([A-Za-z0-9_\[\]\.]+)=(.+)", arg)
            if match:
                key = match.group(1).upper()
                runtime_vars.set_var(key, match.group(2))
                log.diag(f"Setting forced test parameter {key} -> {match.group(2)}")
        if not runtime_vars.get_var("BACKEND"):
            runtime_vars.set_var("BACKEND", "qemu")

    def init(self, args: list[str] | None = None, registry: dict[str, str] | None = None) -> None:
        """Initialize variables, prepare the job and spawn autotest then the backend."""
        self._init_bmwqemu(args or [])
        if registry is not None:
            for component, value in sorted(registry.items()):
                variable = f"OS_AUTOINST_IMPL_{component}"
                runtime_vars.set_var(variable, value)
                log.diag(f"Component registry: {variable}={value}")
        self.prepare()
        self.start_autotest()
        self.create_backend()

    def exit_code_from_test_results(self) -> int:  # ruff: ignore[no-self-use]
        """Derive the process exit code from the stored test result files."""
        result_dir = Path(str(runtime_vars.get_var("RESULT_DIR") or "testresults"))
        results = sorted(result_dir.glob("result-*.json"))
        if not results:
            return EXIT_STATUS_ERR_NO_TESTS
        did_fail = False
        for result_file in results:
            payload = json.loads(result_file.read_text(encoding="utf-8"))
            result = payload.get("result")
            log.diag(f"Test result [{result_file}] {result}")
            if did_fail:
                continue
            did_fail = result not in {"ok", "softfail"}
        return EXIT_STATUS_ERR_FROM_TEST_RESULTS if did_fail else EXIT_STATUS_OK

    def handle_shutdown(self, return_code: list[int]) -> object:  # ruff: ignore[no-self-use]
        """Stop the VM and report whether the backend shut down cleanly."""
        if return_code[0]:
            return None
        clean_shutdown: object = None
        try:
            clean_shutdown = command_handler.get_backend().send_json({"cmd": "is_shutdown"})
            log.diag(f"backend shutdown state: {clean_shutdown if clean_shutdown is not None else '?'}")
        except Exception as err:  # ruff: ignore[blind-except]
            log.diag(f"backend shutdown state unavailable: {err}")
        try:
            command_handler.get_backend().send_json({"cmd": "stop_vm"})
        except Exception as err:  # ruff: ignore[blind-except]
            state.serialize_state("backend", f"unable to stop VM: {err}", error=True)
            return_code[0] = EXIT_STATUS_ERR
        return clean_shutdown


def _ensure_valid_vars() -> None:
    if not runtime_vars.get_var("CASEDIR"):
        raise RuntimeError(ERR_NO_CASEDIR)
