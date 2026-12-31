# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""TCP to WebSocket proxy replacing ``script/dewebsockify`` and ``Dewebsockify.pm``.

The replacement is a plain socket implementation so the package does not add a
Python WebSocket dependency; the framing and handshake live in this module.
"""

from __future__ import annotations

import base64
import os
import select
import socket
import ssl
import struct
import sys
from contextlib import suppress
from typing import Protocol
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
USAGE = (
    "Usage: dewebsockify --websocketurl <URL> [--listenport <PORT>] [--cookie <COOKIE>] "
    "[--loglevel <LEVEL>] [--insecure]"
)
OPCODE_CONTINUATION = 0x0
OPCODE_TEXT = 0x1
OPCODE_BINARY = 0x2
OPCODE_CLOSE = 0x8
OPCODE_PING = 0x9
OPCODE_PONG = 0xA
MAX_MESSAGE = 1024**3
DEFAULT_PORT = 5900
DEFAULT_LOGLEVEL = "info"
FRAME_LENGTH_EXTENDED = 126
FRAME_LENGTH_LONG = 127
FRAME_MAX_STANDARD = 65536
ERR_ARGS = "Arguments must be a hash reference!"
ERR_NO_URL = "websocket URL missing\n"
ERR_HANDSHAKE = "websocket handshake failed"
ERR_CLOSED = "websocket closed"


class Logger(Protocol):
    """Log interface used by the proxy."""

    def info(self, message: str) -> None:
        """Log an informational message."""
        ...

    def err(self, message: str) -> None:
        """Log an error message."""
        ...

    def debug(self, message: str) -> None:
        """Log a debug message."""
        ...


class Stream(Protocol):
    """Raw client connection."""

    def read(self) -> bytes | None:
        """Return bytes from the raw client or None when it closed."""
        ...

    def write(self, data: bytes) -> object:
        """Write bytes to the raw client."""
        ...

    def close_gracefully(self) -> object:
        """Close the raw client."""
        ...


class Connection(Protocol):
    """WebSocket connection used by the proxy."""

    def send(self, data: bytes) -> object:
        """Send one binary message."""
        ...

    def recv(self) -> bytes | None:
        """Return one binary message or None on close."""
        ...

    def close(self) -> object:
        """Close the connection."""
        ...


class _FileLogger:
    def __init__(self, level: str = DEFAULT_LOGLEVEL, stream: object = None) -> None:
        self.level = level
        self.stream = stream if stream is not None else sys.stderr

    def _emit(self, level: str, message: str) -> None:
        if level == "debug" and self.level != "debug":
            return
        self.stream.write(f"[{level}] {message}\n")  # type: ignore[attr-defined]

    def info(self, message: str) -> None:
        """Log an informational message."""
        self._emit("info", message)

    def err(self, message: str) -> None:
        """Log an error message."""
        self._emit("error", message)

    def debug(self, message: str) -> None:
        """Log a debug message."""
        self._emit("debug", message)


class WebSocketConnection:
    """Minimal RFC 6455 client connection over an existing socket."""

    def __init__(self, sock: socket.socket, initial: bytes = b"") -> None:
        """Store the connected socket and any bytes already read past the handshake."""
        self.sock = sock
        self._buffer = initial
        self.closed = False

    def fileno(self) -> int:
        """Return the socket file descriptor for select."""
        return self.sock.fileno()

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < FRAME_LENGTH_EXTENDED:
            header.append(0x80 | length)
        elif length < FRAME_MAX_STANDARD:
            header.append(0x80 | FRAME_LENGTH_EXTENDED)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | FRAME_LENGTH_LONG)
            header.extend(struct.pack("!Q", length))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send(self, data: bytes) -> None:
        """Send one masked binary frame."""
        self._send_frame(OPCODE_BINARY, data)

    def _read_exactly(self, count: int) -> bytes:
        while len(self._buffer) < count:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionResetError(ERR_CLOSED)
            self._buffer += chunk
        data, self._buffer = self._buffer[:count], self._buffer[count:]
        return data

    def _read_frame(self) -> tuple[int, bytes]:
        first, second = self._read_exactly(2)
        opcode = first & 0x0F
        length = second & 0x7F
        masked = bool(second & 0x80)
        if length == FRAME_LENGTH_EXTENDED:
            length = struct.unpack("!H", self._read_exactly(2))[0]
        elif length == FRAME_LENGTH_LONG:
            length = struct.unpack("!Q", self._read_exactly(8))[0]
        mask = self._read_exactly(4) if masked else b""
        payload = self._read_exactly(length)
        if masked:
            payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        return opcode, payload

    def recv(self) -> bytes | None:
        """Return the next binary payload, answering pings and echoing closes."""
        while True:
            opcode, payload = self._read_frame()
            if opcode == OPCODE_BINARY:
                return payload
            if opcode == OPCODE_TEXT:
                return payload
            if opcode == OPCODE_PING:
                self._send_frame(OPCODE_PONG, payload)
            elif opcode == OPCODE_CLOSE:
                self.closed = True
                return None
            elif opcode == OPCODE_CONTINUATION:
                return payload

    def close(self) -> None:
        """Send a close frame and close the socket."""
        if not self.closed:
            self._send_frame(OPCODE_CLOSE, b"")
            self.closed = True
        self.sock.close()


class SocketStream:
    """Raw TCP client wrapper with the Stream interface."""

    def __init__(self, sock: socket.socket) -> None:
        """Wrap an accepted socket."""
        self.sock = sock

    def fileno(self) -> int:
        """Return the socket file descriptor."""
        return self.sock.fileno()

    def read(self) -> bytes | None:
        """Read bytes from the client or return None on close."""
        try:
            chunk = self.sock.recv(65536)
        except OSError:
            return None
        return chunk or None

    def write(self, data: bytes) -> None:
        """Write bytes to the client, ignoring a closed peer."""
        with suppress(OSError):
            self.sock.sendall(data)

    def close_gracefully(self) -> None:
        """Close the socket."""
        self.sock.close()


def _handshake_request(host: str, path: str, cookie: str | None, key: str) -> bytes:
    headers = [
        f"GET {path or '/'} HTTP/1.1",
        f"Host: {host}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {key}",
        "Sec-WebSocket-Version: 13",
        "Pragma: no-cache",
        "Sec-WebSocket-Protocol: binary, vmware-vvc",
    ]
    if cookie:
        headers.append(f"Cookie: {cookie}")
    return ("\r\n".join(headers) + "\r\n\r\n").encode()


def _read_headers(sock: socket.socket) -> tuple[bytes, bytes]:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError(ERR_HANDSHAKE)
        data += chunk
    head, _, remainder = data.partition(b"\r\n\r\n")
    return head + b"\r\n\r\n", remainder


def _open_socket(host: str, port: int, *, secure: bool, insecure: bool) -> socket.socket:
    sock = socket.create_connection((host, port))
    if not secure:
        return sock
    context = ssl.create_default_context()
    if insecure:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context.wrap_socket(sock, server_hostname=host)


def connect(ws_url: str, cookie: str | None = None, *, insecure: bool = False) -> WebSocketConnection:
    """Open a WebSocket client connection for a ws:// or wss:// URL."""
    parsed = urlsplit(ws_url)
    secure = parsed.scheme == "wss"
    host = parsed.hostname or ""
    port = parsed.port or (443 if secure else 80)
    sock = _open_socket(host, port, secure=secure, insecure=insecure)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall(_handshake_request(parsed.netloc, parsed.path, cookie, key))
    response, initial = _read_headers(sock)
    status = response.split(b"\r\n", 1)[0]
    if b" 101 " not in status:
        sock.close()
        raise ConnectionError(status.decode(errors="replace"))
    return WebSocketConnection(sock, initial)


def _connect_with_log(log: Logger, ws_url: str, cookie: str | None, *, insecure: bool) -> Connection | None:
    try:
        connection = connect(ws_url, cookie, insecure=insecure)
    except OSError as err:
        message = f"WebSocket connection error: {err}"
        log.err(message)
        return None
    log.info("WebSocket connection established")
    return connection


def establish_websocket_connection(  # ruff: ignore[too-many-arguments]
    log: Logger,
    ws_url: str,
    stream: Stream | None,
    *,
    tosend: list[bytes],
    cookie: str | None = None,
    insecure: bool = False,
) -> Connection | None:
    """Connect to the WebSocket server and flush queued raw bytes."""
    message = f"Establishing WebSocket connection to {ws_url}"
    log.info(message)
    tosend.clear()
    connection = _connect_with_log(log, ws_url, cookie, insecure=insecure)
    if connection is None:
        if stream is not None:
            stream.close_gracefully()
        return None
    for queued in tosend:
        connection.send(queued)
    tosend.clear()
    return connection


class Proxy:
    """Listen on a TCP port and forward one client to the WebSocket server."""

    def __init__(  # ruff: ignore[too-many-arguments]
        self,
        ws_url: str,
        port: int = DEFAULT_PORT,
        cookie: str | None = None,
        loglevel: str = DEFAULT_LOGLEVEL,
        *,
        insecure: bool = False,
        logger: Logger | None = None,
    ) -> None:
        """Store the proxy configuration."""
        self.ws_url = ws_url
        self.port = port
        self.cookie = cookie
        self.loglevel = loglevel
        self.insecure = insecure
        self.log = logger if logger is not None else _FileLogger(loglevel)
        self.client_active = False
        self.connection: Connection | None = None
        self.stream: Stream | None = None

    def _serve_client(self, sock: socket.socket) -> None:
        stream = SocketStream(sock)
        self.stream = stream
        self.log.info("Client accepted")
        self.connection = establish_websocket_connection(
            self.log,
            self.ws_url,
            stream,
            tosend=[],
            cookie=self.cookie,
            insecure=self.insecure,
        )
        if self.connection is None:
            return
        self._pump(stream, self.connection)

    def _pump(self, stream: Stream, connection: Connection) -> None:
        while True:
            ready, _, _ = select.select([stream, connection], [], [])  # type: ignore[list-item]
            for source in ready:
                if source is connection:
                    data = connection.recv()
                    if data is None:
                        self.log.info("WebSocket closed with status 1000.")
                        stream.close_gracefully()
                        return
                    stream.write(data)
                else:
                    raw = stream.read()
                    if raw is None:
                        self.log.info("Client closed connection")
                        connection.close()
                        return
                    connection.send(raw)

    def serve_forever(self) -> None:
        """Accept clients until the process is stopped."""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("", self.port))
        server.listen(1)
        message = f"Listening on port {self.port}"
        self.log.info(message)
        try:
            while True:
                client, _ = server.accept()
                if self.client_active:
                    self.log.info("Rejecting new client; already one client connected")
                    client.close()
                    continue
                self.client_active = True
                try:
                    self._serve_client(client)
                finally:
                    self.client_active = False
        finally:
            server.close()


def main(args: dict[str, object] | None) -> int:
    """Validate the CLI arguments and run the proxy."""
    if args is None or not isinstance(args, dict):
        raise RuntimeError(ERR_ARGS)
    ws_url = args.get("websocketurl")
    if not ws_url:
        raise RuntimeError(ERR_NO_URL)
    port = int(args.get("listenport") or DEFAULT_PORT)  # type: ignore[arg-type]
    cookie = args.get("cookie")
    loglevel = str(args.get("loglevel") or DEFAULT_LOGLEVEL)
    Proxy(
        str(ws_url),
        port=port,
        cookie=str(cookie) if cookie else None,
        loglevel=loglevel,
        insecure=bool(args.get("insecure")),
    ).serve_forever()
    return 0
