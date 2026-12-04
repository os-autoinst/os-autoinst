#!/usr/bin/env python3
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Command lines, v4l2 control and connection of the video stream console."""

# ruff: file-ignore[private-member-access]

import pytest
import video_stream_harness as harness

from os_autoinst.console.video_stream import VideoStreamConsole


def test_connect_stream(tmp_path, monkeypatch):
    """Detect DV timings support and honour the device and EDID arguments."""
    tools = harness.Tools(tmp_path, monkeypatch)
    v4l2 = harness.V4l2(tmp_path, monkeypatch, tools)
    tools.install("ffmpeg", harness.FFMPEG_HOLD)
    monkeypatch.setenv("FRAME_SOURCE", str(harness.DATA / "frame1.ppm"))
    console = harness.console()
    console.connect_remote({"url": "udp://@:5004"})
    assert console.dv_timings_supported == 0
    assert v4l2.calls() == []
    console.disable_video()

    v4l2.configure(get="")
    console.connect_remote({"url": "/dev/video0"})
    assert console.dv_timings_supported == 0
    assert v4l2.calls() == ["--device /dev/video0 --concise --get-dv-timings"]
    console.disable_video()

    v4l2.clear()
    v4l2.configure(get="0x0pnan")
    console.connect_remote({"url": "/dev/video0"})
    assert console.dv_timings_supported == 1
    assert not console.dv_timings
    assert v4l2.calls() == [
        "--device /dev/video0 --concise --get-dv-timings",
        "--device /dev/video0 --concise --set-dv-bt-timings query",
    ]
    console.disable_video()

    v4l2.clear()
    v4l2.configure(get="640x480p60", set_dv="BT timings set")
    console.connect_remote({"url": "/dev/video0"})
    assert console.dv_timings_supported == 1
    assert console.dv_timings == "640x480p60"
    assert v4l2.calls() == [
        "--device /dev/video0 --concise --get-dv-timings",
        "--device /dev/video0 --concise --set-dv-bt-timings query",
        "--device /dev/video0 --concise --get-dv-timings",
    ]
    console.disable_video()

    v4l2.clear()
    v4l2.configure(edid="type=hdmi", get="640x480p60", set_dv="BT timings set")
    console.connect_remote({"url": "/dev/video0", "edid": "type=hdmi"})
    assert v4l2.calls() == [
        "--device /dev/video0 --concise --set-edid type=hdmi",
        "--device /dev/video0 --concise --get-dv-timings",
        "--device /dev/video0 --concise --set-dv-bt-timings query",
        "--device /dev/video0 --concise --get-dv-timings",
    ]
    console.disable_video()

    v4l2.configure(status="1")
    with pytest.raises(RuntimeError, match="Failed to set EDID"):
        console.connect_remote({"url": "/dev/video0", "edid": "type=hdmi"})
    v4l2.configure(status="0")


def test_v4l2_ctl(tmp_path, monkeypatch):
    """Run v4l2-ctl through the command prefix, strip its marker and report failures."""
    tools = harness.Tools(tmp_path, monkeypatch)
    v4l2 = harness.V4l2(tmp_path, monkeypatch, tools)
    tools.install("ssh", harness.SSH)
    monkeypatch.setenv("SSH_LOG", str(tmp_path / "ssh.log"))
    v4l2.configure(get="DV timings: 1280x720p60")
    assert VideoStreamConsole._v4l2_ctl("/dev/video0?fps=3", "ssh host", "--get-dv-timings") == "1280x720p60"
    assert v4l2.calls() == ["--device /dev/video0 --concise --get-dv-timings"]
    v4l2.configure(status="1")
    assert VideoStreamConsole._v4l2_ctl("/dev/video0", None, "--get-dv-timings") is None
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert VideoStreamConsole._v4l2_ctl("/dev/video0", None, "--get-dv-timings") is None


def test_ffmpeg_cmd():
    """Build the ffmpeg command lines of the Perl oracle."""
    console = harness.console()
    assert console._get_ffmpeg_cmd("udp://@:5004") == [
        "ffmpeg",
        "-loglevel",
        "fatal",
        "-i",
        "udp://@:5004",
        "-vcodec",
        "ppm",
        "-f",
        "rawvideo",
        "-r",
        "4",
        "-",
    ]
    assert console._get_ffmpeg_cmd("/dev/video0?fps=3") == [
        "ffmpeg",
        "-loglevel",
        "fatal",
        "-i",
        "/dev/video0",
        "-vcodec",
        "ppm",
        "-f",
        "rawvideo",
        "-r",
        "3",
        "-",
    ]
    with pytest.raises(RuntimeError, match="does not support format="):
        console._get_ffmpeg_cmd("/dev/video0?fps=3&format=BGR3")
    prefixed = harness.console(video_cmd_prefix="ssh host")
    assert prefixed._get_ffmpeg_cmd("udp://@:5004") == [
        "ssh",
        "host",
        "ffmpeg",
        "-loglevel",
        "fatal",
        "-i",
        "udp://@:5004",
        "-vcodec",
        "ppm",
        "-f",
        "rawvideo",
        "-r",
        "4",
        "-",
    ]


def test_ustreamer_cmd():
    """Build all five ustreamer command lines of the Perl oracle."""
    console = harness.console()
    sink = harness.SINK_NAME
    common = ["--raw-sink", sink, "--raw-sink-rm", "--persistent", "--dv-timings"]
    assert console._get_ustreamer_cmd("/dev/video0", sink) == [
        "ustreamer",
        "--device",
        "/dev/video0",
        "-f",
        "5",
        "-m",
        "UYVY",
        "-c",
        "NOOP",
        *common,
    ]
    assert console._get_ustreamer_cmd("/dev/video0?fps=2&format=BGR24", sink) == [
        "ustreamer",
        "--device",
        "/dev/video0",
        "-f",
        "2",
        "-m",
        "BGR24",
        "-c",
        "NOOP",
        *common,
    ]
    assert console._get_ustreamer_cmd("/dev/video0?format=BGR24", sink) == [
        "ustreamer",
        "--device",
        "/dev/video0",
        "-f",
        "5",
        "-m",
        "BGR24",
        "-c",
        "NOOP",
        *common,
    ]
    assert console._get_ustreamer_cmd("/dev/video0?format=RGB24swap", sink) == [
        "ustreamer",
        "--device",
        "/dev/video0",
        "-f",
        "5",
        "-m",
        "RGB24",
        "-c",
        "NOOP",
        *common,
        "--format-swap-rgb",
        "1",
    ]
    assert console._get_ustreamer_cmd(
        "/dev/video0?fps=5&format=BGR24&mediadev=/dev/media-csi&mediaentity=tc358743 11-000f", sink
    ) == [
        "ustreamer",
        "--device",
        "/dev/video0",
        "-f",
        "5",
        "-m",
        "BGR24",
        "-c",
        "NOOP",
        *common,
        "--media-device",
        "/dev/media-csi",
        "--media-entity-name",
        "tc358743 11-000f",
    ]
