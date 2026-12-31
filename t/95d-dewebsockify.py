# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# This suite pins the proxy contract from t/39 without a real network.
# Frame helpers build the same masked and extended frames a server sends,
# so the parser is tested against the RFC layout and not against itself.
# Select and socket seams are replaced per test, and the server tests stop
# by raising KeyboardInterrupt through the accept seam, which also proves
# the finally block always closes the listening socket.
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable, no-self-use, subprocess-without-shell-equals-true, start-process-with-partial-path, boolean-type-hint-positional-argument, boolean-default-value-positional-argument, compare-to-empty-string, suspicious-subprocess-import, undocumented-magic-method, unnecessary-lambda, unspecified-encoding, unused-import, mutable-class-default, f-string-missing-placeholders, non-self-return-type, pytest-raises-with-multiple-statements, float-equality-comparison, boolean-positional-value-in-call, import-outside-top-level, subclass-builtin]

import socket
import struct

import pytest

from os_autoinst.isotovideo import dewebsockify


class FakeSocket:
    def __init__(self, incoming: bytes = b"") -> None:
        self.incoming = bytearray(incoming)
        self.sent = b""
        self.closed = False

    def fileno(self) -> int:
        return 3

    def recv(self, size: int) -> bytes:
        if not self.incoming:
            return b""
        chunk = bytes(self.incoming[:size])
        del self.incoming[:size]
        return chunk

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def close(self) -> None:
        self.closed = True


def frame(opcode: int, payload: bytes, masked: bool = False) -> bytes:
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header.append((0x80 if masked else 0) | length)
    elif length < 65536:
        header.append((0x80 if masked else 0) | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append((0x80 if masked else 0) | 127)
        header.extend(struct.pack("!Q", length))
    if masked:
        mask = b"\x01\x02\x03\x04"
        header.extend(mask)
        payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return bytes(header) + payload


def test_logger_levels() -> None:
    stream = FakeStream()
    logger = dewebsockify._FileLogger("info", stream)
    logger.info("i")
    logger.err("e")
    logger.debug("d")
    assert stream.written == ["[info] i\n", "[error] e\n"]
    debug_logger = dewebsockify._FileLogger("debug", stream)
    debug_logger.debug("d")
    assert stream.written[-1] == "[debug] d\n"


class FakeStream:
    def __init__(self) -> None:
        self.written: list[str] = []

    def write(self, data: str) -> None:
        self.written.append(data)


def test_send_frame_lengths() -> None:
    sock = FakeSocket()
    connection = dewebsockify.WebSocketConnection(sock)
    assert connection.fileno() == 3
    connection.send(b"x" * 10)
    connection.send(b"x" * 300)
    connection.send(b"x" * 70_000)
    assert sock.sent.startswith(b"\x82")


def test_recv_frame_types() -> None:
    payload = b"binary"
    extended = b"x" * 200
    long_payload = b"y" * 70_000
    sock = FakeSocket(
        frame(2, payload, masked=True)
        + frame(1, b"text")
        + frame(0, b"cont")
        + frame(2, extended)
        + frame(2, long_payload)
        + frame(10, b"pong")
        + frame(2, b"after-pong")
    )
    connection = dewebsockify.WebSocketConnection(sock)
    assert connection.recv() == payload
    assert connection.recv() == b"text"
    assert connection.recv() == b"cont"
    assert connection.recv() == extended
    assert connection.recv() == long_payload
    assert connection.recv() == b"after-pong"


def test_recv_ping_and_close() -> None:
    sock = FakeSocket(frame(9, b"ping") + frame(8, b""))
    connection = dewebsockify.WebSocketConnection(sock)
    assert connection.recv() is None
    assert b"\x8a" in sock.sent
    assert connection.closed


def test_recv_eof() -> None:
    connection = dewebsockify.WebSocketConnection(FakeSocket(b""))
    with pytest.raises(ConnectionResetError, match="websocket closed"):
        connection.recv()


def test_close() -> None:
    sock = FakeSocket()
    connection = dewebsockify.WebSocketConnection(sock)
    connection.close()
    assert sock.closed and sock.sent
    connection.close()


def test_socket_stream() -> None:
    sock = FakeSocket(b"data")
    stream = dewebsockify.SocketStream(sock)
    assert stream.fileno() == 3
    assert stream.read() == b"data"
    assert stream.read() is None
    stream.write(b"out")
    assert sock.sent == b"out"
    stream.close_gracefully()
    assert sock.closed

    failing = FakeSocket()
    failing.sendall = lambda data: (_ for _ in ()).throw(OSError("closed"))
    dewebsockify.SocketStream(failing).write(b"out")
    raising = FakeSocket()
    raising.recv = lambda size: (_ for _ in ()).throw(OSError("closed"))
    assert dewebsockify.SocketStream(raising).read() is None


def test_handshake_request() -> None:
    request = dewebsockify._handshake_request("example.com", "", None, "key")
    assert b"GET / HTTP/1.1" in request
    assert b"Cookie" not in request
    request = dewebsockify._handshake_request("example.com", "/path", "cookie", "key")
    assert b"Cookie: cookie" in request


def test_read_headers() -> None:
    sock = FakeSocket(b"HTTP/1.1 101 Switching Protocols\r\n\r\nrest")
    headers, remainder = dewebsockify._read_headers(sock)
    assert b"\r\n\r\n" in headers
    assert remainder == b"rest"
    with pytest.raises(ConnectionError, match="handshake failed"):
        dewebsockify._read_headers(FakeSocket(b""))


def test_open_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    plain = FakeSocket()
    monkeypatch.setattr(dewebsockify.socket, "create_connection", lambda address: plain)
    assert dewebsockify._open_socket("host", 80, secure=False, insecure=False) is plain

    wrapped: list[object] = []
    context = type(
        "Context",
        (),
        {
            "check_hostname": True,
            "verify_mode": 0,
            "wrap_socket": lambda self, sock, server_hostname: wrapped.append(server_hostname) or sock,
        },
    )()
    monkeypatch.setattr(dewebsockify.ssl, "create_default_context", lambda: context)
    secure = FakeSocket()
    monkeypatch.setattr(dewebsockify.socket, "create_connection", lambda address: secure)
    assert dewebsockify._open_socket("host", 443, secure=True, insecure=False) is secure
    assert context.check_hostname is True
    dewebsockify._open_socket("host", 443, secure=True, insecure=True)
    assert context.check_hostname is False
    assert context.verify_mode == dewebsockify.ssl.CERT_NONE


def test_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    sock = FakeSocket(b"HTTP/1.1 101 Switching Protocols\r\n\r\n")
    monkeypatch.setattr(dewebsockify, "_open_socket", lambda host, port, secure, insecure: sock)
    connection = dewebsockify.connect("ws://example.com/path", "cookie", insecure=False)
    assert isinstance(connection, dewebsockify.WebSocketConnection)
    assert b"GET /path HTTP/1.1" in sock.sent

    banner = FakeSocket(b"HTTP/1.1 101 Switching Protocols\r\n\r\n" + frame(2, b"RFB 003.008\n"))
    monkeypatch.setattr(dewebsockify, "_open_socket", lambda host, port, secure, insecure: banner)
    pipelined = dewebsockify.connect("ws://example.com/path", None, insecure=False)
    assert pipelined.recv() == b"RFB 003.008\n"

    failing = FakeSocket(b"HTTP/1.1 403 Forbidden\r\n\r\n")
    monkeypatch.setattr(dewebsockify, "_open_socket", lambda host, port, secure, insecure: failing)
    with pytest.raises(ConnectionError, match="403"):
        dewebsockify.connect("wss://example.com", None)

    monkeypatch.setattr(dewebsockify, "_open_socket", lambda host, port, secure, insecure: FakeSocket(b""))
    with pytest.raises(ConnectionError):
        dewebsockify.connect("ws://example.com")


class FakeLogger:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def info(self, message: str) -> None:
        self.messages.append(("info", message))

    def err(self, message: str) -> None:
        self.messages.append(("error", message))

    def debug(self, message: str) -> None:
        self.messages.append(("debug", message))


class FakeConnection:
    def __init__(self) -> None:
        self.sent: list[bytes] = []
        self.responses: list[bytes | None] = []
        self.closed = False

    def send(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self) -> bytes | None:
        return self.responses.pop(0)

    def close(self) -> None:
        self.closed = True

    def fileno(self) -> int:
        return 4


class FakeRawStream:
    def __init__(self, reads: list[bytes | None]) -> None:
        self.reads = reads
        self.written: list[bytes] = []
        self.closed = False

    def fileno(self) -> int:
        return 5

    def read(self) -> bytes | None:
        return self.reads.pop(0)

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def close_gracefully(self) -> None:
        self.closed = True


def test_connect_with_log(monkeypatch: pytest.MonkeyPatch) -> None:
    logger = FakeLogger()
    connection = FakeConnection()
    monkeypatch.setattr(dewebsockify, "connect", lambda url, cookie, insecure: connection)
    assert dewebsockify._connect_with_log(logger, "url", None, insecure=False) is connection
    assert logger.messages[-1] == ("info", "WebSocket connection established")

    monkeypatch.setattr(dewebsockify, "connect", lambda url, cookie, insecure: (_ for _ in ()).throw(OSError("bad")))
    assert dewebsockify._connect_with_log(logger, "url", None, insecure=False) is None


def test_establish_websocket_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    logger = FakeLogger()
    connection = FakeConnection()
    monkeypatch.setattr(dewebsockify, "_connect_with_log", lambda log, url, cookie, insecure: connection)

    class StubbornList(list[bytes]):
        def clear(self) -> None:
            return None

    queued = StubbornList([b"one", b"two"])
    assert dewebsockify.establish_websocket_connection(logger, "url", None, tosend=queued) is connection
    assert connection.sent == [b"one", b"two"]

    stream = FakeRawStream([])
    monkeypatch.setattr(dewebsockify, "_connect_with_log", lambda log, url, cookie, insecure: None)
    assert dewebsockify.establish_websocket_connection(logger, "url", stream, tosend=[]) is None
    assert stream.closed
    assert dewebsockify.establish_websocket_connection(logger, "url", None, tosend=[]) is None


def test_proxy_serve_client(monkeypatch: pytest.MonkeyPatch) -> None:
    proxy = dewebsockify.Proxy("url", logger=FakeLogger())
    connection = FakeConnection()
    monkeypatch.setattr(dewebsockify, "establish_websocket_connection", lambda *args, **kwargs: connection)
    pumped: list[object] = []
    monkeypatch.setattr(proxy, "_pump", lambda stream, conn: pumped.append(conn))
    proxy._serve_client(FakeSocket())
    assert pumped == [connection]

    monkeypatch.setattr(dewebsockify, "establish_websocket_connection", lambda *args, **kwargs: None)
    proxy._serve_client(FakeSocket())


def test_proxy_pump(monkeypatch: pytest.MonkeyPatch) -> None:
    proxy = dewebsockify.Proxy("url", logger=FakeLogger())
    connection = FakeConnection()
    connection.responses = [b"from-ws"]
    stream = FakeRawStream([None])
    selections = iter([([connection], [], []), ([stream], [], [])])
    monkeypatch.setattr(dewebsockify.select, "select", lambda read, write, error: next(selections))
    proxy._pump(stream, connection)
    assert stream.written == [b"from-ws"]
    assert connection.closed

    connection = FakeConnection()
    connection.responses = [None]
    stream = FakeRawStream([])
    monkeypatch.setattr(dewebsockify.select, "select", lambda read, write, error: ([connection], [], []))
    proxy._pump(stream, connection)
    assert stream.closed

    connection = FakeConnection()
    stream = FakeRawStream([b"raw", None])
    selections = iter([([stream], [], []), ([stream], [], [])])
    monkeypatch.setattr(dewebsockify.select, "select", lambda read, write, error: next(selections))
    proxy._pump(stream, connection)
    assert connection.sent == [b"raw"]
    assert connection.closed


class FakeServer:
    def __init__(self, accepts: list[object]) -> None:
        self.accepts = accepts
        self.closed = False
        self.bound: list[object] = []

    def setsockopt(self, *args: object) -> None:
        return None

    def bind(self, address: object) -> None:
        self.bound.append(address)

    def listen(self, count: int) -> None:
        return None

    def accept(self) -> object:
        result = self.accepts.pop(0)
        if isinstance(result, BaseException):
            raise result
        return (result, None)

    def close(self) -> None:
        self.closed = True


def test_proxy_serve_forever(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer([FakeSocket(), KeyboardInterrupt()])
    monkeypatch.setattr(dewebsockify.socket, "socket", lambda *args: server)
    proxy = dewebsockify.Proxy("url", logger=FakeLogger())
    served: list[object] = []
    monkeypatch.setattr(proxy, "_serve_client", served.append)
    with pytest.raises(KeyboardInterrupt):
        proxy.serve_forever()
    assert len(served) == 1 and server.closed

    server = FakeServer([FakeSocket(), KeyboardInterrupt()])
    monkeypatch.setattr(dewebsockify.socket, "socket", lambda *args: server)
    proxy = dewebsockify.Proxy("url", logger=FakeLogger())
    proxy.client_active = True
    with pytest.raises(KeyboardInterrupt):
        proxy.serve_forever()


class FakeProxy:
    configured: list[tuple[object, ...]] = []

    def __init__(self, ws_url: str, **kwargs: object) -> None:
        FakeProxy.configured.append((ws_url, kwargs))

    def serve_forever(self) -> None:
        return None


def test_main(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeProxy.configured.clear()
    monkeypatch.setattr(dewebsockify, "Proxy", FakeProxy)
    with pytest.raises(RuntimeError, match="hash reference"):
        dewebsockify.main(None)
    with pytest.raises(RuntimeError, match="websocket URL missing"):
        dewebsockify.main({})
    assert dewebsockify.main({"websocketurl": "ws://x"}) == 0
    assert FakeProxy.configured[-1] == ("ws://x", {"port": 5900, "cookie": None, "loglevel": "info", "insecure": False})
    dewebsockify.main({
        "websocketurl": "ws://x",
        "listenport": "5901",
        "cookie": "c",
        "loglevel": "debug",
        "insecure": 1,
    })
    assert FakeProxy.configured[-1] == (
        "ws://x",
        {"port": 5901, "cookie": "c", "loglevel": "debug", "insecure": True},
    )
