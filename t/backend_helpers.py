# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared fakes for the Python backend framework tests."""

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]

import os
from pathlib import Path

from os_autoinst import core, needle
from os_autoinst.backend import base as backend_base
from os_autoinst.backend.base import Backend
from os_autoinst.console.base import Console
from os_autoinst.console.registry import ConsoleRegistry


class FakeImage:
    def __init__(self, similarity=0, ppm=b"PPM"):
        self._similarity = similarity
        self._ppm = ppm
        self.scaled_to = None

    def scale(self, width, height):
        self.scaled_to = (width, height)
        return self

    def similarity(self, other):
        assert isinstance(other, FakeImage)
        return self._similarity

    def ppm_data(self):
        return self._ppm


class FakeConsole(Console):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.selected = 0
        self.disabled = 0
        self.serial = False
        self.screen_value = FakeScreen()

    def activate(self):
        return None

    def screen(self):
        return self.screen_value

    def disable(self):
        self.disabled += 1

    def is_serial_terminal(self):
        return self.serial


class FakeScreen:
    def __init__(self):
        self.calls = []

    def current_screen(self):
        return None

    def request_screen_update(self, args):
        self.calls.append(("request_screen_update", args))

    def send_key(self, args):
        self.calls.append(("send_key", args))

    def hold_key(self, args):
        self.calls.append(("hold_key", args))

    def release_key(self, args):
        self.calls.append(("release_key", args))

    def type_string(self, args):
        self.calls.append(("type_string", args))

    def mouse_set(self, args):
        self.calls.append(("mouse_set", args))

    def mouse_hide(self, args):
        self.calls.append(("mouse_hide", args))

    def mouse_button(self, args):
        self.calls.append(("mouse_button", args))

    def get_last_mouse_set(self, args):
        self.calls.append(("get_last_mouse_set", args))

    def read_until(self, regexp, timeout, **kwargs):
        self.calls.append(("read_until", regexp, timeout, kwargs))
        return {"matched": 1, "string": "serial"}


class _FailingConsole(FakeConsole):
    def activate(self):
        raise RuntimeError("cannot activate")


class _TestBackend(Backend):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.events = []

    def echo(self, args):
        return args

    def postpone(self, args):
        return {"postponed": 1}

    def finish(self, args):
        os.close(self.cmdpipe)
        self.cmdpipe = None
        return args

    def do_start_vm(self):
        self.events.append("start")

    def do_stop_vm(self):
        self.events.append("stop")


def make_backend(monkeypatch, env=None, variables=None):
    monkeypatch.setattr(backend_base, "_CURRENT", None)
    return _TestBackend(variables or {}, registry=ConsoleRegistry({}, env=env or {}))


def match_needle(monkeypatch, needles_dir: Path, needle_json: Path, screenshot: Path):
    needle.set_needles_dir(needles_dir)
    needle.reset_image_cache()
    needle.needles.clear()
    needle.tags.clear()
    loaded = needle.Needle(needle_json)
    assert loaded is not None
    backend = make_backend(monkeypatch, variables={"XRES": 1024, "YRES": 768})
    backend.last_image = core.Image.read(screenshot)
    backend.set_tags_to_assert({"mustmatch": loaded.tags[0], "timeout": 30})
    backend.assert_screen_deadline = 1030.0
    monkeypatch.setattr("os_autoinst.backend.base.time.time", lambda: 1000.0)
    response = backend.check_asserted_screen()
    if not isinstance(response, dict):
        return None
    found = response.get("found")
    return found if isinstance(found, dict) else None
