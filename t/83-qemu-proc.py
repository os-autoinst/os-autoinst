# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
from pathlib import Path

from os_autoinst.qemu.proc import PID_FILE, Proc


def test_exec_qemu_drains_streams(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    proc = Proc()
    fd = proc.exec_qemu(["sh", "-c", "printf out; printf err >&2"])
    assert isinstance(fd, int)
    assert proc.qemu_pid() is not None
    assert (tmp_path / PID_FILE).read_text() == str(proc.qemu_pid())
    assert proc.read_stdout(100, 5) == b"out"
    assert proc.read_stderr(100, 5) == b"err"
    assert proc.waitpid(5) == proc.qemu_pid()
    assert proc.read_stdout(100, 0) == b""
    assert proc.read_stderr(100, 0) == b""


def test_waitpid_without_process():
    proc = Proc()
    assert proc.qemu_pid() is None
    assert proc.waitpid() is None


def test_waitpid_timeout(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    proc = Proc()
    proc.exec_qemu(["sh", "-c", "sleep 5"])
    assert proc.waitpid(0.1) is None
    proc.stop_qemu(1)
    assert proc.waitpid(5) == proc.qemu_pid()


def test_stop_qemu_graceful(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    proc = Proc()
    proc.exec_qemu(["sleep", "30"])
    proc.stop_qemu(2)
    assert proc.process is not None
    assert proc.process.poll() is not None
    assert proc.waitpid(5) == proc.qemu_pid()


def test_stop_qemu_kills_unresponsive_child(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    proc = Proc()
    proc.exec_qemu(["sh", "-c", 'trap "" TERM; sleep 30'])
    proc.stop_qemu(0.2)
    assert proc.process is not None
    assert proc.process.poll() is not None
    assert proc.waitpid(5) == proc.qemu_pid()


def test_stop_qemu_without_running_process(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    proc = Proc()
    proc.stop_qemu()
    proc.exec_qemu(["sh", "-c", "exit 0"])
    assert proc.waitpid(5) is not None
    proc.stop_qemu()
    assert Path(PID_FILE).exists()


def test_read_stream_timeout(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    proc = Proc()
    proc.exec_qemu(["sleep", "5"])
    assert proc.read_stdout(10, 0) == b""
    assert proc.read_stderr(10, 0) == b""
    proc.stop_qemu(1)


def test_reader_stops_when_the_stream_errors():
    class BrokenStream:
        def read(self, _size):
            raise OSError("closed stream")

    Proc()._reader(BrokenStream(), bytearray())
