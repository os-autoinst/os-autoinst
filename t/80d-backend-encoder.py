# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access]

from __future__ import annotations

import types

import backend_helpers
import pytest

from os_autoinst.backend import base as backend_base
from os_autoinst.backend import encoder as backend_encoder
from os_autoinst.backend.errors import BackendError


def test_invoke_video_encoder_starts_process_and_tracks_pipe(monkeypatch):
    backend = backend_helpers.make_backend(
        monkeypatch, variables={"XRES": "10", "YRES": "10", "VIDEO_ENCODER_BLOCKING_PIPE": "1"}
    )
    calls = []

    def fake_popen(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return types.SimpleNamespace(pid=4242)

    monkeypatch.setattr(backend_encoder.subprocess, "Popen", fake_popen)
    backend._invoke_video_encoder("encoder_pipe", "built-in video encoder", ["videoencoder", "out.ogv"])
    assert calls[0][0] == ["videoencoder", "out.ogv"]
    assert backend.encoder_pipe == backend.video_encoders[4242]["pipe"]
    assert backend.video_encoders[4242]["name"] == "built-in video encoder"
    assert backend.video_encoders[4242]["cmd"] == "videoencoder out.ogv"
    assert backend.video_encoders[4242]["process"].pid == 4242
    assert backend_base.os.get_blocking(backend.encoder_pipe) is True
    backend_base.os.close(backend.encoder_pipe)
    backend.encoder_pipe = None

    plain = backend_helpers.make_backend(monkeypatch)
    monkeypatch.setattr(backend_encoder.subprocess, "Popen", lambda *_args, **_kwargs: types.SimpleNamespace(pid=4343))
    plain._invoke_video_encoder("encoder_pipe", "built-in video encoder", ["videoencoder"])
    assert backend_base.os.get_blocking(plain.encoder_pipe) is True
    backend_base.os.close(plain.encoder_pipe)
    plain.encoder_pipe = None


def test_invoke_video_encoder_warns_when_pipe_size_cannot_increase(monkeypatch):
    backend = backend_helpers.make_backend(
        monkeypatch, variables={"XRES": "1024", "YRES": "768", "VIDEO_ENCODER_BLOCKING_PIPE": "0"}
    )
    warnings = []
    monkeypatch.setattr(backend_encoder.subprocess, "Popen", lambda *_args, **_kwargs: types.SimpleNamespace(pid=99))
    monkeypatch.setattr(backend_encoder.fcntl, "fcntl", lambda *_args: (_ for _ in ()).throw(OSError("denied")))
    monkeypatch.setattr(backend_encoder.log, "fctwarn", warnings.append)
    backend._invoke_video_encoder("external_video_encoder_cmd_pipe", "external video encoder", ["ffmpeg"])
    assert warnings
    assert "Can't increase video encoder pipe size" in warnings[0]
    assert backend_base.os.get_blocking(backend.external_video_encoder_cmd_pipe) is False
    backend_base.os.close(backend.external_video_encoder_cmd_pipe)
    backend.external_video_encoder_cmd_pipe = None


def test_ffmpeg_banner_requires_available_binary(monkeypatch):
    monkeypatch.setattr(backend_encoder.shutil, "which", lambda _name: None)
    assert not backend_encoder.EncoderMixin._ffmpeg_banner()
    monkeypatch.setattr(backend_encoder.shutil, "which", lambda _name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(
        backend_encoder.subprocess,
        "run",
        lambda *_args, **_kwargs: types.SimpleNamespace(stdout="ffmpeg version 7"),
    )
    assert backend_encoder.EncoderMixin._ffmpeg_banner() == "ffmpeg version 7"


@pytest.mark.parametrize(
    ("banner", "expected_fragment"),
    [
        ("ffmpeg version 7 --enable-libsvtav1", "-c:v libsvtav1"),
        ("ffmpeg version 4.4 --enable-libsvtav1 --enable-libvpx", "-c:v libvpx-vp9"),
        ("ffmpeg version 7 --enable-libvpx", "-c:v libvpx-vp9"),
        ("ffmpeg version 7", None),
    ],
)
def test_auto_detect_external_video_encoder(monkeypatch, banner, expected_fragment):
    backend = backend_helpers.make_backend(monkeypatch)
    monkeypatch.setattr(backend_base.Backend, "_ffmpeg_banner", staticmethod(lambda: banner))
    detected = backend._auto_detect_external_video_encoder()
    if expected_fragment is None:
        assert detected is None
    else:
        assert expected_fragment in detected


def test_start_external_video_encoder_configuration(monkeypatch):
    backend = backend_helpers.make_backend(
        monkeypatch,
        variables={
            "EXTERNAL_VIDEO_ENCODER_CMD": "ffmpeg -i in %OUTPUT_FILE_NAME%",
            "EXTERNAL_VIDEO_ENCODER_OUTPUT_FILE_EXTENSION": "mkv",
        },
    )
    calls = []
    monkeypatch.setattr(backend, "_invoke_video_encoder", lambda *args: calls.append(args))
    assert backend._start_external_video_encoder_if_configured() is True
    assert calls[-1][0] == "external_video_encoder_cmd_pipe"
    assert calls[-1][2][-1] == "video.mkv"

    backend.variables = {"EXTERNAL_VIDEO_ENCODER_CMD": "ffmpeg -i in"}
    assert backend._start_external_video_encoder_if_configured() is True
    assert calls[-1][2][-1] == "video.webm"
    assert calls[-1][2][-2] == "in"

    backend.variables = {"NOVIDEO": "1"}
    assert backend._start_external_video_encoder_if_configured() is False

    backend.variables = {}
    monkeypatch.setattr(backend, "_auto_detect_external_video_encoder", lambda: None)
    assert backend._start_external_video_encoder_if_configured() is False

    monkeypatch.setattr(backend, "_auto_detect_external_video_encoder", lambda: "ffmpeg -i in")
    assert backend._start_external_video_encoder_if_configured() is True
    assert calls[-1][2][-1] == "video.webm"


@pytest.mark.parametrize(
    ("variables", "expected_no_video"),
    [
        ({"NOVIDEO": "1"}, True),
        ({"EXTERNAL_VIDEO_ENCODER_ADDITIONALLY": "0"}, True),
        ({"EXTERNAL_VIDEO_ENCODER_ADDITIONALLY": "1"}, False),
    ],
)
def test_start_encoder_builds_commands_and_caption_file(monkeypatch, tmp_path, variables, expected_no_video):
    monkeypatch.chdir(tmp_path)
    backend = backend_helpers.make_backend(monkeypatch, variables=variables)
    calls = []
    monkeypatch.setattr(
        backend, "_start_external_video_encoder_if_configured", lambda: bool(variables) and "NOVIDEO" not in variables
    )
    monkeypatch.setattr(backend, "_invoke_video_encoder", lambda *args: calls.append(args))
    backend.start_encoder()
    assert calls[-1][0] == "encoder_pipe"
    assert ("-n" in calls[-1][2][5:]) is expected_no_video
    assert calls[-1][2][:2] == ["nice", "-n"]
    assert calls[-1][2][3] == str(backend_encoder.REPO_ROOT / "videoencoder")
    assert calls[-1][2][4] == f"{tmp_path}/video.ogv"
    backend._close_vtt_caption_file()
    assert backend.vtt_caption_file is None
    assert (tmp_path / "video_time.vtt").read_text(encoding="utf-8") == "WEBVTT\n"


def test_start_encoder_without_external_encoder_does_not_force_no_video(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = backend_helpers.make_backend(monkeypatch)
    calls = []
    monkeypatch.setattr(backend, "_start_external_video_encoder_if_configured", lambda: False)
    monkeypatch.setattr(backend, "_invoke_video_encoder", lambda *args: calls.append(args))
    backend.start_encoder()
    assert "-n" not in calls[0][2][5:]
    backend._close_vtt_caption_file()


def test_encoder_buffer_selection_and_drain(monkeypatch):
    backend = backend_helpers.make_backend(monkeypatch)
    backend.encoder_pipe = 11
    backend.external_video_encoder_cmd_pipe = 22
    backend.video_frame_data = [b"internal"]
    backend.external_video_encoder_image_data = [b"external"]
    assert backend._encoder_buffer_for({"pipe": 11}) == ([b"internal"], "Encoder")
    assert backend._encoder_buffer_for({"pipe": 22}) == ([b"external"], "External encoder")
    assert backend._encoder_buffer_for({"pipe": 33, "name": "other", "frames": [b"x"]}) == ([b"x"], "other")
    assert backend._encoder_buffer_for({"pipe": 44, "name": "empty"}) == ([], "empty")

    written = []
    monkeypatch.setattr(
        backend,
        "_write_buffered_data_to_file_handle",
        lambda label, buffers, pipe: written.append((label, list(buffers), pipe)) or buffers.clear(),
    )
    handles = {11: (backend.video_frame_data, "Encoder")}
    monkeypatch.setattr(backend_encoder.select_module, "select", lambda *_args: ([], [11], []))
    backend._drain_encoder_handles(handles, backend_encoder.time.time() + 5)
    assert written == [("Encoder", [b"internal"], 11)]
    assert handles == {}

    messages = []
    monkeypatch.setattr(backend_encoder.log, "diag", messages.append)
    monkeypatch.setattr(backend_encoder.select_module, "select", lambda *_args: ([], [], []))
    backend._drain_encoder_handles(
        {22: (backend.external_video_encoder_image_data, "External encoder")}, backend_encoder.time.time() + 5
    )
    assert messages
    assert "timeout exceeded" in messages[-1]

    backend.video_frame_data = []
    backend.external_video_encoder_image_data = []
    backend.video_encoders = {1: {"name": "empty", "pipe": 55, "frames": []}}
    backend._drain_encoder_buffers(backend.video_encoders)

    backend.video_frame_data = [b"pending"]
    backend.video_encoders = {1: {"name": "pending", "pipe": 11, "frames": []}}
    monkeypatch.setattr(backend, "_drain_encoder_handles", lambda *_args: (_ for _ in ()).throw(BackendError("boom")))
    backend._drain_encoder_buffers(backend.video_encoders)
    assert "Unable to pass remaining frames to video encoder: boom" in messages[-1]


def test_stop_video_encoder_closes_caption_file(monkeypatch, tmp_path):
    backend = backend_helpers.make_backend(monkeypatch)
    caption = tmp_path / "video_time.vtt"
    backend.vtt_caption_file = caption.open("w", encoding="utf-8")
    backend.vtt_caption_file.write("WEBVTT\n")
    backend._stop_video_encoder()
    assert backend.vtt_caption_file is None
    assert caption.read_text(encoding="utf-8") == "WEBVTT\n"


def test_drain_encoder_handles_keeps_pending_buffer_until_timeout(monkeypatch):
    backend = backend_helpers.make_backend(monkeypatch)
    messages = []
    monkeypatch.setattr(backend_encoder.log, "diag", messages.append)
    monkeypatch.setattr(backend, "_write_buffered_data_to_file_handle", lambda *_args: None)
    selects = iter([([], [11], []), ([], [], [])])
    monkeypatch.setattr(backend_encoder.select_module, "select", lambda *_args: next(selects))
    backend._drain_encoder_handles({11: ([b"pending"], "Encoder")}, backend_encoder.time.time() + 5)
    assert messages == ["Unable to pass remaining frames to video encoder: timeout exceeded"]
