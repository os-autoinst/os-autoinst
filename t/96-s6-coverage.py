# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, unused-method-argument, unused-lambda-argument, builtin-import-shadowing, magic-value-comparison]

from __future__ import annotations

import base64
import types

import pytest

from os_autoinst import autotest
from os_autoinst.backend.base import Backend
from os_autoinst.backend.consoles import ConsoleBackend
from os_autoinst.backend.errors import LegacyConsoleError, UnknownCommandError
from os_autoinst.console.registry import ConsoleRegistry


class FakeNeedle:
    unregistered = False
    file = "fake.png"
    area = ({"type": "match", "xpos": 0, "ypos": 0, "width": 1, "height": 1, "margin": 0},)

    def get_image(self):
        return object()

    def to_json(self):
        return {"area": [dict(area) for area in self.area]}

    def unregister(self, _reason):
        self.unregistered = True


class FakeImage:
    def search(self, _reference, _roi, _margin):
        return types.SimpleNamespace(similarity=1_000_000, x=7, y=8)


def test_backend_assert_screen_helpers(monkeypatch, tmp_path):
    monkeypatch.setattr(autotest, "isotovideo", None)
    backend = Backend({"CASEDIR": str(tmp_path)})
    monkeypatch.setattr(backend, "cont_vm", lambda: "resumed")
    assert backend.resume_vm() == "resumed"
    assert backend.set_assert_screen_timeout(1) > 0
    needles = [FakeNeedle()]
    monkeypatch.setattr(backend, "last_image", FakeImage())
    backend.assert_screen_needles = needles
    assert backend._search_assert_screen_needles()["found"]["needle"]["area"]
    backend.last_image = None
    assert backend._search_assert_screen_needles() is None
    monkeypatch.setattr("os_autoinst.needle.tags_search", lambda _tag: needles)
    monkeypatch.setattr("os_autoinst.log.fctinfo", lambda *_args: None)
    assert backend.set_tags_to_assert({"mustmatch": "one two"})["tags"] == ["one", "two"]
    assert backend.set_tags_to_assert({"mustmatch": [42]})["tags"] == []
    monkeypatch.setattr("os_autoinst.needle.tags_search", lambda _tag: [needles[0], needles[0]])
    assert backend.set_tags_to_assert({"mustmatch": ["a", "b"]})["tags"] == ["a", "b"]
    backend.assert_screen_deadline = 0
    assert backend.check_asserted_screen() == {"timeout": 1, "failed_screens": []}
    backend.assert_screen_deadline = 10**12
    monkeypatch.setattr(backend, "_search_assert_screen_needles", lambda *_args: None)
    assert backend.check_asserted_screen() is None
    backend.assert_screen_deadline = 0
    monkeypatch.setattr(backend, "_search_assert_screen_needles", lambda *_args: {"found": 1})
    assert backend.check_asserted_screen() == {"found": 1}
    monkeypatch.setattr("os_autoinst.needle.init", lambda: None)
    monkeypatch.setattr("os_autoinst.needle.tags_search", lambda _tag: needles)
    backend.variables["VERSION"] = "1"
    backend.reload_needles()
    assert needles[0].unregistered is True


def test_backend_timeout_reports_the_failed_screen(monkeypatch, tmp_path):
    backend = Backend({"CASEDIR": str(tmp_path)})

    class Image:
        def ppm_data(self):
            return b"ppm-data"

    monkeypatch.setattr(backend, "_search_assert_screen_needles", lambda *_args: None)
    backend.last_image = Image()
    backend.assert_screen_needles = [FakeNeedle()]
    backend.assert_screen_deadline = 0
    response = backend.check_asserted_screen()
    assert response["timeout"] == 1
    screen = response["failed_screens"][0]
    assert screen["image"] == base64.b64encode(b"ppm-data").decode()
    assert screen["candidates"][0]["needle"]["area"]
    assert screen["candidates"][0]["area"] == []
    assert screen["candidates"][0]["error"] > 0.99


def test_backend_handle_command_dispatch(monkeypatch, tmp_path):
    monkeypatch.setattr("os_autoinst.needle.init", lambda: None)
    monkeypatch.setattr("os_autoinst.needle.tags_search", lambda _tag: [])
    backend = Backend({"CASEDIR": str(tmp_path)})
    reply = backend.handle_command({"cmd": "set_tags_to_assert", "arguments": {"mustmatch": "tag", "timeout": 1}})
    assert reply == {"tags": ["tag"]}
    backend.assert_screen_deadline = 10**12
    monkeypatch.setattr(backend, "_search_assert_screen_needles", lambda *_args: None)
    assert backend.handle_command({"cmd": "check_asserted_screen", "arguments": {}}) is None
    with pytest.raises(UnknownCommandError):
        backend.handle_command({"cmd": "no_such_command", "arguments": {}})


def test_backend_select_registers_distribution_console():
    class StubConsole:
        def __init__(self, name, args, **_kwargs):
            self.name = name
            self.args = args

    registry = ConsoleRegistry(
        {}, classes={"tty-console": StubConsole}, env={"OS_AUTOINST_IMPL_CONSOLE_ROOT_CONSOLE": "python"}
    )
    backend = ConsoleBackend()
    backend.console_registry = registry

    def activate(name):
        console = registry.console(name)
        assert isinstance(console, StubConsole)
        assert console.args == {"tty": 3}
        return {"activated": name}

    backend._activate_console = activate
    result = backend.select_console({
        "testapi_console": "root-console",
        "console_class": "tty-console",
        "console_args": {"tty": 3},
    })
    assert result == {"activated": "root-console"}
    assert registry.names() == ["root-console"]


def test_backend_console_selection_error():
    class Failing(ConsoleBackend):
        def _activate_console(self, _name):
            raise RuntimeError("console exploded")

    assert Failing().select_console({"testapi_console": "x"}) == {"error": "console exploded"}

    class LegacyFailing(ConsoleBackend):
        def _activate_console(self, _name):
            raise LegacyConsoleError("legacy console died")

    with pytest.raises(LegacyConsoleError, match="legacy console died"):
        LegacyFailing().select_console({"testapi_console": "x"})


def test_backend_needle_search_edge_paths(monkeypatch):
    monkeypatch.setattr("os_autoinst.needle.init", lambda: None)
    monkeypatch.setattr("os_autoinst.needle.tags_search", lambda _tag: [])

    class Candidate:
        unregistered = False
        file = "candidate.png"
        area = ({"type": "match", "xpos": 0, "ypos": 0, "width": 1, "height": 1, "margin": 0},)

        def __init__(self, area, image):
            self.area = area
            self._image = image

        def get_image(self):
            return self._image

        def to_json(self):
            return {"area": [dict(area) for area in self.area]}

    class NoMatch:
        def search(self, *_args):
            return None

    backend = Backend({})
    backend.last_image = NoMatch()
    backend.assert_screen_needles = [
        type("Unregistered", (Candidate,), {"unregistered": True})(Candidate.area, object()),
        Candidate([{"type": "ocr", "xpos": 0, "ypos": 0, "width": 1, "height": 1, "margin": 0}], object()),
        Candidate([{"type": "match", "xpos": 0, "ypos": 0, "width": 1, "height": 1, "margin": 0}], None),
        Candidate(Candidate.area, object()),
    ]
    assert backend._search_assert_screen_needles() is None
    backend.set_tags_to_assert({"mustmatch": ["tag"], "timeout": 2})
    assert backend.assert_screen_deadline > 0
    backend.reload_needles({"variables": {"VERSION": "2"}})
    assert backend.variables["VERSION"] == "2"
