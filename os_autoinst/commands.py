# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Daemon lifecycle and start_server entry point of the command server.

``python -m os_autoinst.commands`` serves the routes implemented in
``os_autoinst.commands_http`` and the WebSocket channel from
``os_autoinst.commands_app``.
"""

from __future__ import annotations

import argparse
import os
import select
import signal
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import threading
from pathlib import Path
from typing import IO, Any

from os_autoinst import vars as runtime_vars
from os_autoinst.commands_app import CommandApp, serve_websocket, watch_isotovideo
from os_autoinst.commands_http import (
    CommandHandler,
    CommandServer,
    RouteHandler,
    dispatch,
    parse_query,
)
from os_autoinst.commands_protocol import (
    DEFAULT_RESPONSE_TIMEOUT,
    DEFAULT_STARTUP_TIMEOUT,
    DEVELOPER_MODE_MAJOR_VERSION,
    DEVELOPER_MODE_MINOR_VERSION,
    ERR_EXITED,
    ERR_STARTUP,
    ERR_TIMEOUT,
    INTERFACE_VERSION,
    NOT_FOUND,
    UNAVAILABLE,
    WS_BINARY,
    WS_CLOSE,
    WS_PING,
    WS_PONG,
    WS_TEXT,
    Request,
    Response,
    build_cpio,
    content_type_for,
    developer_mode_versions,
    encode_ws_frame,
    exceeds_limit,
    hashed_string,
    is_allowed_path,
    json_response,
    make_cpio_entry,
    make_cpio_trailer,
    max_message_size,
    parse_multipart,
    read_ws_frame,
    serve_file,
    serve_path,
    text_response,
    websocket_accept,
    websocket_accept_for,
)

__all__ = [
    "DEFAULT_RESPONSE_TIMEOUT",
    "DEVELOPER_MODE_MAJOR_VERSION",
    "DEVELOPER_MODE_MINOR_VERSION",
    "INTERFACE_VERSION",
    "NOT_FOUND",
    "UNAVAILABLE",
    "WS_BINARY",
    "WS_CLOSE",
    "WS_PING",
    "WS_PONG",
    "WS_TEXT",
    "CommandApp",
    "CommandHandler",
    "CommandServer",
    "Request",
    "Response",
    "RouteHandler",
    "ServerProcess",
    "build_cpio",
    "content_type_for",
    "developer_mode_versions",
    "dispatch",
    "encode_ws_frame",
    "exceeds_limit",
    "hashed_string",
    "is_allowed_path",
    "json_response",
    "main",
    "make_cpio_entry",
    "make_cpio_trailer",
    "max_message_size",
    "parse_multipart",
    "parse_query",
    "read_ws_frame",
    "run_daemon",
    "serve_file",
    "serve_path",
    "serve_websocket",
    "start_server",
    "text_response",
    "watch_isotovideo",
    "websocket_accept",
    "websocket_accept_for",
]


def _report_status(status_fh: IO[str] | None, line: str) -> None:
    if status_fh is None:
        return
    status_fh.write(line + "\n")
    status_fh.flush()
    status_fh.close()


def _install_stop_handler(stop_event: threading.Event) -> Any:  # ruff: ignore[any-type]
    if threading.current_thread() is not threading.main_thread():
        return None

    def _stop(_signum: int, _frame: object) -> None:
        stop_event.set()

    return signal.signal(signal.SIGTERM, _stop), signal.signal(signal.SIGINT, _stop)


def _restore_signal_handlers(previous: Any) -> None:  # ruff: ignore[any-type]
    if previous is not None:
        signal.signal(signal.SIGTERM, previous[0])
        signal.signal(signal.SIGINT, previous[1])


def _close_fd(descriptor: int | socket.socket) -> None:
    if isinstance(descriptor, socket.socket):
        descriptor.close()
    else:
        os.close(descriptor)


def run_daemon(port: int, isotovideo: int | socket.socket, status_fh: IO[str] | None = None) -> None:
    """Serve the command API until the isotovideo pipe closes or the server stops."""
    runtime_vars.load_vars(Path.cwd() / "vars.json")
    app = CommandApp(Path.cwd(), isotovideo, runtime_vars.to_dict())
    try:
        server = CommandServer(("", port), app)
    except OSError as err:
        _report_status(status_fh, f"error: {err}")
        raise
    stop_event = threading.Event()
    previous = _install_stop_handler(stop_event)
    _report_status(status_fh, f"ok {server.server_address[1]}")
    watcher = threading.Thread(target=watch_isotovideo, args=(app, isotovideo, stop_event), daemon=True)
    watcher.start()
    try:
        while not stop_event.is_set():
            server.handle_request()
    finally:
        server.server_close()
        stop_event.set()
        watcher.join(timeout=5)
        _restore_signal_handlers(previous)
        _close_fd(isotovideo)


class ServerProcess:
    """Handle for a spawned command server process."""

    def __init__(self, process: subprocess.Popen[bytes], port: int) -> None:
        """Store the process and the port it bound."""
        self.process = process
        self.port = port

    def is_running(self) -> bool:
        """Return whether the daemon is still running."""
        return self.process.poll() is None

    def stop(self) -> None:
        """Terminate the daemon and reap it."""
        if self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()

    @property
    def exit_status(self) -> int | None:
        """Daemon exit status, or None while it runs."""
        return self.process.returncode


def _read_status_line(status_fd: int, timeout: float) -> str:
    readable, _, _ = select.select([status_fd], [], [], timeout)
    if not readable:
        return f"error: {ERR_TIMEOUT}"
    return os.read(status_fd, 4096).decode(errors="replace").strip()


def _status_port(status: str, port: int) -> int:
    if status.startswith("ok "):
        return int(status.removeprefix("ok "))
    reason = status.removeprefix("error: ") or ERR_EXITED
    msg = ERR_STARTUP.format(port=port, reason=reason.strip())
    raise RuntimeError(msg)


def start_server(port: int, timeout: float = DEFAULT_STARTUP_TIMEOUT) -> tuple[ServerProcess, socket.socket]:
    """Start the command server in its own process and return it with the isotovideo end."""
    child, isotovideo = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    status_reader, status_writer = os.pipe()
    package_parent = str(Path(__file__).resolve().parent.parent)
    env = os.environ.copy()
    env["PYTHONPATH"] = package_parent + os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else package_parent
    command = [
        sys.executable,
        "-m",
        "os_autoinst.commands",
        "--port",
        str(port),
        "--isotovideo-fd",
        str(isotovideo.fileno()),
        "--status-fd",
        str(status_writer),
    ]
    process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
        command,
        pass_fds=(isotovideo.fileno(), status_writer),
        env=env,
    )
    isotovideo.close()
    os.close(status_writer)
    try:
        status = _read_status_line(status_reader, timeout)
    finally:
        os.close(status_reader)
    try:
        bound_port = _status_port(status, port)
    except RuntimeError:
        process.kill()
        process.wait()
        child.close()
        raise
    return ServerProcess(process, bound_port), child


def _status_stream(status_fd: int | None) -> IO[str] | None:
    return os.fdopen(status_fd, "w", buffering=1) if status_fd is not None else None


def main(argv: list[str] | None = None) -> int:
    """Run the command server as ``python -m os_autoinst.commands``."""
    parser = argparse.ArgumentParser(prog="os_autoinst.commands", description="os-autoinst command server")
    parser.add_argument("--port", type=int, required=True, help="port to bind, 0 for an ephemeral port")
    parser.add_argument("--isotovideo-fd", type=int, required=True, help="file descriptor of the isotovideo pipe")
    parser.add_argument("--status-fd", type=int, default=None, help="file descriptor receiving the startup status")
    args = parser.parse_args(argv)
    try:
        run_daemon(args.port, args.isotovideo_fd, _status_stream(args.status_fd))
    except OSError as err:
        sys.stderr.write(f"cmdsrv: failed to run daemon on port {args.port}: {err}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
