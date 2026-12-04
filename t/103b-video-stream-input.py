#!/usr/bin/env python3
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Input, keyboard, pointer and teardown of the video stream console."""

# ruff: file-ignore[private-member-access]

import time

import pytest
import video_stream_harness as harness

from os_autoinst import vars as runtime_vars
from os_autoinst.backend.errors import BackendError
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.console.video_base import VideoBaseConsole
from os_autoinst.console.video_stream import DV_TIMINGS_CHECK_INTERVAL, STALL_THRESHOLD, VideoStreamConsole


def test_v4l2_resolution(tmp_path, monkeypatch):
    """Reconnect when the DV timings change and stop on a disconnected signal."""
    tools = harness.Tools(tmp_path, monkeypatch)
    v4l2 = harness.V4l2(tmp_path, monkeypatch, tools)
    tools.install("ffmpeg", harness.FFMPEG_HOLD)
    tools.install("ssh", harness.SSH)
    monkeypatch.setenv("SSH_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.setenv("FRAME_SOURCE", str(harness.DATA / "frame1.ppm"))
    v4l2.configure(get="640x480p60", set_dv="BT timings set", query="640x480p60")
    console = harness.console(url="/dev/video0", video_cmd_prefix="ssh host")
    console.activate()
    assert console.dv_timings == "640x480p60"
    assert (tmp_path / "ssh.log").read_text().splitlines()[-1] == (
        "host v4l2-ctl --device /dev/video0 --concise --get-dv-timings"
    )

    v4l2.clear()
    console.dv_timings_last_check = DV_TIMINGS_CHECK_INTERVAL
    console.update_framebuffer()
    assert console.dv_timings == "640x480p60"
    assert v4l2.calls() == ["--device /dev/video0 --concise --query-dv-timings"]

    v4l2.clear()
    console.update_framebuffer()
    assert v4l2.calls() == []

    v4l2.configure(query="1024x768p60", get="1024x768p60", set_dv="BT timings set")
    console.dv_timings_last_check = DV_TIMINGS_CHECK_INTERVAL
    console.update_framebuffer()
    assert console.dv_timings == "1024x768p60"
    assert v4l2.calls() == [
        "--device /dev/video0 --concise --query-dv-timings",
        "--device /dev/video0 --concise --set-dv-bt-timings query",
        "--device /dev/video0 --concise --get-dv-timings",
    ]

    v4l2.clear()
    v4l2.configure(query="0")
    console.dv_timings_last_check = DV_TIMINGS_CHECK_INTERVAL
    console.update_framebuffer()
    assert not console.dv_timings
    assert v4l2.calls() == ["--device /dev/video0 --concise --query-dv-timings"]
    console.disable_video()


def test_request_screen_update(tmp_path, monkeypatch):
    """Reconnect a stalled ffmpeg stream and leave a live one and an idle console alone."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ffmpeg", harness.FFMPEG_HOLD)
    monkeypatch.setenv("FRAME_SOURCE", str(harness.DATA / "frame1.ppm"))
    console = harness.console()
    console.connect_remote({"url": "udp://@:5004"})
    assert harness.wait_for_screen(console, tmp_path, harness.reference(tmp_path, "frame1.png")) is not None
    console.request_screen_update()
    assert console.ffmpeg is not None
    console.disable_video()

    tiny = tmp_path / "tiny.ppm"
    tiny.write_bytes(b"P6\n2 2\n255\n" + b"\x20\x40\x60" * 4)
    monkeypatch.setenv("FRAME_SOURCE", str(tiny))
    tools.install("ffmpeg", harness.FFMPEG)
    live = harness.console()
    live.connect_remote({"url": "udp://@:5004"})
    assert live.ffmpeg is not None
    live.ffmpeg.wait()
    live.request_screen_update()
    assert live.current_screen() is not None
    live.disable_video()
    monkeypatch.setenv("FRAME_SOURCE", str(harness.DATA / "frame1.ppm"))

    tools.install("ffmpeg", harness.FFMPEG_IDLE)
    console.connect_remote({"url": "udp://@:5004"})
    assert console.ffmpeg is not None
    stalled = console.ffmpeg
    console._last_update_received = time.time() - STALL_THRESHOLD - 1
    console.request_screen_update()
    assert console.ffmpeg is not None
    assert console.ffmpeg.pid != stalled.pid
    assert stalled.poll() is not None
    console.disable_video()

    idle = harness.console()
    idle.request_screen_update()
    assert idle.ffmpeg is None


def test_input_events(tmp_path, monkeypatch):
    """Send pointer and key commands through the input helper of the Perl oracle."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ffmpeg", harness.FFMPEG_HOLD)
    monkeypatch.setenv("FRAME_SOURCE", str(harness.DATA / "frame1.ppm"))
    log = tmp_path / "commands.log"
    console = harness.console(input_cmd=harness.input_command(tmp_path, harness.INPUT_HELPER, log))
    console.activate()
    console.mouse_set({"x": 320, "y": 420})
    console.mouse_set({"x": 320, "y": 420})
    console.mouse_button({"button": "left", "bstate": 1})
    console.mouse_button({"button": "left", "bstate": 0})
    console.mouse_button({"button": "middle", "bstate": 1})
    console.mouse_button({"button": "middle", "bstate": 0})
    console.mouse_button({"button": "right", "bstate": 1})
    console.mouse_button({"button": "right", "bstate": 0})
    console.mouse_button({"button": "unknown", "bstate": 1})
    console.mouse_set({"x": 900, "y": 100})
    console.mouse_set({"x": 900, "y": 100})
    console.mouse_hide({"border_offset": "10"})
    console.disable()
    assert log.read_text().splitlines() == [
        "mouse_move 320 420",
        "mouse_move 325 420",
        "mouse_move 320 420",
        "mouse_button 1",
        "mouse_button 0",
        "mouse_button 4",
        "mouse_button 0",
        "mouse_button 2",
        "mouse_button 0",
        "mouse_button 0",
        "mouse_move 900 100",
        "mouse_move 895 100",
        "mouse_move 900 100",
        "mouse_move 1013 757",
    ]

    console.activate()
    console.send_key({"key": "a"})
    console.send_key({"key": "ctrl-x"})
    console.type_string({"text": "some test\n"})
    console.type_string({"text": "a-b\n\r"})
    console.type_string({"text": "a", "max_interval": 4})
    assert console.get_last_mouse_set() == {"x": -1, "y": -1}
    console.disable()
    assert log.read_text().splitlines()[14:] == [
        "a",
        "ctrl-x",
        "s",
        "o",
        "m",
        "e",
        "spc",
        "t",
        "e",
        "s",
        "t",
        "ret",
        "a",
        "minus",
        "b",
        "ret",
        "a",
    ]


def test_input_helper_rejects_bad_replies(tmp_path, monkeypatch):
    """Die when the input helper refuses a key, pointer move or button."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ffmpeg", harness.FFMPEG_HOLD)
    log = tmp_path / "commands.log"
    command = harness.input_command(tmp_path, harness.BAD_INPUT_HELPER, log)
    console = harness.console(input_cmd=command)
    console.activate()
    with pytest.raises(RuntimeError, match="Send key failed: no"):
        console.send_key_event("a", 0.1)
    with pytest.raises(RuntimeError, match="Mouse move failed: no"):
        console.mouse_move_to(1, 2)
    with pytest.raises(RuntimeError, match="Mouse button failed: no"):
        console.mouse_button({"button": "left", "bstate": 1})
    console.disable()

    silent = harness.console()
    silent.send_key_event("a", 0.1)
    silent.mouse_move_to(1, 2)
    assert silent.mouse_button({"button": "left", "bstate": 1}) is None


def test_input_pipe_closed(tmp_path, monkeypatch):
    """Report a key whose input pipe cannot be written to or read from."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ffmpeg", harness.FFMPEG_HOLD)
    console = harness.console(input_cmd=harness.input_command(tmp_path, harness.INPUT_HELPER, tmp_path / "first.log"))
    console.activate()
    assert console.input is not None
    console.input.process.stdin.close()
    with pytest.raises(RuntimeError, match="failed to send 'a' input event"):
        console.send_key_event("a", 0.1)
    console.disable()

    silent = harness.console(input_cmd=harness.input_command(tmp_path, harness.INPUT_HELPER, tmp_path / "second.log"))
    silent.activate()
    assert silent.input is not None
    silent.input.process.stdout.close()
    with pytest.raises(RuntimeError, match="Send key failed: "):
        silent.send_key_event("a", 0.1)
    silent.disable()


def test_keyboard_emulator(tmp_path, monkeypatch):
    """Send key and type requests to the configured keyboard emulator."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ffmpeg", harness.FFMPEG_HOLD)
    monkeypatch.setenv("FRAME_SOURCE", str(harness.DATA / "frame1.ppm"))
    recorded = []
    server = harness.serve_keyboard(recorded)
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/cmd"
        log = tmp_path / "commands.log"
        console = harness.console(
            variables={"GENERAL_HW_KEYBOARD_URL": url},
            input_cmd=harness.input_command(tmp_path, harness.INPUT_HELPER, log),
        )
        console.activate()
        assert console.send_key({"key": "a"}) == {}
        assert console.send_key({"key": "ctrl-x"}) == {}
        assert console.type_string({"text": "some test\n"}) == {}
        console.disable()
        assert recorded == ["/cmd?sendkey=a", "/cmd?sendkey=ctrl-x", "/cmd?type=some+test%0A"]
        assert not log.read_text()
    finally:
        server.shutdown()
        server.server_close()

    recorded.clear()
    server = harness.serve_keyboard(recorded, status=500)
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/cmd"
        console = harness.console(variables={"GENERAL_HW_KEYBOARD_URL": url})
        assert console.send_key({"key": "a"}) == {}
        assert recorded == ["/cmd?sendkey=a"]
    finally:
        server.shutdown()
        server.server_close()


def test_typing_limit():
    """Read the typing limit from the console variables and the global store."""
    assert harness.console()._typing_limit() == pytest.approx(30.0)
    assert harness.console(variables={"TYPING_LIMIT": 10})._typing_limit() == pytest.approx(10.0)
    assert harness.console(variables={"TYPING_LIMIT": 0})._typing_limit() == pytest.approx(1.0)
    runtime_vars.set_var("TYPING_LIMIT", 7)
    try:
        assert harness.console()._typing_limit() == pytest.approx(7.0)
    finally:
        runtime_vars.set_var("TYPING_LIMIT", None)


def test_mouse_without_backend():
    """Refuse mouse coordinates without a backend resolution."""
    console = harness.console(with_backend=False)
    with pytest.raises(RuntimeError, match="no backend"):
        console.mouse_width()
    with pytest.raises(RuntimeError, match="no backend"):
        console.mouse_height()
    with pytest.raises(ValueError, match="need parameters x and y"):
        console._mouse_move(None, 1)
    with pytest.raises(ValueError, match="Need x/y arguments"):
        console.mouse_set({})
    with pytest.raises(ValueError, match="Need x/y arguments"):
        console.mouse_set({"x": 1})
    base = VideoBaseConsole("video-base", {}, variables={})
    assert base.activate() is None
    assert base.screen() is base
    assert base.get_last_mouse_set() == {"x": -1, "y": -1}
    with pytest.raises(AttributeError):
        base.send_key({"key": "a"})
    with pytest.raises(AttributeError):
        base.type_string({"text": "a"})


def test_screen_and_teardown(tmp_path, monkeypatch):
    """Return the console as its screen and stop every helper process once."""
    tools = harness.Tools(tmp_path, monkeypatch)
    tools.install("ustreamer", harness.USTREAMER)
    sink = harness.shm_dir(tmp_path, monkeypatch) / harness.SINK_NAME
    sink.write_bytes(b"")
    console = harness.console(url="ustreamer:///dev/video0")
    assert console.screen() is console
    assert console.current_screen() is None
    assert console.update_framebuffer() == 0
    assert console.ustreamer_last_id == 0
    console.connect_remote({"url": "ustreamer:///dev/video0"})
    assert console._stop_process("ffmpeg") is None
    assert console.disable_video() == -15
    assert console.ustreamer_last_id == 0
    assert console._stop_process("ustreamer") is None
    assert console.disable_video() is None
    assert console.disable() is None


def test_registry_resolution():
    """Resolve the video consoles from the registry without a feature switch."""
    config = {
        "video-stream": {"class": "consoles::video_stream", "args": {"url": "udp://@:5004"}},
        "video-base": {"class": "consoles::video_base", "args": {}},
    }
    registry = ConsoleRegistry(config, env={}, variables={"GENERAL_HW_KEYBOARD_URL": "http://127.0.0.1/cmd"})
    assert registry.implementation("video-stream") == "python"
    assert registry.implementation("video-base") == "python"
    stream = registry.console("video-stream")
    assert isinstance(stream, VideoStreamConsole)
    assert stream.args["url"] == "udp://@:5004"
    base = registry.console("video-base")
    assert isinstance(base, VideoBaseConsole)
    assert base._variable("GENERAL_HW_KEYBOARD_URL") == "http://127.0.0.1/cmd"

    retained = ConsoleRegistry(
        config,
        env={"OS_AUTOINST_IMPL_CONSOLE_VIDEO_STREAM": "legacy"},
        variables={},
    )
    assert isinstance(retained.console("video-stream"), VideoStreamConsole)

    unknown = ConsoleRegistry({"unported": {"class": "consoles::unported", "args": {}}})
    with pytest.raises(BackendError, match="unknown console 'unported'"):
        unknown.console("unported")
