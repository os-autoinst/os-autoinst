# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, private-member-access]
import os
import signal
import socket
import time

import pytest
from backend_helpers import make_backend

from os_autoinst.backend import base as backend_base
from os_autoinst.backend import capture as capture_module
from os_autoinst.backend import encoder as backend_encoder
from os_autoinst.backend.base import Backend
from os_autoinst.backend.errors import (
    BackendError,
    ConsoleReadError,
)


def test_capture_helpers(monkeypatch):
    backend = make_backend(monkeypatch)
    assert backend._additional_intervals() == []
    backend._wait_screen_change = {"no_wait": True}
    assert backend._additional_intervals() == [0.1]
    backend._wait_screen_change = None

    now = time.time()
    backend.last_update_request = 0
    backend.update_request_interval = 10
    requested = []
    monkeypatch.setattr(backend, "request_screen_update", lambda *_args: requested.append(True))
    assert backend._maybe_request_update(now, [], 5) == 5
    assert requested == [True]

    backend.assert_screen_last_check = 1
    backend.last_screenshot = now - 100
    backend.screenshot_interval = 1
    backend._maybe_detect_stall(now)
    assert backend.stall_detected == 1

    backend.last_screenshot = None
    assert backend._maybe_capture_screenshot(now, []) == 1
    assert backend.last_screenshot == now
    backend.last_screenshot = now - 2
    assert backend._maybe_capture_screenshot(now, []) == 1


def test_string_job_variables_become_numeric_capture_settings(monkeypatch):
    backend = make_backend(
        monkeypatch,
        variables={
            "XRES": "1280",
            "YRES": "800",
            "STALL_DETECT_FACTOR": "2.5",
            "NEEDLE_CHECK_FACTOR": "3",
            "_CHKSEL_RATE_WAIT_TIME": "5",
            "_CHKSEL_RATE_HITS": "20",
            "SCREENSHOTINTERVAL": "2",
        },
    )
    assert backend.xres == 1280
    assert backend.yres == 800
    assert backend.stall_detect_factor == pytest.approx(2.5)
    assert backend.needle_check_factor == pytest.approx(3.0)
    assert backend.wait_time_limit == pytest.approx(5.0)
    assert backend.hits_limit == 20
    assert backend.screenshot_interval == pytest.approx(2.0)


def test_read_set_accepts_string_rate_limits(monkeypatch):
    backend = make_backend(monkeypatch, variables={"_CHKSEL_RATE_WAIT_TIME": "5", "_CHKSEL_RATE_HITS": "2"})
    buckets = {"TIME": 0, "BUCKET": {42: 2}}
    monkeypatch.setattr(backend, "check_socket", lambda *_args, **_kwargs: True)
    with pytest.raises(ConsoleReadError, match="hit the read attempts threshold"):
        backend._handle_read_set([42], buckets)


def test_run_reads_string_screenshot_interval(monkeypatch):
    backend = make_backend(monkeypatch, variables={"SCREENSHOTINTERVAL": "2"})
    cmd_parent, cmd_child = socket.socketpair()
    rsp_parent, rsp_child = socket.socketpair()
    previous_handler = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(backend, "run_capture_loop", lambda: None)
    try:
        backend.run(cmd_child, rsp_child)
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        monkeypatch.setattr(backend_base, "_CURRENT", None)
        for sock in (cmd_parent, cmd_child, rsp_parent, rsp_child):
            sock.close()
    assert backend.screenshot_interval == pytest.approx(2.0)
    assert backend.update_request_interval == pytest.approx(1.0)


def test_run_does_not_register_command_socket_for_write(monkeypatch):
    backend = make_backend(monkeypatch, variables={"SCREENSHOTINTERVAL": "2"})
    cmd_parent, cmd_child = socket.socketpair()
    rsp_parent, rsp_child = socket.socketpair()
    previous_handler = signal.getsignal(signal.SIGTERM)
    write_sets = []
    monkeypatch.setattr(backend, "run_capture_loop", lambda: write_sets.append(backend.select_write.select()))
    try:
        backend.run(cmd_child, rsp_child)
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        monkeypatch.setattr(backend_base, "_CURRENT", None)
        for sock in (cmd_parent, cmd_child, rsp_parent, rsp_child):
            sock.close()
    assert write_sets == [[]]


def test_invalid_numeric_job_variable_fails_clearly(monkeypatch):
    with pytest.raises(BackendError, match="invalid numeric value for backend variable _CHKSEL_RATE_WAIT_TIME"):
        make_backend(monkeypatch, variables={"_CHKSEL_RATE_WAIT_TIME": "soon"})


def test_do_capture_and_loop(monkeypatch):
    backend = make_backend(monkeypatch)
    assert backend.do_capture({}) is False
    cmd_parent, cmd_child = socket.socketpair()
    backend.cmdpipe = os.dup(cmd_child.fileno())
    backend.select_read.add(backend.cmdpipe, "cmd")
    backend.select_write.add(backend.cmdpipe, "cmd")
    backend.last_screenshot = time.time()
    assert backend.do_capture({}, 0.01, time.time()) is True
    assert backend.do_capture({}, 0, time.time()) is False
    os.close(backend.cmdpipe)
    backend.cmdpipe = None
    cmd_parent.close()
    cmd_child.close()

    backend.do_capture = lambda *_args: False
    backend.last_screenshot = None
    backend.run_capture_loop()

    def explode(*args):
        raise RuntimeError("boom")

    closed = []
    backend.do_capture = explode
    monkeypatch.setattr(backend, "close_pipes", lambda *_args, **_kwargs: closed.append(True))
    backend.run_capture_loop()
    assert closed == [True]


def test_write_buffered_data(monkeypatch):
    backend = make_backend(monkeypatch)
    handle = os.open("/dev/null", os.O_WRONLY)
    buffers = [b"abc"]
    calls = iter([1, 2, 0])

    def fake_write(_handle, data):
        amount = next(calls)
        assert data
        return amount

    monkeypatch.setattr(backend_base.os, "write", fake_write)
    backend._write_buffered_data_to_file_handle("Encoder", buffers, handle)
    backend._write_buffered_data_to_file_handle("Encoder", buffers, handle)
    assert buffers == []
    monkeypatch.setattr(backend_base.os, "write", lambda *_args: (_ for _ in ()).throw(OSError("nope")))
    with pytest.raises(BackendError, match="not accepting data"):
        backend._write_buffered_data_to_file_handle("Encoder", [b"x"], handle)
    os.close(handle)


def test_read_and_write_sets(monkeypatch):
    backend = make_backend(monkeypatch)
    assert backend._handle_write_set([]) is None
    cmd_parent, cmd_child = socket.socketpair()
    backend.cmdpipe = os.dup(cmd_child.fileno())
    backend._handle_write_set([backend.cmdpipe])
    with pytest.raises(BackendError, match="error checking socket for write"):
        backend._handle_write_set([os.open("/dev/null", os.O_RDONLY)])
    os.close(backend.cmdpipe)
    backend.cmdpipe = None
    cmd_parent.close()
    cmd_child.close()

    read_handle = os.open("/dev/null", os.O_RDONLY)
    with pytest.raises(BackendError, match="error checking socket for read"):
        backend._handle_read_set([read_handle], {})
    os.close(read_handle)
    with pytest.raises(BackendError, match="error checking socket for read"):
        backend._handle_read_set([-1], {})

    buckets = {"TIME": 0, "BUCKET": {42: 100}}
    backend.hits_limit = 1
    backend.wait_time_limit = 1
    with pytest.raises(ConsoleReadError, match="hit the read attempts threshold"):
        backend._handle_read_set([42], buckets)


def test_stop_video_encoder(monkeypatch):
    backend = make_backend(monkeypatch)
    assert backend._stop_video_encoder() is None
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    backend.video_encoders = {pid: {"name": "encoder", "pipe": write_fd, "frames": [b"x"]}}
    monkeypatch.setattr(
        backend, "_write_buffered_data_to_file_handle", lambda _program, _buffers, _handle: _buffers.clear()
    )
    time.sleep(0.1)
    backend._stop_video_encoder()
    os.close(read_fd)

    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        time.sleep(5)
        os._exit(0)
    backend.video_encoders = {pid: {"name": "stuck", "pipe": write_fd, "frames": []}}

    class FakeTime:
        values = iter([0, 100])

        @classmethod
        def time(cls):
            return next(cls.values, 100)

        @staticmethod
        def sleep(_seconds):
            return None

    monkeypatch.setattr(backend_encoder, "time", FakeTime)
    backend._stop_video_encoder()
    os.waitpid(pid, 0)
    os.close(read_fd)


def test_write_set_encoders(monkeypatch):
    backend = make_backend(monkeypatch)
    encoder_read, encoder_write = os.pipe()
    external_read, external_write = os.pipe()
    backend.encoder_pipe = encoder_write
    backend.external_video_encoder_cmd_pipe = external_write
    backend.video_frame_data = [b"frame"]
    backend.external_video_encoder_image_data = [b"external"]
    written = []
    monkeypatch.setattr(
        backend, "_write_buffered_data_to_file_handle", lambda *args: written.append(args) or args[1].clear()
    )
    monkeypatch.setattr(backend, "check_socket", lambda *_args, **_kwargs: True)
    backend._handle_write_set([encoder_write, external_write, 999])
    assert [item[0] for item in written] == ["Encoder", "External encoder"]

    monkeypatch.setattr(backend, "check_socket", lambda *_args, **_kwargs: True)
    backend.encoder_pipe = None
    backend.external_video_encoder_cmd_pipe = None
    backend._handle_write_set([999, 1000])
    os.close(encoder_read)
    os.close(encoder_write)
    os.close(external_read)
    os.close(external_write)


def test_write_video_encoder_continues_while_pipe_writes(monkeypatch):
    backend = make_backend(monkeypatch)
    calls = []

    def write(label, buffers, handle):
        calls.append((label, len(buffers), handle))
        if len(calls) == 1:
            buffers.pop(0)
        else:
            buffers.clear()

    monkeypatch.setattr(backend, "_write_buffered_data_to_file_handle", write)
    monkeypatch.setattr(capture_module.select_module, "select", lambda *_args: ([], [7], []))
    backend._write_video_encoder("Encoder", [b"a", b"b"], 7)
    assert calls == [("Encoder", 2, 7), ("Encoder", 1, 7)]

    calls.clear()
    monkeypatch.setattr(backend, "_write_buffered_data_to_file_handle", lambda *args: calls.append(args))
    monkeypatch.setattr(capture_module.select_module, "select", lambda *_args: ([], [], []))
    backend._write_video_encoder("Encoder", [b"a"], 7)
    assert calls == [("Encoder", [b"a"], 7)]

    calls.clear()
    monkeypatch.setattr(backend, "_write_buffered_data_to_file_handle", lambda *args: calls.append(args))
    monkeypatch.setattr(capture_module.select_module, "select", lambda *_args: ([], [7], []))
    backend._write_video_encoder("Encoder", [], 7)
    assert calls == []


def test_do_capture_interleaved(monkeypatch):
    backend = make_backend(monkeypatch)
    backend.cmdpipe = 1
    backend.last_screenshot = 0
    backend.last_update_request = 0
    backend.update_request_interval = 1000
    backend.screenshot_interval = 1000
    handled = []

    def record_command(command):
        handled.append(command)

    monkeypatch.setattr(backend, "_handle_cmd", record_command)
    monkeypatch.setattr(capture_module.select_module, "select", lambda *_args: ([], [], []))
    backend.interleaved_cmds = [[{"cmd": "later"}, 0]]
    assert backend.do_capture({}) is True
    assert handled == [{"cmd": "later"}]
    assert backend.interleaved_cmds == []
    backend.cmdpipe = None


def test_reap_encoder_child_process_error(monkeypatch):
    monkeypatch.setattr(backend_base.os, "waitpid", lambda *_args: (_ for _ in ()).throw(ChildProcessError()))
    assert Backend._reap_encoder(12345) is True


def test_stop_video_encoder_loops(monkeypatch):
    backend = make_backend(monkeypatch)
    backend.video_encoders = {1: {"name": "loop", "pipe": -1, "frames": []}}
    results = iter([False, True])
    monkeypatch.setattr(backend, "_reap_encoder", lambda _pid: next(results))
    backend._stop_video_encoder()
    assert backend.video_encoders == {}


def test_do_capture_screen_change_skips_still(monkeypatch):
    backend = make_backend(monkeypatch)
    backend.cmdpipe = 1
    backend._check_for_screen_change = lambda _now: True
    still = []
    backend._check_for_still_screen = still.append
    monkeypatch.setattr(capture_module.select_module, "select", lambda *_args: ([], [], []))
    assert backend.do_capture({}) is True
    assert still == []
    backend.cmdpipe = None


def test_maybe_request_update_positive(monkeypatch):
    backend = make_backend(monkeypatch)
    backend.update_request_interval = 10
    backend.last_update_request = 100
    assert backend._maybe_request_update(101, [2], 20) == 1
