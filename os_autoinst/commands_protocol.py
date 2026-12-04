# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wire formats, CPIO, multipart and WebSocket framing for the command server."""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import struct
import threading
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from typing import IO, TYPE_CHECKING, Any

from os_autoinst import log

if TYPE_CHECKING:
    import os
    from pathlib import Path

INTERFACE_VERSION = 60
DEVELOPER_MODE_MAJOR_VERSION = 1
DEVELOPER_MODE_MINOR_VERSION = 1
STOP_PROCESSING = "stop_processing_isotovideo_commands"
WEBSOCKET_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
ERR_STARTUP = "cmdsrv: failed to start command server on port {port}: {reason}\n"
ERR_TIMEOUT = "timed out waiting for the command server to start"
ERR_EXITED = "command server process exited before reporting startup status"
ERR_CLOSED = "isotovideo connection closed"
MSG_MISSING_UPLOAD = "Upload file content missing"
MSG_TOO_LARGE = "Maximum message size exceeded"
MSG_BROADCAST_INVALID = "JSON message to be boradcasted missing or invalid"
STATUS_BROADCAST_FAILED = "boradcast failed"
STATUS_BROADCAST_DONE = "boradcast done"
HTML_CONTENT_TYPE = "text/html;charset=UTF-8"
JSON_CONTENT_TYPE = "application/json;charset=UTF-8"
OCTET_STREAM = "application/octet-stream"
WS_TEXT = 0x1
WS_BINARY = 0x2
WS_CLOSE = 0x8
WS_PING = 0x9
WS_PONG = 0xA
FRAME_HEADER_LENGTH = 2
WS_SMALL_FRAME_MAX = 125
WS_LENGTH_16BIT = 126
WS_LENGTH_64BIT = 127
WS_MEDIUM_FRAME_MAX = 65535
WATCH_INTERVAL = 0.1
DEFAULT_RESPONSE_TIMEOUT = 30.0
DEFAULT_STARTUP_TIMEOUT = 30.0

COMMAND_ID_FIELD = "json_cmd_token"


@dataclass
class Response:
    """One HTTP response produced by a route."""

    status: int = 200
    body: bytes = b""
    content_type: str = HTML_CONTENT_TYPE


@dataclass
class Request:
    """One HTTP request as seen by the router."""

    method: str
    path: str
    query: dict[str, str]
    content_type: str
    body: bytes


NOT_FOUND = Response(404, b"<!DOCTYPE html><html><body>Page Not Found</body></html>")
UNAVAILABLE = Response(502, b"isotovideo connection closed")


def text_response(text: str, status: int = 200) -> Response:
    """Return a plain text response rendered the way Mojolicious renders text."""
    return Response(status, text.encode(), HTML_CONTENT_TYPE)


def json_response(payload: object, status: int = 200) -> Response:
    """Return a JSON response with the same content type as Mojolicious."""
    return Response(status, json.dumps(payload, ensure_ascii=False).encode(), JSON_CONTENT_TYPE)


def emit(level: str, message: str) -> None:
    """Write one log record at the given level through the ported logger."""
    log.logger.emit(level, [message])


def developer_mode_versions() -> dict[str, int]:
    """Return the developer mode version fields reported by the command handler."""
    return {
        "devel_mode_major_version": DEVELOPER_MODE_MAJOR_VERSION,
        "devel_mode_minor_version": DEVELOPER_MODE_MINOR_VERSION,
    }


def hashed_string(string: str, count: int = 5) -> str:
    """Return the first characters of the base64 MD5 hash like testapi::hashed_string."""
    digest = base64.b64encode(hashlib.md5(string.encode(), usedforsecurity=False).digest()).decode()
    return digest.replace("+", "_").replace("/", "~")[:count]


def is_allowed_path(path: str | None) -> bool:
    """Return whether a relative path has no parent directory component."""
    return path is not None and ".." not in path.split("/")


def content_type_for(path: Path) -> str:
    """Return the content type Mojo would use for a file path."""
    extension = path.suffix.removeprefix(".").lower()
    if extension == "xml":
        return "application/xml"
    if extension == "oga":
        return "audio/ogg"
    guessed, _ = mimetypes.guess_type(path.name)
    if guessed and guessed.startswith("text/"):
        return f"{guessed};charset=UTF-8"
    return guessed or OCTET_STREAM


def make_cpio_entry(name: str, file_stat: os.stat_result) -> bytes:
    """Return one newc CPIO header plus name, without file data or padding."""
    mode = 0o100000 | (file_stat.st_mode & 0o777)
    header = "07070100000000"
    header += f"{mode:08x}"
    header += "000000000000000000000001"
    header += f"{int(file_stat.st_mtime):08x}{file_stat.st_size:08x}"
    header += "0" * 32
    header += f"{len(name) + 1:08x}"
    header += f"00000000{name}\0"
    if len(header) & 3:
        header += "\0" * (4 - len(header) & 3)
    return header.encode()


def make_cpio_trailer() -> bytes:
    """Return the CPIO trailer entry."""
    header = "070701" + "0" * 8
    header += "00000000" * 3 + "00000001"
    header += "00000000" * 6
    header += "0000000b00000000TRAILER!!!\0"
    header += "\0" * 3
    return header.encode()


def build_cpio(base: Path) -> bytes:
    """Return a newc CPIO archive of every file below base under a data/ prefix."""
    payload = bytearray()
    for file_path in sorted(entry for entry in base.rglob("*") if entry.is_file()):
        name = f"data/{file_path.relative_to(base)}"
        file_stat = file_path.stat()
        payload += make_cpio_entry(name, file_stat)
        payload += file_path.read_bytes()
        if file_stat.st_size & 3:
            payload += b"\0" * (4 - file_stat.st_size & 3)
    payload += make_cpio_trailer()
    return bytes(payload)


def serve_file(path: Path) -> Response:
    """Serve one file with its content type, or return 404."""
    if not path.is_file():
        return NOT_FOUND
    return Response(200, path.read_bytes(), content_type_for(path))


def serve_path(path: Path) -> Response:
    """Serve a directory as CPIO, a file with its content type, or return 404."""
    if path.is_dir():
        return Response(200, build_cpio(path), "application/x-cpio")
    return serve_file(path)


def parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, str], dict[str, bytes]]:
    """Split a multipart/form-data body into text fields and uploaded files."""
    if "boundary=" not in content_type:
        return {}, {}
    raw = b"Content-Type: " + content_type.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    message = BytesParser(policy=policy.default).parsebytes(raw)
    fields: dict[str, str] = {}
    files: dict[str, bytes] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        data = part.get_payload(decode=True) or b""
        if part.get_filename() is not None:
            files[name] = data
        else:
            fields[name] = data.decode(errors="replace")
    return fields, files


def exceeds_limit(length: int, limit: int | None) -> bool:
    """Return whether a request body length exceeds the configured limit."""
    return limit is not None and length > limit


def max_message_size(vars_dict: dict[str, object]) -> int | None:
    """Return the upload limit in bytes from the runtime variables."""
    gigabytes = vars_dict.get("UPLOAD_MAX_MESSAGE_SIZE_GB")
    if gigabytes is None:
        return None
    return int(float(str(gigabytes)) * 1024**3) or None


def websocket_accept(key: str) -> str:
    """Return the Sec-WebSocket-Accept value for a client key."""
    digest = hashlib.sha1((key + WEBSOCKET_GUID).encode(), usedforsecurity=False).digest()
    return base64.b64encode(digest).decode()


def websocket_accept_for(headers: Any) -> str:  # ruff: ignore[any-type]
    """Return the handshake accept value, treating a missing client key as empty."""
    return websocket_accept(headers.get("Sec-WebSocket-Key") or "")


def encode_ws_frame(opcode: int, payload: bytes) -> bytes:
    """Encode one unmasked server-to-client WebSocket frame."""
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length <= WS_SMALL_FRAME_MAX:
        header.append(length)
    elif length <= WS_MEDIUM_FRAME_MAX:
        header.append(126)
        header += struct.pack(">H", length)
    else:
        header.append(127)
        header += struct.pack(">Q", length)
    return bytes(header) + payload


def read_ws_frame(stream: IO[bytes]) -> tuple[int, bytes] | None:
    """Read one WebSocket frame, returning None when the connection ended."""
    head = stream.read(2)
    if len(head) < FRAME_HEADER_LENGTH:
        return None
    first, second = head
    opcode = first & 0x0F
    length = second & 0x7F
    if length == WS_LENGTH_16BIT:
        length = struct.unpack(">H", stream.read(2))[0]
    elif length == WS_LENGTH_64BIT:
        length = struct.unpack(">Q", stream.read(8))[0]
    mask = stream.read(4) if second & 0x80 else None
    payload = stream.read(length)
    if len(payload) < length:
        return None
    if mask:
        payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return opcode, payload


class WebSocketClient:
    """One connected WebSocket client with a serialised write path."""

    def __init__(self, stream: IO[bytes]) -> None:
        """Store the writable stream of the client connection."""
        self.stream = stream
        self.lock = threading.Lock()

    def send_frame(self, opcode: int, payload: bytes) -> None:
        """Send one frame under the client write lock."""
        with self.lock:
            self.stream.write(encode_ws_frame(opcode, payload))
            self.stream.flush()

    def send_json(self, message: dict[str, object]) -> None:
        """Send one JSON text frame."""
        self.send_frame(WS_TEXT, json.dumps(message, ensure_ascii=False).encode())
