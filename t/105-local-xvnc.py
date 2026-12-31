# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access, unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-init, no-self-use, unused-lambda-argument, boolean-default-value-positional-argument]
from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

import os_autoinst.backend as backend_package
from os_autoinst.console import local_xvnc as local_module
from os_autoinst.console.local_xvnc import FONTS_DIR_CONTENT, LocalXvnc

if TYPE_CHECKING:
    from pathlib import Path


class FakePeer:
    def __init__(self):
        self.closed = False

    def fileno(self):
        return 7

    def close(self):
        self.closed = True


class FakeListener:
    def __init__(self):
        self.peer = FakePeer()
        self.closed = False
        self.accepted = False

    def accept(self):
        self.accepted = True
        return self.peer, ("127.0.0.1", 1)

    def close(self):
        self.closed = True


class FakeVNC:
    def __init__(self):
        self.check_vnc_stalls = 1


def test_import_order_is_circular_safe():
    assert backend_package.Backend is not None


def test_ssh_command_variants():
    console = LocalXvnc("sut", {})
    assert LocalXvnc.sshCommand is LocalXvnc.ssh_command
    assert console.ssh_command("user", "localhost").endswith("user@localhost; read")
    assert "-p " not in console.ssh_command("user", "localhost")
    assert "-p " not in console.ssh_command("user", "localhost", 22)
    assert "-p 10022 user@localhost; read" in console.ssh_command("user", "localhost", 10022)
    assert console.ssh_command("user", "localhost", 10022, 1).startswith("ssh -X ")
    configured = LocalXvnc(
        "sut",
        {},
        variables={"_SSH_SERVER_ALIVE_COUNT_MAX": 12, "_SSH_SERVER_ALIVE_INTERVAL": 34},
    )
    command = configured.ssh_command("user", "host")
    assert "ServerAliveCountMax=12" in command
    assert "ServerAliveInterval=34" in command


def test_callxterm_starts_with_and_without_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(local_module.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    starts: list[tuple[list[str], dict[str, str]]] = []

    def fake_popen(arguments, env):
        starts.append((arguments, env))
        return SimpleNamespace(pid=123)

    monkeypatch.setattr(local_module.subprocess, "Popen", fake_popen)
    console = LocalXvnc("sut", {})
    console.DISPLAY = ":42"
    assert console.callxterm("true", "window1") == 123
    assert starts[0][0][0] == "/usr/bin/xterm-console"
    assert starts[0][0][1:3] == ["-title", "window1"]
    assert starts[0][1]["DISPLAY"] == ":42"

    monkeypatch.chdir(tmp_path)
    console.args["log"] = 1
    console.callxterm("true", "window1")
    assert starts[1][0][0] == "/usr/bin/xterm-console"
    assert starts[1][0][-1].startswith("script -af ulogs/hardware-console-log.txt -c ")
    assert (tmp_path / "ulogs").is_dir()


def test_callxterm_checks_required_tools(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(local_module.shutil, "which", lambda tool: None)
    with pytest.raises(RuntimeError, match="xterm-console"):
        LocalXvnc("sut", {}).callxterm("true", "window1")

    for missing in ("Xvnc", "icewm", "xterm"):
        monkeypatch.setattr(
            local_module.shutil,
            "which",
            lambda tool, missing=missing: None if tool == missing else f"/usr/bin/{tool}",
        )
        with pytest.raises(RuntimeError, match=missing):
            LocalXvnc("sut", {}).callxterm("true", "window1")


def test_fullscreen_uses_xdotool(monkeypatch: pytest.MonkeyPatch):
    console = LocalXvnc("sut", {})
    console.DISPLAY = ":9"
    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(arguments, check, **kwargs):
        assert check is False
        calls.append((arguments, kwargs["env"]))
        output = "12345\n" if arguments[1] == "search" else ""
        return SimpleNamespace(returncode=7, stdout=output)

    monkeypatch.setenv("OS_AUTOINST_XDOTOOL", "/usr/bin/xdotool")
    monkeypatch.setattr(local_module.subprocess, "run", fake_run)
    assert console.fullscreen({"window_name": "foo"}) == 7
    assert calls[0][0] == ["/usr/bin/xdotool", "search", "--sync", "--onlyvisible", "--name", "foo"]
    assert calls[1][0] == ["/usr/bin/xdotool", "windowsize", "12345", "100%", "100%"]
    assert calls[2][0] == ["/usr/bin/xdotool", "windowmove", "12345", "0", "0"]
    assert calls[0][1]["DISPLAY"] == ":9"

    monkeypatch.delenv("OS_AUTOINST_XDOTOOL")
    monkeypatch.setattr(local_module.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    console.fullscreen({"window_name": "foo"})
    assert calls[-1][0][0] == "/usr/bin/xdotool"

    monkeypatch.setattr(local_module.shutil, "which", lambda _tool: None)
    with pytest.raises(RuntimeError, match="xdotool"):
        console.fullscreen({"window_name": "foo"})


def test_ensure_font_dir_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    missing = tmp_path / "missing"
    LocalXvnc._ensure_font_dir(str(missing))
    assert not (missing / "fonts.dir").exists()

    monkeypatch.setattr(local_module.os, "access", lambda *_args: False)
    LocalXvnc._ensure_font_dir(str(tmp_path))
    assert not (tmp_path / "fonts.dir").exists()
    monkeypatch.setattr(local_module.os, "access", lambda *_args: True)

    LocalXvnc._ensure_font_dir(str(tmp_path))
    assert (tmp_path / "fonts.dir").read_text() == FONTS_DIR_CONTENT

    (tmp_path / "fonts.dir").write_text("already indexed content\n")
    LocalXvnc._ensure_font_dir(str(tmp_path))
    assert (tmp_path / "fonts.dir").read_text() == "already indexed content\n"

    (tmp_path / "fonts.dir").write_text("x")
    LocalXvnc._ensure_font_dir(str(tmp_path))
    assert (tmp_path / "fonts.dir").read_text() == FONTS_DIR_CONTENT


def test_start_xvnc_execs_with_and_without_font_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    listener = FakeListener()
    duplicated: list[tuple[int, int]] = []
    monkeypatch.setattr(local_module.os, "dup2", lambda source, target: duplicated.append((source, target)))
    monkeypatch.setattr(LocalXvnc, "_ensure_font_dir", staticmethod(lambda: None))
    executed: list[list[str]] = []

    def fake_exec(path, arguments):
        executed.append(arguments)
        raise RuntimeError(path)

    monkeypatch.setattr(local_module.os, "execvp", fake_exec)
    monkeypatch.setattr(local_module, "MISC_FONT_DIR", str(tmp_path))
    with pytest.raises(RuntimeError, match="Xvnc"):
        LocalXvnc.start_xvnc(listener, ":1")
    assert duplicated == [(7, 0), (7, 1)]
    assert listener.peer.closed
    assert listener.closed
    assert "-fp" in executed[0]

    listener = FakeListener()
    monkeypatch.setattr(local_module, "MISC_FONT_DIR", str(tmp_path / "missing"))
    with pytest.raises(RuntimeError, match="Xvnc"):
        LocalXvnc.start_xvnc(listener, ":2")
    assert "-fp" not in executed[1]


def test_fork_xvnc_parent_and_child(monkeypatch: pytest.MonkeyPatch):
    console = LocalXvnc("sut", {})
    listener = FakeListener()
    monkeypatch.setattr(local_module.os, "fork", lambda: 123)
    assert console._fork_xvnc(listener, ":1") == 123

    monkeypatch.setattr(local_module.os, "fork", lambda: 0)
    monkeypatch.setattr(console, "start_xvnc", lambda *_args: (_ for _ in ()).throw(RuntimeError("child")))
    with pytest.raises(RuntimeError, match="child"):
        console._fork_xvnc(listener, ":1")

    monkeypatch.setattr(console, "start_xvnc", lambda *_args: None)
    monkeypatch.setattr(local_module.os, "_exit", lambda code: (_ for _ in ()).throw(RuntimeError(str(code))))
    with pytest.raises(RuntimeError, match="1"):
        console._fork_xvnc(listener, ":1")


def test_activate_starts_xvnc_and_icewm(monkeypatch: pytest.MonkeyPatch):
    console = LocalXvnc("sut", {})
    fake_vnc = FakeVNC()
    monkeypatch.setattr(console, "_fork_xvnc", lambda *_args: 321)
    monkeypatch.setattr(console, "connect_remote", lambda _args: fake_vnc)
    starts: list[tuple[list[str], dict[str, str]]] = []

    def fake_popen(arguments, env):
        starts.append((arguments, env))
        return SimpleNamespace(pid=456)

    monkeypatch.setattr(local_module.subprocess, "Popen", fake_popen)
    console.activate()
    assert console.DISPLAY.startswith(":")
    assert fake_vnc.check_vnc_stalls == 0
    assert starts[0][0][0] == "icewm"
    assert starts[0][1]["DISPLAY"] == console.DISPLAY
