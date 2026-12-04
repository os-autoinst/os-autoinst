# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access]

import contextlib
import errno
import os
import signal
import socket
import time
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from os_autoinst import ipc as ipc_module
from os_autoinst.ipc import (
    FilenoCapable,
    decode_message,
    encode_message,
    random_token,
    read_json,
    recv_fds,
    send_fds,
    send_json,
    set_interleaved_command_handler,
)

PERL = "/usr/bin/perl"
PERL_PRELUDE = """
  use strict;
  use warnings;
use lib qw(. ppmclibs);
use myjsonrpc;
use cv;
cv::init();
require tinycv;
use POSIX ();
use Socket;
use Socket::MsgHdr;
open(my $sk, "+<&", $ARGV[0]) or die "cannot open fd: $!";
$sk->autoflush(1);
"""

PERL_SCRIPTS = {
    "token": """
my $req = myjsonrpc::read_json($sk) or die "no request";
myjsonrpc::send_json($sk, {reply => "ack", json_cmd_token => $req->{json_cmd_token}});
""",
    "unsolicited": """
myjsonrpc::read_json($sk);
myjsonrpc::send_json($sk, {unsolicited => "event_42"});
""",
    "multi": """
myjsonrpc::read_json($sk);
myjsonrpc::send_json($sk, {batch => 1, json_cmd_token => "b1"});
myjsonrpc::send_json($sk, {batch => 2, json_cmd_token => "b2"});
""",
    "interleaved": """
myjsonrpc::read_json($sk);
myjsonrpc::send_json($sk, {interleaved => "first", json_cmd_token => "tok_b"});
myjsonrpc::send_json($sk, {interleaved => "second", json_cmd_token => "tok_a"});
""",
    "fd_receive": """
my $msghdr = Socket::MsgHdr->new(buflen => 1024, controllen => 64);
recvmsg($sk, $msghdr);
my @cmsg = $msghdr->cmsghdr();
my $recv_fd = unpack("i", $cmsg[2]);
POSIX::write($recv_fd, "py2perl_ok", 10);
POSIX::close($recv_fd);
""",
    "fd_send": """
myjsonrpc::read_json($sk);
my ($pipe_r, $pipe_w) = POSIX::pipe();
tinycv::send_with_fd($sk, "perl2py_fd", $pipe_w);
POSIX::close($pipe_w);
my $read_back = "";
POSIX::read($pipe_r, $read_back, 10);
POSIX::close($pipe_r);
die "pipe readback failed: $read_back" unless $read_back eq "perl2py_ok";
""",
    "quit": """
my $quit = myjsonrpc::read_json($sk);
die "quit not undef" if defined $quit;
myjsonrpc::send_json($sk, {QUIT => 1});
""",
}


WAIT_TIMEOUT_S = 10


@contextlib.contextmanager
def _deadline(seconds: float = WAIT_TIMEOUT_S):
    def _expire(_signum: int, _frame: object) -> None:
        msg = f"timed out after {seconds}s"
        raise TimeoutError(msg)

    previous = signal.signal(signal.SIGALRM, _expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _read_json(*args: object, **kwargs: object) -> object:
    with _deadline():
        return read_json(*args, **kwargs)  # type: ignore[arg-type]


def _recv_fds(*args: object, **kwargs: object) -> object:
    with _deadline():
        return recv_fds(*args, **kwargs)  # type: ignore[arg-type]


def _read_fd(fd: int, size: int) -> bytes:
    with _deadline():
        return os.read(fd, size)


def _wait_child(pid: int) -> int:
    deadline = time.monotonic() + WAIT_TIMEOUT_S
    while True:
        waited, status = os.waitpid(pid, os.WNOHANG)
        if waited:
            return status
        if time.monotonic() >= deadline:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
            msg = f"oracle process {pid} did not exit after {WAIT_TIMEOUT_S}s"
            raise TimeoutError(msg)
        time.sleep(0.05)


@pytest.fixture(autouse=True)
def _reset_ipc_state():
    def reset() -> None:
        ipc_module._IpcState.buffers.clear()
        ipc_module._IpcState.results.clear()
        set_interleaved_command_handler(None)

    reset()
    yield
    reset()


def _spawn_perl_oracle(mode: str) -> tuple[socket.socket, int]:
    py_sock, pl_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    script = PERL_PRELUDE + PERL_SCRIPTS[mode]
    pid = os.fork()
    if pid == 0:
        try:
            py_sock.close()
            os.dup2(pl_sock.fileno(), 0)
        finally:
            os.execvp(PERL, [PERL, "-e", script, "0"])  # ruff: ignore[start-process-with-no-shell]
        os._exit(127)
    pl_sock.close()
    return py_sock, pid


def _finish(py_sock: socket.socket, pid: int) -> None:
    py_sock.close()
    status = _wait_child(pid)
    assert os.waitstatus_to_exitcode(status) == 0


def test_encode_decode_helpers() -> None:
    msg = {"alpha": 1, "beta": "two"}
    assert decode_message(encode_message(msg)) == msg


def test_random_token_alphabet_and_length() -> None:
    tok = random_token(8)
    assert len(tok) == 8
    assert tok.isalpha()


def test_perl_oracle_token_reply() -> None:
    py_sock, proc = _spawn_perl_oracle("token")
    try:
        token = send_json(py_sock, {"cmd": "hello"})
        reply = _read_json(py_sock, token=token)
        assert isinstance(reply, dict)
        assert reply.get("reply") == "ack"
        assert reply.get("json_cmd_token") == token
    finally:
        _finish(py_sock, proc)


def test_perl_oracle_unsolicited_message() -> None:
    py_sock, proc = _spawn_perl_oracle("unsolicited")
    try:
        send_json(py_sock, {"req": "send_unsolicited"})
        unsolicited = _read_json(py_sock)
        assert isinstance(unsolicited, dict)
        assert unsolicited.get("unsolicited") == "event_42"
    finally:
        _finish(py_sock, proc)


def test_perl_oracle_multi_read() -> None:
    py_sock, proc = _spawn_perl_oracle("multi")
    try:
        send_json(py_sock, {"req": "send_batch"})
        batch = _read_json(py_sock, multi=True)
        if len(batch) < 2:
            batch.extend(_read_json(py_sock, multi=True))
        assert [item.get("batch") for item in batch if isinstance(item, dict)] == [1, 2]
    finally:
        _finish(py_sock, proc)


def test_perl_oracle_interleaved_handler() -> None:
    py_sock, proc = _spawn_perl_oracle("interleaved")
    try:
        captured: list[list[Any]] = []
        set_interleaved_command_handler(captured)
        send_json(py_sock, {"req": "send_interleaved"})
        item_a = _read_json(py_sock, token="tok_a")
        assert isinstance(item_a, dict)
        assert item_a.get("interleaved") == "second"
        expected = [[{"interleaved": "first", "json_cmd_token": "tok_b"}, py_sock.fileno()]]
        assert captured == expected
        set_interleaved_command_handler(None)
    finally:
        _finish(py_sock, proc)


def test_perl_oracle_fd_each_direction() -> None:
    py_sock, proc = _spawn_perl_oracle("fd_receive")
    try:
        pipe_r, pipe_w = os.pipe()
        send_fds(py_sock, b"py_fd_msg", [pipe_w])
        os.close(pipe_w)
        assert _read_fd(pipe_r, 10) == b"py2perl_ok"
        os.close(pipe_r)
    finally:
        _finish(py_sock, proc)

    py_sock, proc = _spawn_perl_oracle("fd_send")
    try:
        send_json(py_sock, {"req": "send_fd"})
        msg, received_fds = _recv_fds(py_sock, bufsize=64, max_fds=2)
        assert msg == b"perl2py_fd"
        assert len(received_fds) == 1
        os.write(received_fds[0], b"perl2py_ok")
        os.close(received_fds[0])
    finally:
        _finish(py_sock, proc)


def test_perl_oracle_magic_close() -> None:
    py_sock, proc = _spawn_perl_oracle("quit")
    try:
        send_json(py_sock, {"QUIT": 1})
        assert _read_json(py_sock) is None
    finally:
        _finish(py_sock, proc)


class _FilenoWrapper:
    def __init__(self, fd: int) -> None:
        self._fd = fd

    def fileno(self) -> int:
        return self._fd


def test_token_preserved_and_fileno_wrapper() -> None:
    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        dummy = _FilenoWrapper(s1.fileno())
        assert isinstance(dummy, FilenoCapable)
        assert send_json(dummy, {"json_cmd_token": "custom123", "value": 99}) == "custom123"
        res = _read_json(s2.fileno(), token="custom123")
        assert isinstance(res, dict)
        assert res.get("value") == 99
    finally:
        s1.close()
        s2.close()


def test_buffered_results_and_none_entries() -> None:
    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        send_json(s1, {"json_cmd_token": "first_msg"})
        send_json(s1, {"json_cmd_token": "second_msg"})
        second = _read_json(s2, token="second_msg")
        assert isinstance(second, dict)
        assert second.get("json_cmd_token") == "second_msg"
        first = _read_json(s2)
        assert isinstance(first, dict)
        assert first.get("json_cmd_token") == "first_msg"

        send_json(s1, {"QUIT": 1})
        assert _read_json(s2, token="never_matches") is None
        assert _read_json(s2) is None

        send_json(s1, {"json_cmd_token": "cached"})
        send_json(s1, {"json_cmd_token": "other"})
        other = _read_json(s2, token="other")
        assert isinstance(other, dict)
        cached = _read_json(s2, multi=True)
        assert len(cached) == 1
        cached_item = cached[0]
        assert isinstance(cached_item, dict)
        assert cached_item.get("json_cmd_token") == "cached"
    finally:
        s1.close()
        s2.close()


def test_callable_interleaved_handler() -> None:
    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        handler_calls: list[dict[str, Any]] = []

        def handler(msg: dict[str, object], fd: int) -> None:
            handler_calls.append(msg)

        set_interleaved_command_handler(handler)
        send_json(s1, {"json_cmd_token": "skip_me"})
        send_json(s1, {"json_cmd_token": "target_me"})
        target = _read_json(s2, token="target_me")
        assert isinstance(target, dict)
        assert target.get("json_cmd_token") == "target_me"
        assert handler_calls == [{"json_cmd_token": "skip_me"}]
        set_interleaved_command_handler(None)
    finally:
        s1.close()
        s2.close()


def test_partial_buffer_and_eof() -> None:
    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s1.sendall(b'{"split":')
        tail_script = 'select undef, undef, undef, 0.3; print qq|"chunk"}|;'
        pid = os.fork()
        if pid == 0:
            try:
                s2.close()
                os.dup2(s1.fileno(), 1)
            finally:
                os.execvp(PERL, [PERL, "-e", tail_script])  # ruff: ignore[start-process-with-no-shell]
            os._exit(127)
        split = _read_json(s2)
        status = _wait_child(pid)
        assert os.waitstatus_to_exitcode(status) == 0
        assert isinstance(split, dict)
        assert split.get("split") == "chunk"
    finally:
        s1.close()
        s2.close()

    s3, s4 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    s3.close()
    try:
        assert _read_json(s4) is None
        assert _read_json(s4, multi=True) == []
    finally:
        s4.close()


def test_send_json_broken_pipe() -> None:
    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    s2.close()
    try:
        with pytest.raises(ConnectionResetError, match="remote end terminated connection"):
            send_json(s1, {"msg": "fail"})
    finally:
        s1.close()


def test_fd_passing_with_integer_descriptors() -> None:
    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        pipe_r, pipe_w = os.pipe()
        send_fds(s1.fileno(), b"data", [pipe_r])
        os.close(pipe_r)
        msg, fds = _recv_fds(s2.fileno(), max_fds=4)
        assert msg == b"data"
        assert len(fds) == 1
        os.write(pipe_w, b"ok")
        os.close(pipe_w)
        assert _read_fd(fds[0], 2) == b"ok"
        os.close(fds[0])
    finally:
        s1.close()
        s2.close()


def test_recv_fds_ignores_other_ancillary_data() -> None:
    fake_sock = MagicMock()
    fake_sock.recvmsg.return_value = (b"non_fd", [(socket.SOL_SOCKET, 9999, b"\x00" * 4)], 0, None)
    msg, fds = _recv_fds(cast("socket.socket", fake_sock), max_fds=2)
    assert msg == b"non_fd"
    assert fds == []


def test_write_error_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        monkeypatch.setattr(os, "write", lambda _fd, _data: 0)
        with pytest.raises(BrokenPipeError, match="Zero bytes written"):
            send_json(s1, {"x": 1})

        def mock_epipe(fd: int, data: bytes) -> int:
            err = OSError(errno.EPIPE, "Broken pipe")
            err.errno = errno.EPIPE
            raise err

        monkeypatch.setattr(os, "write", mock_epipe)
        with pytest.raises(ConnectionResetError, match="remote end terminated connection"):
            send_json(s1, {"x": 1})

        def mock_other_err(fd: int, data: bytes) -> int:
            raise OSError(errno.EIO, "I/O error")

        monkeypatch.setattr(os, "write", mock_other_err)
        with pytest.raises(OSError, match="I/O error"):
            send_json(s1, {"x": 1})
    finally:
        s1.close()
        s2.close()


def test_read_oserror_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    s1.sendall(b"trigger_read")
    try:

        def mock_read_err(_fd: int, _size: int) -> bytes:
            raise OSError("simulated read error")

        monkeypatch.setattr(os, "read", mock_read_err)
        assert _read_json(s2) is None
    finally:
        s1.close()
        s2.close()
