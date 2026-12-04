# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""IPC helpers for NDJSON messages and SCM_RIGHTS file descriptor passing."""

import array
import json
import os
import secrets
import select
import socket
import string
import struct
from collections.abc import Callable, Mapping
from typing import ClassVar, Literal, Protocol, TypeAlias, cast, overload, runtime_checkable

ERR_REMOTE_TERMINATED = "myjsonrpc: remote end terminated connection, stopping"
ERR_ZERO_BYTES = "Zero bytes written"


@runtime_checkable
class FilenoCapable(Protocol):
    """Protocol for objects providing a fileno method."""

    def fileno(self) -> int:
        """Return integer file descriptor."""
        ...


FdType: TypeAlias = int | socket.socket | FilenoCapable
MessageDict: TypeAlias = dict[str, object]
InterleavedHandler: TypeAlias = Callable[[MessageDict, int], None]


class _IpcState:
    results: ClassVar[dict[int, list[MessageDict | None]]] = {}
    buffers: ClassVar[dict[int, str]] = {}
    interleaved_handler: ClassVar[InterleavedHandler | None] = None


_NOT_FOUND = object()


def encode_message(msg: Mapping[str, object]) -> str:
    """Encode a message dict to single-line JSON string."""
    return json.dumps(msg, sort_keys=True)


def decode_message(line: str) -> MessageDict:
    """Decode a single-line JSON string into a dict."""
    res: MessageDict = json.loads(line)
    return res


def random_token(length: int = 8) -> str:
    """Generate a random alphanumeric token matching bmwqemu::random_string."""
    return "".join(secrets.choice(string.ascii_letters) for _ in range(length))


def _get_fileno(fd: FdType) -> int:
    """Extract integer file descriptor from socket or file object."""
    return fd.fileno() if isinstance(fd, (socket.socket, FilenoCapable)) else int(fd)


def _raise_conn_error(err: Exception) -> None:
    msg = ERR_REMOTE_TERMINATED
    raise ConnectionResetError(msg) from err


def _raise_pipe_error() -> None:
    msg = ERR_ZERO_BYTES
    raise BrokenPipeError(msg)


def send_json(fd: FdType, msg: Mapping[str, object]) -> str:
    """Send canonical JSON message over fd/socket, returning the command token."""
    raw_fd = _get_fileno(fd)
    cmdcopy = dict(msg)
    token = cmdcopy.get("json_cmd_token")
    if not token or not isinstance(token, str):
        token = random_token(8)
        cmdcopy["json_cmd_token"] = token

    payload = json.dumps(cmdcopy, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    written = 0
    while written < len(payload):
        try:
            n = os.write(raw_fd, payload[written:])
        except (BrokenPipeError, ConnectionResetError) as err:
            _raise_conn_error(err)
        except OSError:
            raise
        if n == 0:
            _raise_pipe_error()
        written += n
    return token


def set_interleaved_command_handler(
    handler_or_list: InterleavedHandler | list[list[object]] | None,
) -> None:
    """Set handler or target list for out-of-order interleaved commands."""
    if isinstance(handler_or_list, list):

        def _list_handler(msg: MessageDict, sock: int) -> None:
            handler_or_list.append([msg, sock])

        _IpcState.interleaved_handler = _list_handler
    else:
        _IpcState.interleaved_handler = handler_or_list


def _extract_result_for_cmd_token(
    results: list[MessageDict | None], cmd_token: str | None
) -> MessageDict | object | None:
    """Extract and remove the first matching result from buffered results."""
    for i, item in enumerate(results):
        if item is None:
            if cmd_token is None:
                return results.pop(i)
            continue
        if cmd_token is None or item.get("json_cmd_token") == cmd_token:
            return results.pop(i)
    return _NOT_FOUND


def _handle_single_parsed_msg(
    raw_fd: int,
    msg: MessageDict,
    token: str | None,
    *,
    multi: bool,
) -> str:
    """Route parsed JSON message to results, interleaved handler, or QUIT sentinel."""
    results = _IpcState.results.setdefault(raw_fd, [])
    if msg.get("QUIT"):
        results.append(None)
        return "last"

    if token and msg.get("json_cmd_token") != token:
        if _IpcState.interleaved_handler:
            _IpcState.interleaved_handler(msg, raw_fd)
        else:
            results.append(msg)
        return "next"

    results.append(msg)
    return "next" if multi else "last"


def _drain_buffer(
    raw_fd: int,
    decoder: json.JSONDecoder,
    token: str | None,
    *,
    multi: bool,
) -> str | None:
    """Parse all complete JSON objects from the current buffer."""
    status: str | None = None
    while True:
        buf = _IpcState.buffers.setdefault(raw_fd, "").lstrip(" \t\r\n")
        _IpcState.buffers[raw_fd] = buf
        if not buf:
            break
        try:
            raw_msg, end_idx = decoder.raw_decode(buf)
        except json.JSONDecodeError:
            break

        _IpcState.buffers[raw_fd] = buf[end_idx:]
        status = _handle_single_parsed_msg(raw_fd, cast("MessageDict", raw_msg), token, multi=multi)
        if status == "last":
            break
    return status


def _read_more_data(raw_fd: int) -> bool:
    """Wait for data and read into buffer. Return False on EOF."""
    select.select([raw_fd], [], [])
    try:
        chunk = os.read(raw_fd, 8_000_000)
    except OSError:
        chunk = b""
    if not chunk:
        return False
    _IpcState.buffers[raw_fd] += chunk.decode("utf-8", errors="replace")
    return True


@overload
def read_json(
    fd: FdType,
    token: str | None = None,
    *,
    multi: Literal[True],
) -> list[MessageDict | None]: ...


@overload
def read_json(
    fd: FdType,
    token: str | None = None,
    *,
    multi: Literal[False] = False,
) -> MessageDict | None: ...


@overload
def read_json(
    fd: FdType,
    token: str | None = None,
    *,
    multi: bool = False,
) -> MessageDict | list[MessageDict | None] | None: ...


def read_json(
    fd: FdType,
    token: str | None = None,
    *,
    multi: bool = False,
) -> MessageDict | list[MessageDict | None] | None:
    """Read one or multiple JSON messages from fd/socket, matching token if specified."""
    raw_fd = _get_fileno(fd)
    results = _IpcState.results.setdefault(raw_fd, [])

    if not multi:
        existing = _extract_result_for_cmd_token(results, token)
        if existing is not _NOT_FOUND:
            return existing if isinstance(existing, dict) or existing is None else None
    elif results:
        res = list(results)
        results.clear()
        return res

    decoder = json.JSONDecoder()
    while True:
        status = _drain_buffer(raw_fd, decoder, token, multi=multi)
        if status == "last" or (multi and results):
            break
        if not _read_more_data(raw_fd):
            if multi:
                res_eof = list(results)
                results.clear()
                return res_eof
            return None

    if multi:
        res_multi = list(results)
        results.clear()
        return res_multi

    single = _extract_result_for_cmd_token(results, token)
    return single if isinstance(single, dict) or single is None else None


def send_fds(sock: socket.socket | int, msg: bytes, fds: list[int] | tuple[int, ...]) -> int:
    """Send bytes message and file descriptors via SCM_RIGHTS."""
    s = socket.fromfd(sock, socket.AF_UNIX, socket.SOCK_STREAM) if isinstance(sock, int) else sock
    ancdata = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", fds).tobytes())]
    try:
        return s.sendmsg([msg], ancdata)
    finally:
        if isinstance(sock, int):
            s.close()


def recv_fds(
    sock: socket.socket | int,
    bufsize: int = 1024,
    max_fds: int = 8,
) -> tuple[bytes, list[int]]:
    """Receive message bytes and passed file descriptors via SCM_RIGHTS."""
    s = socket.fromfd(sock, socket.AF_UNIX, socket.SOCK_STREAM) if isinstance(sock, int) else sock
    cmsg_space = socket.CMSG_SPACE(max_fds * struct.calcsize("i"))
    try:
        msg, ancdata, _, _ = s.recvmsg(bufsize, cmsg_space)
        received_fds: list[int] = []
        for cmsg_level, cmsg_type, cmsg_data in ancdata:
            if cmsg_level == socket.SOL_SOCKET and cmsg_type == socket.SCM_RIGHTS:
                count = len(cmsg_data) // struct.calcsize("i")
                received_fds.extend(struct.unpack(f"{count}i", cmsg_data[: count * struct.calcsize("i")]))
        return msg, received_fds
    finally:
        if isinstance(sock, int):
            s.close()
