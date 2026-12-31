# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""WebSocket parity between the legacy and the Python command server."""

import io
import json
import socket
from pathlib import Path

import pytest
from migration_commands_parity import replace_token
from migration_commands_servers import (
    JOB,
    STATUS_ANSWER,
    InProcessServer,
    LegacyServer,
    make_workdir,
    post_json,
)
from migration_commands_ws import WS_BINARY, WS_CLOSE, WS_PING, WS_PONG, WS_TEXT, start_ws

from os_autoinst import commands as cs


@pytest.fixture
def parity_servers(tmp_path: Path):
    legacy = LegacyServer(make_workdir(tmp_path / "legacy"))
    python_server = InProcessServer(make_workdir(tmp_path / "python"))
    try:
        yield legacy.port, python_server.port
    finally:
        python_server.stop()
        legacy.stop()


def run_ws_cases(port: int) -> list[object]:
    """Drive the WebSocket command set against one server."""
    results: list[object] = []
    client = start_ws(port)
    try:
        client.send_json({"cmd": "set_pause_at_test", "name": "installation-welcome", "json_cmd_token": "client-token"})
        results.append(replace_token(client.recv_json()))

        client.send_frame(WS_TEXT, b"not json")
        client.expect_silence()

        client.send_json({"cmd": "status"})
        results.append(replace_token(client.recv_json()))

        client.send_json({"cmd": "multi_broadcast"})
        batches = sorted(client.recv_json()["batch"] for _ in range(2))
        results.append(batches)

        client.send_frame(WS_PING, b"ping-payload")
        results.append(client.recv_frame())

        client.send_frame(WS_BINARY, b"binary-payload")
        client.expect_silence()

        client.send_json({"cmd": "echo_long", "name": "n" * 200})
        results.append(replace_token(client.recv_json()))

        second = start_ws(port)
        status, _content_type, answer = post_json(port, f"/{JOB}/broadcast", {"stopping_test_execution": "foo"})
        results.extend(((status, answer), replace_token(client.recv_json()), replace_token(second.recv_json())))

        second.close()
        status, _content_type, answer = post_json(port, f"/{JOB}/broadcast", {"after": "disconnect"})
        results.extend(((status, answer), replace_token(client.recv_json())))

        status, _content_type, answer = post_json(port, f"/{JOB}/broadcast", {"payload": "z" * 70000})
        results.extend(((status, answer), replace_token(client.recv_json())))

        client.send_json({"cmd": "stop_processing_isotovideo_commands"})
        results.append(replace_token(client.recv_json()))
        client.send_json({"cmd": "status"})
        client.expect_silence(0.5)
        results.append("silent after stop")
    finally:
        client.close()
    return results


def test_websocket_messages_match_both_implementations(parity_servers) -> None:
    legacy_port, python_port = parity_servers
    legacy_results = run_ws_cases(legacy_port)
    python_results = run_ws_cases(python_port)

    assert python_results == legacy_results
    assert legacy_results[0] == {
        "cmd": "set_pause_at_test",
        "name": "installation-welcome",
        "response_for": "set_pause_at_test",
    }
    assert legacy_results[1] == STATUS_ANSWER
    assert legacy_results[2] == [1, 2]
    assert legacy_results[3] == (WS_PONG, b"ping-payload")
    status, answer = legacy_results[5]
    assert status == 200
    assert answer == {"status": "boradcast done"}


def test_websocket_handshake_accepts_missing_key(parity_servers) -> None:
    for port in parity_servers:
        with socket.create_connection(("localhost", port), timeout=5) as connection:
            request = f"GET /{JOB}/ws HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n"
            connection.sendall(request.encode())
            data = b""
            while b"\r\n\r\n" not in data:
                data += connection.recv(4096)
        head = data.decode()
        assert head.startswith("HTTP/1.1 101 "), head
        assert f"Sec-WebSocket-Accept: {cs.websocket_accept('')}" in head


def test_websocket_accept_vector() -> None:
    assert cs.websocket_accept("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
    assert cs.websocket_accept("") == "Kfh9QIsMVZcl6xEPYxPHzW8SZ8w="


def test_encode_ws_frame_sizes() -> None:
    assert cs.encode_ws_frame(WS_TEXT, b"a")[1] == 1
    medium = cs.encode_ws_frame(WS_TEXT, b"a" * 126)
    assert medium[1] == 126
    assert medium[2:4] == b"\x00\x7e"
    large = cs.encode_ws_frame(WS_TEXT, b"a" * 65536)
    assert large[1] == 127
    assert len(large) == 10 + 65536


def client_frame(opcode: int, payload: bytes) -> bytes:
    """Return one masked client frame."""
    mask = b"\x01\x02\x03\x04"
    masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    length = len(payload)
    if length <= 125:
        header = bytes([0x80 | opcode, 0x80 | length])
    elif length <= 65535:
        header = bytes([0x80 | opcode, 0x80 | 126]) + length.to_bytes(2, "big")
    else:
        header = bytes([0x80 | opcode, 0x80 | 127]) + length.to_bytes(8, "big")
    return header + mask + masked


def test_serve_websocket_control_frames(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None)
    incoming = b"".join(
        [
            client_frame(WS_PING, b"ping"),
            client_frame(WS_BINARY, b"ignored"),
            client_frame(WS_TEXT, b'{"cmd": "status"}'),
            client_frame(WS_CLOSE, b""),
        ],
    )
    outgoing = io.BytesIO()
    cs.serve_websocket(app, io.BytesIO(incoming), outgoing)
    assert app.clients == {}
    assert cs.read_ws_frame(io.BytesIO(outgoing.getvalue())) == (WS_PONG, b"ping")

    cs.serve_websocket(app, io.BytesIO(b""), io.BytesIO())
    assert app.clients == {}


def test_websocket_client_registers_and_unregisters(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None)
    stream = io.BytesIO()
    cs.serve_websocket(app, io.BytesIO(client_frame(WS_TEXT, json.dumps({"cmd": "x"}).encode())), stream)
    assert app.client_counter == 1
