# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest

from os_autoinst.backend.errors import BackendError
from os_autoinst.console.ssh_screen import (
    LIBSSH2_ERROR_EAGAIN,
    TYPE_STRING_TIMEOUT,
    SerialScreen,
    SshScreen,
    SshScreenError,
    SshTimeoutError,
    parse_ssh_error,
)


class MockChannel:
    def __init__(self):
        self.written = []
        self.blocking_mode = False
        self.read_queue = []
        self.eof_sent = False

    def blocking(self):
        return self.blocking_mode

    def write(self, data):
        self.written.append(data)
        return len(data)

    def read(self, size):
        if self.read_queue:
            return self.read_queue.pop(0)
        return None

    def send_eof(self):
        self.eof_sent = True


class MockConnection:
    def __init__(self, error_val=(0, "SUCCESS", "ok")):
        self.error_val = error_val

    def error(self):
        return self.error_val


def test_parse_ssh_error():
    assert parse_ssh_error((1, "NAME", "desc")) == (1, "desc")
    assert parse_ssh_error((2,)) == (2, "")
    assert parse_ssh_error(()) == (0, "")
    assert parse_ssh_error(-37) == (-37, "")
    assert parse_ssh_error("unknown") == (0, "unknown")


def test_serial_screen_basic():
    channel = MockChannel()
    screen = SerialScreen(channel)
    assert screen.fd_read is channel
    assert screen.fd_write is channel
    assert screen["fd_read"] is channel

    screen["extra"] = 123
    assert screen["extra"] == 123

    assert screen.thetime() > 0
    assert screen.elapsed(0) > 0
    assert screen.remaining(screen.thetime(), 10) <= 10

    screen.send_key({"key": "ret"})
    assert channel.written == ["\n"]

    with pytest.raises(SshScreenError, match="Virtio terminal and svirt"):
        screen.send_key({"key": "ctrl-c"})

    with pytest.raises(SshScreenError, match="Virtio terminal and svirt"):
        screen.hold_key({})

    with pytest.raises(SshScreenError, match="Virtio terminal and svirt"):
        screen.release_key({})

    screen.type_string({"text": "hi", "terminate_with": "ETX"})
    assert channel.written[-1] == "hi\x03"

    screen.type_string({"text": "done", "terminate_with": "EOT"})
    assert channel.written[-1] == "done\x04"

    screen_no_write = SerialScreen(None, None)
    screen_no_write.type_string({"text": "test"})
    assert screen_no_write.do_read() is None

    assert screen.current_screen() == 0
    screen.request_screen_update()


def test_serial_screen_read_and_match():
    channel = MockChannel()
    screen = SerialScreen(channel)

    channel.read_queue.append(b"hello world")
    buf_ref = [""]
    res = screen.do_read(buf_ref, max_size=100)
    assert res == (11, "hello world")
    assert buf_ref[0] == "hello world"

    # do_read without buffer_ref and with string read
    channel.read_queue.append("pure string")
    res_str = screen.do_read(max_size=50)
    assert res_str == (11, "pure string")

    # do_read returning None
    assert screen.do_read() is None

    # match_pattern no_regex
    hit = screen._match_pattern("foo bar baz", ["bar"], no_regex=True)
    assert hit == ("bar", "foo ", " baz")
    hit_str = screen._match_pattern("foo bar baz", "bar", no_regex=True)
    assert hit_str == ("bar", "foo ", " baz")
    assert screen._match_pattern("foo bar baz", "none", no_regex=True) is None

    # match_pattern regex
    hit_re = screen._match_pattern("abc 123 def", r"\d+", no_regex=False)
    assert hit_re == ("123", "abc ", " def")
    hit_re_list = screen._match_pattern("abc 123 def", [r"\d+"], no_regex=False)
    assert hit_re_list == ("123", "abc ", " def")
    assert screen._match_pattern("abc def", r"\d+", no_regex=False) is None


def test_serial_screen_read_until_and_peak():
    channel = MockChannel()
    screen = SerialScreen(channel)

    screen.carry_buffer = "prefix-target-suffix"
    res = screen.read_until("target", 1, no_regex=True)
    assert res == {"matched": 1, "string": "prefix-target"}
    assert screen.carry_buffer == "-suffix"

    res_ex = screen.read_until("suffix", 1, exclude_match=True, no_regex=True)
    assert res_ex == "-"
    assert not screen.carry_buffer

    # Timeout case
    res_timeout = screen.read_until("missing", 0.01, record_output=True, no_regex=True)
    assert res_timeout == {"matched": 0, "string": ""}

    # Read chunks during loop and overflow with record_output=True
    channel.read_queue.extend(["a" * 3000, "b" * 2000, "match_me"])
    res_loop = screen.read_until("match_me", 2, record_output=True, no_regex=True)
    assert res_loop["matched"] == 1
    assert "match_me" in res_loop["string"]

    # Read chunks during loop and overflow with record_output=False
    channel.read_queue.extend(["c" * 3000, "d" * 2000, "match_again"])
    res_loop_no_rec = screen.read_until("match_again", 2, record_output=False, no_regex=True)
    assert res_loop_no_rec["matched"] == 1

    # Peak with multiple small reads (continuing loop) then None
    channel.read_queue.extend(["chunkA", "chunkB"])
    peaked_small = screen.peak(buffer_size=100)
    assert "chunkA" in peaked_small
    assert "chunkB" in peaked_small

    # Peak with enough data to exceed buffer_size
    channel.read_queue.extend(["x" * 20])
    peaked = screen.peak(buffer_size=10)
    assert "x" * 20 in peaked

    # Peak when do_read returns count 0
    dummy = SerialScreen(MockChannel())
    dummy.do_read = lambda **_kwargs: (0, "")
    assert not dummy.peak(buffer_size=10)


def test_read_until_honours_buffer_size():
    channel = MockChannel()
    screen = SerialScreen(channel)
    channel.read_queue.extend(["x" * 4] * 5)
    result = screen.read_until("never", 0.05, buffer_size=8, no_regex=True)
    assert result == {"matched": 0, "string": "x" * 8}

    channel.read_queue.append("tail")
    screen.carry_buffer = ""
    result = screen.read_until("tail", 0.5, buffer_size=0, no_regex=True)
    assert result["matched"] == 1
    assert result["string"] == "tail"


def test_ssh_screen_init(tmp_path):
    assert issubclass(SshScreenError, BackendError)
    conn = MockConnection()
    chan = MockChannel()

    screen = SshScreen(conn, ssh_channel=chan)
    assert screen.fd_read is chan
    assert screen.fd_write is chan
    assert screen.loghandle is None
    screen.close()

    screen2 = SshScreen({"ssh_connection": conn, "ssh_channel": chan})
    assert screen2.ssh_connection is conn

    log_file = tmp_path / "sub" / "log.txt"
    screen3 = SshScreen(ssh_connection=conn, ssh_channel=chan, logfile=log_file)
    assert screen3.loghandle is not None
    screen3.close()
    assert screen3.loghandle is None
    # Closing twice is a no-op
    screen3.close()

    with pytest.raises(ValueError, match="Missing parameter ssh_connection"):
        SshScreen(ssh_connection=None, ssh_channel=chan)

    with pytest.raises(ValueError, match="Missing parameter ssh_channel"):
        SshScreen(ssh_connection=conn, ssh_channel=None)


def test_ssh_screen_do_read(tmp_path, capsys):
    conn = MockConnection(error_val=(101, "EFOO", "Some error"))
    chan = MockChannel()
    log_file = tmp_path / "log.txt"
    screen = SshScreen(ssh_connection=conn, ssh_channel=chan, logfile=log_file)

    chan.blocking_mode = True
    with pytest.raises(SshScreenError, match="We expect to get a none blocking SSH channel"):
        screen.do_read()

    chan.blocking_mode = False
    chan.read_queue.append(b"incoming data")
    buf_ref = [""]
    res = screen.do_read(buf_ref, max_size=50)
    assert res == (13, "incoming data")
    assert buf_ref[0] == "incoming data"
    assert log_file.read_text(encoding="utf-8") == "incoming data"

    # read str directly without buffer_ref and without loghandle
    screen_nolog = SshScreen(ssh_connection=conn, ssh_channel=chan)
    chan.read_queue.append("str data")
    assert screen_nolog.do_read() == (8, "str data")

    seen = {LIBSSH2_ERROR_EAGAIN}
    screen._log_read_error(seen)
    assert "SSH read error: 101 Some error" in capsys.readouterr().err
    screen._log_read_error(seen)
    assert "SSH read error" not in capsys.readouterr().err

    conn_no_err = MockConnection()
    conn_no_err.error = None
    screen_no_err = SshScreen(ssh_connection=conn_no_err, ssh_channel=chan)
    screen_no_err._log_read_error(seen)
    assert "SSH read error" not in capsys.readouterr().err

    # Read timeout 0
    res_none = screen.do_read(_timeout=0)
    assert res_none is None

    # Read timeout expired (> 0)
    chan.read_queue.clear()
    res_expired = screen.do_read(_timeout=0.01)
    assert res_expired is None

    screen.close()


def test_ssh_screen_type_string_and_timeout(monkeypatch):
    conn = MockConnection()
    chan = MockChannel()
    screen = SshScreen(ssh_connection=conn, ssh_channel=chan)

    screen.type_string({"text": "hello", "terminate_with": "EOT"})
    assert chan.written == ["hello"]
    assert chan.eof_sent is True

    # ETX terminate_with
    screen.type_string({"text": "abort", "terminate_with": "ETX"})
    assert chan.written[-1] == "abort\x03"

    # EOT without send_eof attribute
    class ChannelNoEof:
        def __init__(self):
            self.written = []

        def write(self, data):
            self.written.append(data)
            return len(data)

    chan_no_eof = ChannelNoEof()
    screen_no_eof = SshScreen(ssh_connection=conn, ssh_channel=chan_no_eof)
    screen_no_eof.type_string({"text": "fin", "terminate_with": "EOT"})
    assert chan_no_eof.written == ["fin"]

    # Timeout
    monkeypatch.setattr(screen, "elapsed", lambda _s: TYPE_STRING_TIMEOUT + 1)
    with pytest.raises(SshTimeoutError, match="consoles::ssh_screen::type_string: Timed out after"):
        screen.type_string({"text": "timeout test"})


def test_type_string_masks_secret_text(capsys):
    screen = SshScreen(ssh_connection=MockConnection(), ssh_channel=MockChannel())
    screen.type_string({"text": "hunter2", "secret": 1})
    logged = capsys.readouterr().err
    assert "hunter2" not in logged
    assert "[masked]" in logged

    screen.type_string({"text": "visible"})
    assert "visible" in capsys.readouterr().err

    serial = SerialScreen(MockChannel())
    serial.type_string({"text": "topsecret", "secret": 1})
    logged = capsys.readouterr().err
    assert "topsecret" not in logged
    assert "[masked]" in logged


def test_ssh_screen_write_errors():
    chan = MockChannel()
    write_attempts = [0]

    def failing_write(data):
        write_attempts[0] += 1
        if write_attempts[0] == 1:
            return None
        if write_attempts[0] == 2:
            return LIBSSH2_ERROR_EAGAIN
        return len(data)

    chan.write = failing_write
    conn = MockConnection(error_val=(LIBSSH2_ERROR_EAGAIN, "EAGAIN", "Again"))
    screen = SshScreen(ssh_connection=conn, ssh_channel=chan)

    screen.type_string({"text": "retry test"})
    assert write_attempts[0] == 3

    # Error chunk None with fatal error
    conn.error_val = (99, "FATAL", "Connection lost")
    with pytest.raises(SshScreenError, match="Lost SSH connection to SUT: 99 Connection lost"):
        screen._handle_write_error(None)

    # Error chunk negative with fatal error
    with pytest.raises(SshScreenError, match="Lost SSH connection to SUT: -5"):
        screen._handle_write_error(-5)

    # Error chunk negative with LIBSSH2_ERROR_EAGAIN
    screen._handle_write_error(LIBSSH2_ERROR_EAGAIN)

    # Int error code in conn.error
    conn.error_val = 88
    with pytest.raises(SshScreenError, match="Lost SSH connection to SUT: 88"):
        screen._handle_write_error(None)

    # Non-callable error
    conn.error = None
    with pytest.raises(SshScreenError, match="Lost SSH connection to SUT: 0"):
        screen._handle_write_error(None)
