#!/usr/bin/env python3
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Frame sources and frame decoding of the video stream console."""

# ruff: file-ignore[private-member-access]

import time

import pytest
import video_stream_harness as harness


def test_frames_parsing(tmp_path, monkeypatch):
    """Decode single, multiple, incomplete, invalid and 16 bit PPM frames."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ffmpeg", harness.FFMPEG_HOLD)
    console = harness.console()
    monkeypatch.setenv("FRAME_SOURCE", str(harness.DATA / "frame1.ppm"))
    console.connect_remote({"url": "udp://@:5004"})
    assert harness.wait_for_screen(console, tmp_path, harness.reference(tmp_path, "frame1.png")) is not None
    console.disable_video()

    monkeypatch.setenv("FRAME_SOURCE", str(harness.DATA / "frames12.ppm"))
    console.connect_remote({"url": "udp://@:5004"})
    assert harness.wait_for_screen(console, tmp_path, harness.reference(tmp_path, "frame2.png")) is not None
    assert (console.width, console.height) == (1024, 768)
    console.disable_video()

    tools.install("ffmpeg", harness.FFMPEG)
    monkeypatch.setenv("FRAME_SOURCE", str(harness.DATA / "incompleteframe.ppm"))
    console.connect_remote({"url": "udp://@:5004"})
    assert console.ffmpeg is not None
    console.ffmpeg.wait()
    assert console.update_framebuffer() == 0
    console.disable_video()

    monkeypatch.setenv("FRAME_SOURCE", str(harness.DATA / "accept-ssh-host-key.png"))
    console.connect_remote({"url": "udp://@:5004"})
    assert console.ffmpeg is not None
    console.ffmpeg.wait()
    with pytest.raises(RuntimeError, match="Invalid PPM header"):
        console.update_framebuffer()
    console.disable_video()

    wide = tmp_path / "wide.ppm"
    wide.write_bytes(b"P6\n2 2\n65535\n" + b"\x00\x01" * 12)
    tools.install("ffmpeg", harness.FFMPEG_HOLD)
    monkeypatch.setenv("FRAME_SOURCE", str(wide))
    console.connect_remote({"url": "udp://@:5004"})
    harness.wait_for_update(console)
    assert (console.width, console.height) == (2, 2)
    console.disable_video()


def test_ffmpeg_without_process():
    """Report no frame when no ffmpeg process was started."""
    console = harness.console()
    with pytest.raises(RuntimeError, match="ffmpeg is not running"):
        console._receive_frame_ffmpeg()


def test_ffmpeg_without_output(tmp_path, monkeypatch):
    """Report no frame when a finished ffmpeg left an empty pipe."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ffmpeg", "#!/bin/sh\nexit 0\n")
    console = harness.console()
    console.connect_remote({"url": "udp://@:5004"})
    assert console.ffmpeg is not None
    console.ffmpeg.wait()
    assert console.update_framebuffer() == 0
    console.disable_video()


def test_ffmpeg_closed_while_running(tmp_path, monkeypatch):
    """Die when the ffmpeg pipe closes although the process still runs."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ffmpeg", harness.FFMPEG_CLOSED)
    console = harness.console()
    console.connect_remote({"url": "udp://@:5004"})
    deadline = time.monotonic() + 5
    message = ""
    while not message:
        try:
            console.update_framebuffer()
        except RuntimeError as error:
            message = str(error)
            break
        assert time.monotonic() < deadline, "ffmpeg pipe was never closed"
        time.sleep(0.01)
    assert "ffmpeg closed: 0" in message
    console.disable_video()


def test_missing_helper_binaries(tmp_path, monkeypatch):
    """Report the console URL when a helper program cannot be started."""
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    console = harness.console()
    with pytest.raises(RuntimeError, match="Failed to start ffmpeg for video stream at udp://@:5004"):
        console.connect_remote_video("udp://@:5004")
    with pytest.raises(RuntimeError, match="Failed to start ustreamer for video stream at ustreamer:///dev/video9"):
        console.connect_remote_video("ustreamer:///dev/video9")


def test_ustreamer_startup_failures(tmp_path, monkeypatch):
    """Report a ustreamer startup timeout, an unsupported arch and an unopenable memsink."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ustreamer", harness.USTREAMER)
    monkeypatch.setattr(harness.video_stream, "USTREAMER_STARTUP_ATTEMPTS", 2)
    monkeypatch.setattr(harness.video_stream, "USTREAMER_STARTUP_INTERVAL", 0.001)
    directory = harness.shm_dir(tmp_path, monkeypatch)
    console = harness.console(url="ustreamer:///dev/video9")
    with pytest.raises(RuntimeError, match="ustreamer startup timeout"):
        console.connect_remote_video("ustreamer:///dev/video9")
    console.disable_video()

    machine = harness.video_stream.platform.machine
    monkeypatch.setattr(harness.video_stream.platform, "machine", lambda: "riscv64")
    with pytest.raises(RuntimeError, match="unsupported arch"):
        console.connect_remote_video("ustreamer:///dev/video9")
    monkeypatch.setattr(harness.video_stream.platform, "machine", machine)

    spare = directory / harness.SPARE_SINK_NAME
    spare.write_bytes(b"")

    def fail_open(_handle):
        raise PermissionError("denied")

    monkeypatch.setattr(harness.video_frames, "UstreamerSink", fail_open)
    with pytest.raises(RuntimeError, match="Failed to open ustreamer memsink"):
        console.connect_remote_video("ustreamer:///dev/video9")
    console.disable_video()


def test_ustreamer_frames(tmp_path, monkeypatch):
    """Decode the ustreamer fixtures of every supported version and format."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ustreamer", harness.USTREAMER)
    sink = harness.shm_dir(tmp_path, monkeypatch) / harness.SINK_NAME
    cases = [
        ("ustreamer-shared-no-signal", "ustreamer-shared-no-signal.png", "ustreamer:///dev/video0", True),
        ("ustreamer-shared-full-frame", "ustreamer-shared-full-frame.png", "ustreamer:///dev/video0", False),
        ("ustreamer7-shared-no-signal", "ustreamer7-shared-no-signal.png", "ustreamer:///dev/video0", False),
        (
            "ustreamer7-shared-full-frame-rgb3",
            "ustreamer7-shared-full-frame-rgb3.png",
            "ustreamer:///dev/video0",
            False,
        ),
        ("ustreamer7-shared-full-frame", "ustreamer7-shared-full-frame.png", "ustreamer:///dev/video0", False),
        (
            "ustreamer7-shared-full-frame-bgr3",
            "ustreamer7-shared-full-frame-bgr3.png",
            "ustreamer:///dev/video0",
            False,
        ),
        (
            "ustreamer10-shared-full-frame-jpeg",
            "ustreamer10-shared-full-frame-jpeg.png",
            "ustreamer:///dev/video0?format=JPEG",
            True,
        ),
        (
            "ustreamer11-shared-full-frame-bgr3",
            "ustreamer11-shared-full-frame-bgr3.png",
            "ustreamer:///dev/video0?format=BGR3",
            False,
        ),
    ]
    for fixture, png, url, jpeg in cases:
        sink.write_bytes((harness.DATA / fixture).read_bytes())
        console = harness.console(url=url)
        console.connect_remote({"url": url})
        tolerance = harness.JPEG_DRIFT if jpeg else None
        assert harness.wait_for_screen(console, tmp_path, harness.reference(tmp_path, png), tolerance) is not None
        assert console.update_framebuffer() == 0
        console.disable_video()


def test_ustreamer_rejects_bad_mappings(tmp_path, monkeypatch):
    """Refuse frames with an invalid magic, an unsupported version or format and unreadable data."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ustreamer", harness.USTREAMER)
    sink = harness.shm_dir(tmp_path, monkeypatch) / harness.SINK_NAME

    def connected():
        console = harness.console(url="ustreamer:///dev/video0")
        console.connect_remote({"url": "ustreamer:///dev/video0"})
        return console

    sink.write_bytes((harness.DATA / "frame1.ppm").read_bytes())
    console = connected()
    assert console.update_framebuffer() == 0
    assert console.ustreamer_last_id == 0
    console.disable_video()

    sink.write_bytes((harness.DATA / "ustreamer6-invalid").read_bytes())
    console = connected()
    with pytest.raises(RuntimeError, match="Unsupported ustreamer version '6'"):
        console.update_framebuffer()
    console.disable_video()

    sink.write_bytes(harness.ustreamer_frame(format_name=b"XV30", data=b"\x00\x00\x00\x00"))
    console = connected()
    with pytest.raises(RuntimeError, match="Unsupported video format 'XV30'"):
        console.update_framebuffer()
    console.disable_video()

    sink.write_bytes(harness.ustreamer_frame(format_name=b"JPEG", data=b"not a jpeg"))
    console = connected()
    screen = console.current_screen()
    assert screen is not None
    assert screen.width == 0
    console.disable_video()


def test_ustreamer_used_and_frame_id(tmp_path, monkeypatch):
    """Skip an empty sink, an empty frame and a frame that repeats the last frame id."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ustreamer", harness.USTREAMER)
    sink = harness.shm_dir(tmp_path, monkeypatch) / harness.SINK_NAME
    sink.write_bytes(b"")
    console = harness.console(url="ustreamer:///dev/video0")
    console.connect_remote({"url": "ustreamer:///dev/video0"})
    assert console.update_framebuffer() == 0
    console.disable_video()

    sink.write_bytes(harness.ustreamer_frame(used=0))
    console.connect_remote({"url": "ustreamer:///dev/video0"})
    assert console.update_framebuffer() == 0
    console.disable_video()

    sink.write_bytes(harness.ustreamer_frame(frame_id=2, data=b"\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c"))
    console.connect_remote({"url": "ustreamer:///dev/video0"})
    assert console.update_framebuffer() == 1
    assert console.ustreamer_last_id == 2
    assert console.update_framebuffer() == 0
    console.disable_video()


def test_ustreamer_without_sink():
    """Refuse to read frames when no ustreamer sink was opened."""
    console = harness.console(url="ustreamer:///dev/video0")
    with pytest.raises(RuntimeError, match="ustreamer is not running"):
        console._receive_frame_ustreamer()
