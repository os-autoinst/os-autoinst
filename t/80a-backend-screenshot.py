# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import os
import socket
import time

from backend_helpers import FakeImage, make_backend

from os_autoinst import ipc
from os_autoinst.backend.base import Backend


def test_screenshot_bucket(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = make_backend(monkeypatch)
    backend.screenshot_interval = 0
    first = FakeImage(similarity=0)
    backend.enqueue_screenshot(first)
    assert first.scaled_to == (1024, 768)
    assert backend.last_image is first
    assert backend.video_frame_data == [b"E 3\n", b"PPM"]
    assert backend.video_frame_number == 1

    backend.vtt_caption_file = (tmp_path / "time.vtt").open("w", encoding="utf-8")
    external_read, external_write = os.pipe()
    backend.external_video_encoder_cmd_pipe = external_write
    first._similarity = 10_000
    second = FakeImage(similarity=10_000)
    backend.last_image_data = None
    backend.enqueue_screenshot(second)
    assert backend.last_image is first
    assert backend.video_frame_data[-1] == b"R\n"
    assert backend.external_video_encoder_image_data == []
    assert backend.vtt_caption_file.tell() > 0

    first._similarity = 0
    third = FakeImage(similarity=0, ppm=b"NEW")
    backend.enqueue_screenshot(third)
    assert backend.external_video_encoder_image_data == [b"NEW"]
    assert third.scaled_to == (1024, 768)
    backend.vtt_caption_file.close()
    backend.vtt_caption_file = None
    os.close(external_read)
    os.close(external_write)

    backend.encoder_pipe = os.open("/dev/null", os.O_WRONLY)
    backend.external_video_encoder_cmd_pipe = None
    backend.variables["NO_DEBUG_IO"] = True
    backend.enqueue_screenshot(FakeImage(similarity=0, ppm=b"ENC"))
    assert backend.select_read.get_name(backend.encoder_pipe) == "baseclass::encoder_pipe"
    os.close(backend.encoder_pipe)
    backend.encoder_pipe = None


def test_screenshot_bucket_keeps_minimum(monkeypatch):
    backend = make_backend(monkeypatch)
    backend.last_image = FakeImage(similarity=60)
    backend.enqueue_screenshot(FakeImage(similarity=60))
    assert backend.min_image_similarity == 60
    assert backend.min_video_similarity == 60


def test_format_vtt_timestamp(monkeypatch):
    backend = make_backend(monkeypatch)
    backend.video_frame_number = 0
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    assert backend.format_vtt_timestamp(1_543_917_024.24_791) == (
        "\n0\n00:00:00.000 --> 00:00:00.041\n[2018-12-04T09:50:24.247]\n"
    )


def test_screen_change_and_still(monkeypatch):
    backend = make_backend(monkeypatch)
    rsp_parent, rsp_child = socket.socketpair()
    backend.rsppipe = os.dup(rsp_child.fileno())
    backend._postponed_cmd_token = "token"
    backend.last_image = FakeImage(similarity=10_000)
    backend.reference_screenshot = FakeImage(similarity=10_000)
    assert backend.similiarity_to_reference(None) == {"sim": 10_000}
    backend.reference_screenshot = None
    assert backend.similiarity_to_reference(None) == {"sim": 10_000}
    backend.reference_screenshot = FakeImage(similarity=10_000)

    backend._wait_screen_change = {"starttime": 20, "timeout": 10, "similarity_level": 10_000}
    assert backend._check_for_screen_change(25) is None
    assert backend._wait_screen_change is not None
    backend.last_image = FakeImage(similarity=10_000)
    assert backend._check_for_screen_change(31) is True
    assert backend._wait_screen_change is None
    assert ipc.read_json(rsp_parent, "token")["rsp"]["timed_out"] is True

    assert backend.wait_screen_change({"similarity_level": 10, "timeout": 4}) == {"postponed": 1}
    backend._wait_screen_change["starttime"] = 20
    backend.last_image = FakeImage(similarity=0)
    backend.reference_screenshot = FakeImage(similarity=0)
    assert backend._check_for_screen_change(21) is True
    ipc.read_json(rsp_parent, "token")

    backend._wait_screen_change = {"starttime": 20, "timeout": 10, "similarity_level": 10}
    backend.rsppipe = None
    assert backend._check_for_screen_change(31) is None
    backend.rsppipe = os.dup(rsp_child.fileno())

    backend.last_image = FakeImage(similarity=50)
    backend.reference_screenshot = FakeImage(similarity=50)
    backend._wait_still_screen = {
        "starttime": 10,
        "lastchangetime": 10,
        "timeout": 100,
        "stilltime": 10,
        "similarity_level": 50,
    }
    assert backend._check_for_still_screen(11) is None
    backend._wait_still_screen["starttime"] = 10
    backend._wait_still_screen["lastchangetime"] = 10
    assert backend._check_for_still_screen(21) is True
    ipc.read_json(rsp_parent, "token")

    backend.last_image = FakeImage(similarity=0)
    backend.reference_screenshot = FakeImage(similarity=100)
    backend._wait_still_screen = {
        "starttime": 10,
        "lastchangetime": 10,
        "timeout": 5,
        "stilltime": 10,
        "similarity_level": 50,
    }
    assert backend._check_for_still_screen(16) is True
    assert backend._wait_still_screen is None
    ipc.read_json(rsp_parent, "token")

    backend._wait_still_screen = {
        "starttime": 10,
        "lastchangetime": 10,
        "timeout": 5,
        "stilltime": 10,
        "similarity_level": 50,
    }
    assert backend._check_for_still_screen(21) is True
    ipc.read_json(rsp_parent, "token")
    assert backend.wait_still_screen({"similarity_level": 50, "timeout": 5, "stilltime": 5}) == {"postponed": 1}
    assert backend._wait_still_screen["lastchangetime"] == backend._wait_still_screen["starttime"]
    os.close(backend.rsppipe)
    backend.rsppipe = None
    rsp_parent.close()
    rsp_child.close()


def test_screen_change_detects_a_delayed_frame_and_times_out_on_identical_content(monkeypatch):
    backend = make_backend(monkeypatch)
    rsp_parent, rsp_child = socket.socketpair()
    backend.rsppipe = os.dup(rsp_child.fileno())
    backend._postponed_cmd_token = "token"
    reference = FakeImage(similarity=100)
    backend.last_image = reference
    backend.set_reference_screenshot({})
    backend._wait_screen_change = {"starttime": 10, "timeout": 10, "similarity_level": 50}

    assert backend._check_for_screen_change(11) is None

    reference._similarity = 33
    backend.enqueue_screenshot(FakeImage(similarity=33))
    assert backend.last_image is not reference
    assert backend._check_for_screen_change(12) is True
    response = ipc.read_json(rsp_parent, "token")
    assert response["rsp"]["timed_out"] is False
    assert response["rsp"]["sim"] == 33

    backend.last_image = reference
    backend.reference_screenshot = reference
    reference._similarity = 100
    backend._wait_screen_change = {"starttime": 10, "timeout": 10, "similarity_level": 50}
    assert backend._check_for_screen_change(11) is None
    assert backend._check_for_screen_change(21) is True
    response = ipc.read_json(rsp_parent, "token")
    assert response["rsp"]["timed_out"] is True
    os.close(backend.rsppipe)
    backend.rsppipe = None
    rsp_parent.close()
    rsp_child.close()


def test_still_screen_change(monkeypatch):
    backend = make_backend(monkeypatch)
    backend.last_image = FakeImage(similarity=0)
    backend.reference_screenshot = FakeImage(similarity=0)
    backend._wait_still_screen = {
        "starttime": 10,
        "lastchangetime": 10,
        "timeout": 100,
        "stilltime": 20,
        "similarity_level": 50,
    }
    changed = []

    def record_reference(args):
        changed.append(args)

    monkeypatch.setattr(backend, "set_reference_screenshot", record_reference)
    assert backend._check_for_still_screen(15) is None
    assert backend._wait_still_screen["lastchangetime"] == 15
    assert changed == [{}]


def test_screenshot_r_frame_with_previous_data(monkeypatch):
    backend = make_backend(monkeypatch)
    backend.last_image = FakeImage(similarity=100)
    backend.last_image_data = b"previous"
    read_fd, write_fd = os.pipe()
    backend.external_video_encoder_cmd_pipe = write_fd
    backend.enqueue_screenshot(FakeImage(similarity=100))
    assert backend.external_video_encoder_image_data == [b"previous"]
    os.close(read_fd)
    os.close(write_fd)
    backend.external_video_encoder_cmd_pipe = None


def test_check_select_rate():
    buckets = {}
    for _ in range(3):
        assert Backend.check_select_rate(buckets, 5, 3, 42, 0) is False
    assert Backend.check_select_rate(buckets, 5, 3, 42, 6) is True

    buckets = {}
    for _ in range(3):
        Backend.check_select_rate(buckets, 5, 3, 42, 0)
    for _ in range(2):
        Backend.check_select_rate(buckets, 5, 3, 43, 0)
    assert Backend.check_select_rate(buckets, 5, 3, 42, 6) is False
    assert buckets["BUCKET"] == {42: 1}
