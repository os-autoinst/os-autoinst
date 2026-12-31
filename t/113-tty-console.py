# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
from os_autoinst.console.tty_console import TtyConsole


class FakeScreen:
    def __init__(self):
        self.keys = []

    def send_key(self, args):
        self.keys.append(args)


class FakeBackend:
    def __init__(self, screen):
        self.screen = screen
        self.names = []

    def console(self, name):
        self.names.append(name)
        return self.screen


def test_tty_console_selects_configured_tty():
    screen = FakeScreen()
    backend = FakeBackend(screen)
    console = TtyConsole("root-console", {"tty": 2}, backend=backend, variables={})

    assert console.screen() is screen
    console.trigger_select()

    assert backend.names == ["sut", "sut"]
    assert screen.keys == [{"key": "ctrl-alt-f2"}]


def test_tty_console_without_tty_sends_no_key():
    screen = FakeScreen()
    console = TtyConsole("root-console", {}, backend=FakeBackend(screen), variables={})

    console.trigger_select()

    assert screen.keys == [{"key": None}]
