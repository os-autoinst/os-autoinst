# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Minimal RFC 6455 client for the command server WebSocket tests."""

import base64
import json
import os
import socket
import struct

import pytest
from migration_commands_servers import JOB

WS_TEXT = 0x1
WS_BINARY = 0x2
WS_CLOSE = 0x8
WS_PING = 0x9
WS_PONG = 0xA


class WsClient:
    """Minimal RFC 6455 client used by the WebSocket tests."""

    def __init__(self, port: int, path: str) -> None:
        """Open and hand-shake one WebSocket connection."""
        self.socket = socket.create_connection(("localhost", port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET {path} HTTP/1.1\r\nHost: localhost:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.socket.sendall(request.encode())
        data = b""
        while b"\r\n\r\n" not in data:
            data += self.socket.recv(4096)
        head, self.buffer = data.split(b"\r\n\r\n", 1)
        assert head.startswith(b"HTTP/1.1 101"), head

    def send_json(self, message: object) -> None:
        """Send one JSON text frame."""
        self.send_frame(WS_TEXT, json.dumps(message).encode())

    def send_frame(self, opcode: int, payload: bytes) -> None:
        """Send one masked client frame."""
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length <= 125:
            header.append(0x80 | length)
        elif length <= 65535:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        self.socket.sendall(bytes(header) + mask + masked)

    def _read(self, count: int) -> bytes:
        while len(self.buffer) < count:
            chunk = self.socket.recv(4096)
            if not chunk:
                raise EOFError("connection closed")
            self.buffer += chunk
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def recv_frame(self, timeout: float = 5) -> tuple[int, bytes]:
        """Receive one server frame."""
        self.socket.settimeout(timeout)
        first, second = self._read(2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._read(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._read(8))[0]
        return first & 0x0F, self._read(length)

    def recv_json(self, timeout: float = 5) -> object:
        """Receive one JSON text frame."""
        opcode, payload = self.recv_frame(timeout)
        assert opcode == WS_TEXT, opcode
        return json.loads(payload)

    def expect_silence(self, timeout: float = 0.3) -> None:
        """Assert that no frame arrives within the timeout."""
        with pytest.raises((socket.timeout, TimeoutError)):
            self.recv_frame(timeout)

    def close(self) -> None:
        """Close the connection."""
        self.socket.close()


def start_ws(port: int) -> WsClient:
    """Open the WebSocket route of one server."""
    return WsClient(port, f"/{JOB}/ws")
