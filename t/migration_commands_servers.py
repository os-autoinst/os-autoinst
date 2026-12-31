# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Server processes and the fake isotovideo used by the command server parity tests."""

import contextlib
import http.client
import json
import os
import select
import shutil
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import threading
import time
from pathlib import Path

from os_autoinst import ipc
from os_autoinst.commands import developer_mode_versions, hashed_string, run_daemon, start_server

REPO = Path(__file__).resolve().parent.parent
DATA_DIR = REPO / "t" / "data"
LEGACY_SCRIPT = DATA_DIR / "commands" / "legacy_commands_server.pl"
PERL = "/usr/bin/perl"
JOB = "Hallo"
MAX_BODY = 0.000001 * 1024**3
UNSET = object()

STATUS_ANSWER = {
    "tags": ["foo", "bar"],
    "running": "welcome",
    "current_test_full_name": "installation-welcome",
    "current_api_function": None,
    "pause_test_name": "foo",
    "pause_on_screen_mismatch": False,
    "pause_on_next_command": 0,
    "pause_on_failure": 0,
    "test_execution_paused": 0,
    "version": 60,
    **developer_mode_versions(),
}


def workdir_vars() -> dict[str, object]:
    """Return the variables both servers start with."""
    return {
        "JOBTOKEN": JOB,
        "CASEDIR": str(DATA_DIR / "tests"),
        "ASSETDIR": str(DATA_DIR / "assets"),
        "UPLOAD_MAX_MESSAGE_SIZE_GB": MAX_BODY / 1024**3,
    }


def make_workdir(tmp_path: Path) -> Path:
    """Populate a job directory with the files every route expects."""
    pool = tmp_path / "pool"
    pool.mkdir(parents=True)
    shutil.copy(DATA_DIR / "pool" / "01377524-autoinst.xml", pool)
    (pool / "current_script").write_text("SCRIPT", encoding="utf-8")
    (pool / "a-file").write_text("", encoding="utf-8")
    (pool / hashed_string("some-temp")).write_text("TEMP_CONTENT", encoding="utf-8")
    (pool / "vars.json").write_text(json.dumps(workdir_vars()), encoding="utf-8")
    return pool


def free_port() -> int:
    """Return a currently unused TCP port."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def read_status_line(fd: int, timeout: float) -> str:
    """Read one line from a pipe with a timeout."""
    readable, _, _ = select.select([fd], [], [], timeout)
    if not readable:
        raise TimeoutError("no status line")
    return os.read(fd, 4096).decode(errors="replace").strip()


def http_request(
    port: int,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    host: str = "localhost",
    timeout: float = 15,
) -> tuple[int, str, bytes]:
    """Send one HTTP request and return status, content type and body."""
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.getheader("Content-Type", ""), response.read()
    finally:
        connection.close()


def post_json(port: int, path: str, payload: object) -> tuple[int, str, object]:
    """POST one JSON body and return status, content type and decoded answer."""
    body = json.dumps(payload).encode()
    status, content_type, raw = http_request(port, "POST", path, body, {"Content-Type": "application/json"})
    return status, content_type, json.loads(raw) if raw else None


def wait_until_serving(port: int, process: subprocess.Popen | None = None, timeout: float = 30) -> None:
    """Poll a server until it answers a request for an unknown path with 404."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if http_request(port, "GET", "/NEVEREVER", timeout=1)[0] == 404:
                return
        except OSError:
            pass
        if process is not None and process.poll() is not None:
            msg = f"server exited with {process.returncode}"
            raise RuntimeError(msg)
        time.sleep(0.05)
    msg = f"server on port {port} did not start"
    raise TimeoutError(msg)


class LegacyServer:
    """The legacy Perl command server in its own process."""

    def __init__(self, workdir: Path) -> None:
        """Start the Perl helper against the given job directory."""
        if not LEGACY_SCRIPT.is_file():
            import pytest  # ruff: ignore[import-outside-top-level]

            pytest.skip("legacy command server removed with the Perl implementation")
        self.workdir = workdir
        self.port = free_port()
        self.log_path = workdir / "legacy.log"
        self.log = self.log_path.open("w")
        env = os.environ.copy()
        env["OS_AUTOINST_ROOT"] = str(REPO)
        self.process = subprocess.Popen(  # ruff: ignore[start-process-with-no-shell, subprocess-without-shell-equals-true]
            [PERL, str(LEGACY_SCRIPT), str(self.port), str(workdir)],
            stdout=self.log,
            stderr=subprocess.STDOUT,
            env=env,
        )
        try:
            wait_until_serving(self.port, self.process)
        except Exception:
            self.process.kill()
            raise

    def stop(self) -> None:
        """Stop the helper and its daemon child."""
        self.process.terminate()
        try:
            self.process.wait(timeout=20)
        finally:
            self.log.close()


class FakeIsotovideo(threading.Thread):
    """Answer isotovideo commands in the tests with the shared payloads."""

    def __init__(self, connection: socket.socket) -> None:
        """Store the pipe end to answer on."""
        super().__init__(daemon=True)
        self.connection = connection

    def run(self) -> None:
        """Read commands until the server closes the pipe."""
        while True:
            message = ipc.read_json(self.connection)
            if message is None:
                return
            for reply in fake_replies(message):
                ipc.send_json(self.connection, reply)

    def stop(self) -> None:
        """Wake the reader and close the pipe end."""
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_RDWR)
        self.connection.close()


def fake_replies(message: dict[str, object]) -> list[dict[str, object]]:
    """Return the replies the fake isotovideo sends for one command."""
    command = message.get("cmd")
    token = message.get("json_cmd_token")
    if command == "version":
        return [{"VERSION": "COOL", "params": message.get("params"), "json_cmd_token": token}]
    if command == "status":
        return [dict(STATUS_ANSWER, json_cmd_token=token)]
    if command == "stop_processing_isotovideo_commands":
        return [{"stop_processing_isotovideo_commands": 1}]
    if command == "multi_broadcast":
        return [{"batch": 1, "json_cmd_token": token}, {"batch": 2, "json_cmd_token": token}]
    reply = {key: value for key, value in message.items() if key != "params"}
    reply["response_for"] = command
    return [reply]


class InProcessServer:
    """The Python command server running in a thread of the test process."""

    def __init__(self, workdir: Path) -> None:
        """Start the daemon in a thread and answer isotovideo commands."""
        self.workdir = workdir
        self.child, isotovideo = socket.socketpair()
        status_reader, status_writer = os.pipe()
        previous = Path.cwd()
        os.chdir(workdir)
        try:
            self.thread = threading.Thread(
                target=run_daemon,
                args=(0, isotovideo, os.fdopen(status_writer, "w")),
                daemon=True,
            )
            self.thread.start()
            line = read_status_line(status_reader, 10)
        finally:
            os.chdir(previous)
            os.close(status_reader)
        if not line.startswith("ok "):
            raise RuntimeError(line)
        self.port = int(line.split()[1])
        self.fake = FakeIsotovideo(self.child)
        self.fake.start()

    def stop(self) -> None:
        """Close the isotovideo pipe and wait until the daemon thread ended."""
        self.fake.stop()
        self.thread.join(10)
        if self.thread.is_alive():
            raise AssertionError("in-process command server did not stop")


class SpawnedServer:
    """The Python command server started through start_server()."""

    def __init__(self, workdir: Path) -> None:
        """Spawn the daemon with the job directory as working directory."""
        self.workdir = workdir
        previous = Path.cwd()
        os.chdir(workdir)
        try:
            self.process, self.child = start_server(0)
        finally:
            os.chdir(previous)
        self.port = self.process.port
        self.fake = FakeIsotovideo(self.child)
        self.fake.start()

    def stop(self) -> None:
        """Stop the fake isotovideo and the daemon process."""
        self.fake.stop()
        self.process.stop()
