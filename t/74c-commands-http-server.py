# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

import http.client
import socket
import threading
import time
from pathlib import Path

import pytest

from os_autoinst import commands as cs
from os_autoinst import commands_app, ipc


class _RecordingClient:
    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []

    def send_json(self, message: dict[str, object]) -> None:
        self.messages.append(message)


def test_send_command_returns_matching_reply(tmp_path: Path) -> None:
    local, peer = socket.socketpair()
    try:
        app = cs.CommandApp(tmp_path, local)
        result: list[dict[str, object] | None] = []
        thread = threading.Thread(target=lambda: result.append(app.send_command({"cmd": "status"}, timeout=2)))
        thread.start()
        request = ipc.read_json(peer)
        assert request is not None
        deadline = time.monotonic() + 2
        while not app.pending and time.monotonic() < deadline:
            time.sleep(0.005)
        assert app.pending
        token = next(iter(app.pending))
        app.handle_isotovideo_message({"json_cmd_token": token, "answer": 42})
        thread.join(5)
        assert result[0] is not None
        assert result[0]["answer"] == 42
        assert app.pending == {}
    finally:
        local.close()
        peer.close()


def test_handle_isotovideo_message_ignores_unknown_token(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None)
    client = _RecordingClient()
    app.register_client(client)
    app.handle_isotovideo_message({"json_cmd_token": "missing", "answer": 3})
    assert client.messages == [{"answer": 3}]


def test_watch_isotovideo_forwards_object_messages_and_skips_other_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = cs.CommandApp(tmp_path, None)
    client = _RecordingClient()
    app.register_client(client)
    messages = iter([["not an object", {"answer": 1}], []])
    monkeypatch.setattr(commands_app.select, "select", lambda *_args: ([0], [], []))
    monkeypatch.setattr(ipc, "read_json", lambda *_args, **_kwargs: next(messages))
    event = threading.Event()
    cs.watch_isotovideo(app, 0, event)
    assert client.messages == [{"answer": 1}]
    assert event.is_set()


def test_http_server_dispatches_requests_and_websocket(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None, {"JOBTOKEN": "Hallo"})
    server = cs.CommandServer(("127.0.0.1", 0), app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("GET", "/Hallo/vars")
        response = connection.getresponse()
        assert response.status == 200
        response.read()
        connection.request(
            "POST",
            "/Hallo/broadcast",
            body=b'{"payload": 1}',
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        assert response.status == 200
        response.read()
        connection.close()
        with socket.create_connection(("127.0.0.1", port), timeout=5) as ws:
            key = "dGhlIHNhbXBsZSBub25jZQ=="
            request = (
                f"GET /Hallo/ws HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n\r\n"
            )
            ws.sendall(request.encode())
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = ws.recv(4096)
                if not chunk:
                    break
                data += chunk
            assert data.startswith(b"HTTP/1.1 101")
            assert b"Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" in data
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
