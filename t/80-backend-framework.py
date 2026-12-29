# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import json
import os
import signal
import socket
import types

import pytest
from backend_helpers import FakeConsole, make_backend

from os_autoinst import ipc
from os_autoinst.backend import base as backend_base
from os_autoinst.backend import consoles as backend_consoles
from os_autoinst.backend.base import Backend, NamedSelect
from os_autoinst.backend.errors import (
    ERR_UNKNOWN_COMMAND,
    BackendError,
    BackendNotImplementedError,
    UnknownCommandError,
)
from os_autoinst.backend.pvm_hmc import PvmHmcBackend
from os_autoinst.backend.spvm import SpvmBackend
from os_autoinst.console.registry import register_console


def test_dispatch_and_errors(monkeypatch):
    backend = make_backend(monkeypatch)
    assert backend.handle_command({"cmd": "echo", "arguments": {"value": 1}}) == {"value": 1}
    with pytest.raises(UnknownCommandError, match=ERR_UNKNOWN_COMMAND.format(name="missing")):
        backend.handle_command({"cmd": "missing"})
    with pytest.raises(UnknownCommandError):
        backend.handle_command({"arguments": {}})
    with pytest.raises(BackendError, match="no command"):
        backend._handle_cmd({})
    assert backend.can_handle({}) is False
    assert backend.is_shutdown({}) == -1
    assert backend.cpu_stat() == []
    assert backend.get_wait_still_screen_on_here_doc_input({}) == 0
    with pytest.raises(BackendNotImplementedError, match="power"):
        backend.power({})
    backend.freeze_vm()
    backend.cont_vm()
    backend.retry_assert_screen({})


def test_backend_variables_reach_the_default_console_registry(monkeypatch):
    monkeypatch.setenv("OS_AUTOINST_IMPL_CONSOLE_VIRT", "python")
    register_console("consoles::variables", FakeConsole)
    backend = Backend({"VIRSH_VMM_FAMILY": "hyperv"})
    backend.console_registry.add_console("virt", {}, "consoles::variables")
    assert backend.console_registry.console("virt").console_hotkey == "alt-f"


def test_backend_dispatches_spvm_by_backend_variable():
    backend = Backend({"BACKEND": "spvm", "WORKER_HOSTNAME": "worker.example"})
    assert isinstance(backend, SpvmBackend)


def test_backend_dispatches_pvm_hmc_by_backend_variable():
    backend = Backend({"BACKEND": "pvm_hmc", "HMC_MACHINE_NAME": "machine"})
    assert isinstance(backend, PvmHmcBackend)


def test_backend_rejects_an_unknown_backend_name():
    with pytest.raises(BackendError, match=r"Can't locate backend/missing\.pm in @INC"):
        Backend({"BACKEND": "missing"})


def test_backend_propagates_a_missing_backend_dependency(monkeypatch):
    def missing_import(_name):
        raise ModuleNotFoundError("No module named 'paramiko'", name="paramiko")

    monkeypatch.setattr(backend_base.importlib, "import_module", missing_import)
    with pytest.raises(ModuleNotFoundError, match="paramiko"):
        Backend({"BACKEND": "spvm"})


def test_backend_rejects_a_module_without_the_backend_class(monkeypatch):
    monkeypatch.setattr(backend_base.importlib, "import_module", lambda _name: types.SimpleNamespace())
    with pytest.raises(BackendError, match=r"Can't locate backend/spvm\.pm in @INC"):
        Backend({"BACKEND": "spvm"})


def test_run_dispatches_over_socketpair(monkeypatch, tmp_path):
    backend = make_backend(monkeypatch)
    reloaded = []

    def record_reload(args):
        reloaded.append(args)

    monkeypatch.setattr(backend, "reload_needles", record_reload)
    backend.variables["CASEDIR"] = str(tmp_path)
    cmd_parent, cmd_child = socket.socketpair()
    rsp_parent, rsp_child = socket.socketpair()
    cmd_parent.sendall(
        ipc.encode_message({"cmd": "echo", "arguments": {"a": 1}, "json_cmd_token": "t1"}).encode() + b"\n"
    )
    cmd_parent.sendall(ipc.encode_message({"cmd": "finish", "json_cmd_token": "t2"}).encode() + b"\n")
    previous_handler = signal.getsignal(signal.SIGTERM)
    try:
        backend.run(cmd_child, rsp_child)
        first = ipc.read_json(rsp_parent, "t1")
        second = ipc.read_json(rsp_parent, "t2")
        assert first == {"rsp": {"a": 1}, "json_cmd_token": "t1"}
        assert second == {"rsp": 0, "json_cmd_token": "t2"}
        assert reloaded == [{}]
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        monkeypatch.setattr(backend_base, "_CURRENT", None)
        ipc.set_interleaved_command_handler(None)
        for sock in (cmd_parent, cmd_child, rsp_parent, rsp_child):
            sock.close()


def test_run_without_casedir_skips_needle_reload(monkeypatch):
    backend = make_backend(monkeypatch)
    reloaded = []

    def record_reload(args):
        reloaded.append(args)

    monkeypatch.setattr(backend, "reload_needles", record_reload)
    cmd_parent, cmd_child = socket.socketpair()
    rsp_parent, rsp_child = socket.socketpair()
    cmd_parent.sendall(ipc.encode_message({"cmd": "finish", "json_cmd_token": "t1"}).encode() + b"\n")
    previous_handler = signal.getsignal(signal.SIGTERM)
    try:
        backend.run(cmd_child, rsp_child)
        assert ipc.read_json(rsp_parent, "t1") == {"rsp": 0, "json_cmd_token": "t1"}
        assert reloaded == []
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        monkeypatch.setattr(backend_base, "_CURRENT", None)
        ipc.set_interleaved_command_handler(None)
        for sock in (cmd_parent, cmd_child, rsp_parent, rsp_child):
            sock.close()


def test_run_rejects_second_backend(monkeypatch):
    backend = make_backend(monkeypatch)
    monkeypatch.setattr(backend_base, "_CURRENT", object())
    with pytest.raises(BackendError, match="only one"):
        backend.run(0, 1)


def test_handle_cmd_response_paths(monkeypatch):
    backend = make_backend(monkeypatch)
    rsp_parent, rsp_child = socket.socketpair()
    backend.rsppipe = os.dup(rsp_child.fileno())
    backend._handle_cmd({"cmd": "echo", "arguments": [], "json_cmd_token": "token"})
    assert ipc.read_json(rsp_parent, "token") == {"rsp": [], "json_cmd_token": "token"}
    backend._handle_cmd({"cmd": "postpone", "json_cmd_token": "later"})
    assert backend._postponed_cmd_token == "later"
    backend.rsppipe = None
    backend._handle_cmd({"cmd": "echo", "arguments": None})
    os.close(backend.rsppipe) if backend.rsppipe is not None else None
    rsp_parent.close()
    rsp_child.close()


def test_select_sets():
    read_set = NamedSelect()
    write_set = NamedSelect()
    reader = os.open("/dev/null", os.O_RDONLY)
    read_set.add(reader, "reader")
    write_set.add(reader, "writer")
    assert read_set.select() == [reader]
    assert read_set.get_name(reader) == "reader"
    assert write_set.get_name(reader) == "writer"
    read_set.remove(reader)
    assert read_set.select() == []
    assert read_set.get_name(reader) is None
    os.close(reader)


def test_die_handler_and_signal(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = make_backend(monkeypatch)
    backend.started = True
    (tmp_path / "backend.run").write_text("{}", encoding="utf-8")
    cmd_parent, cmd_child = socket.socketpair()
    rsp_parent, rsp_child = socket.socketpair()
    backend.cmdpipe = os.dup(cmd_child.fileno())
    backend.rsppipe = os.dup(rsp_child.fileno())

    def fake_exit(code):
        raise SystemExit(code)

    monkeypatch.setattr(backend_base.os, "_exit", fake_exit)
    with pytest.raises(SystemExit):
        backend.die_handler("backend exploded\n")
    assert backend.events == ["stop"]
    assert not (tmp_path / "backend.run").exists()
    assert json.loads((tmp_path / "autoinst-status.json").read_text().splitlines()[0]) == {
        "component": "backend",
        "msg": "backend exploded",
    }
    for sock in (cmd_parent, cmd_child, rsp_parent, rsp_child):
        sock.close()

    stopped = []
    monkeypatch.setattr(backend, "stop_vm", lambda *_args: stopped.append(True))
    backend.backend_signalhandler(signal.SIGTERM)
    assert stopped == [True]


def test_stop_vm_without_start(monkeypatch):
    backend = make_backend(monkeypatch)
    exited = []
    monkeypatch.setattr(backend, "close_pipes", lambda *_args, **_kwargs: exited.append(True))
    backend.stop_vm()
    assert exited == [True]


def test_truncate_and_close_pipes(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = make_backend(monkeypatch)
    (tmp_path / "serial0").write_text("data", encoding="utf-8")
    backend.truncate_serial_file()
    assert not (tmp_path / "serial0").read_text()
    monkeypatch.setattr(backend, "close_pipes", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(backend, "start_encoder", lambda: None)
    backend.start_vm()
    assert backend.started is True


def test_clear_serial_buffer_command_accepts_missing_arguments(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = make_backend(monkeypatch)
    (tmp_path / "serial0").write_text("buffered", encoding="utf-8")
    assert backend.handle_command({"cmd": "clear_serial_buffer"}) == 8


def test_abstract_methods_raise(monkeypatch):
    backend = Backend({})
    for name in (
        "insert_cd",
        "eject_cd",
        "disconnect_usb",
        "do_start_vm",
        "do_stop_vm",
        "stop",
        "cont",
        "do_extract_assets",
        "switch_network",
        "save_memory_dump",
        "save_storage",
    ):
        arguments = () if name in {"do_start_vm", "do_stop_vm", "stop", "cont"} else ({},)
        with pytest.raises(BackendNotImplementedError):
            getattr(backend, name)(*arguments)


def test_die_handler_without_exit(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = make_backend(monkeypatch)
    called = []
    monkeypatch.setattr(backend, "stop_vm", lambda: called.append("stop"))
    monkeypatch.setattr(backend, "close_pipes", lambda: called.append("close"))
    backend.die_handler("fatal")
    assert called == ["stop", "close"]


def test_close_pipes_paths(monkeypatch):
    backend = make_backend(monkeypatch)
    backend.cmdpipe = None
    backend.rsppipe = None
    backend.close_pipes()
    backend.cmdpipe = 1
    monkeypatch.setattr(backend_base.os, "close", lambda _fd: (_ for _ in ()).throw(OSError("bad")))
    with pytest.raises(BackendError, match="close"):
        backend.close_pipes()
    backend.cmdpipe = None
    rsp_parent, rsp_child = socket.socketpair()
    backend.rsppipe = os.dup(rsp_child.fileno())
    with pytest.raises(BackendError, match="close"):
        backend.close_pipes()
    rsp_parent.close()
    rsp_child.close()


def test_matched_area_copies_click_point(monkeypatch):
    backend = make_backend(monkeypatch)
    area = {"width": 10, "height": 20, "click_point": {"xpos": 3, "ypos": 4}}
    matched = backend._matched_area(None, area)
    assert matched["click_point"] == area["click_point"]
    assert matched["result"] == "fail"


def test_select_set_remove_handles_matching_descriptor_and_broken_handle():
    class Handle:
        def __init__(self, fd):
            self._fd = fd

        def fileno(self):
            return self._fd

    class BrokenHandle:
        def fileno(self):
            raise ValueError("closed handle")

    read_set = NamedSelect()
    reader = os.open("/dev/null", os.O_RDONLY)
    try:
        read_set.add(Handle(reader), "reader")
        read_set.remove(Handle(reader))
        assert read_set.select() == []
        read_set.remove(BrokenHandle())
        assert read_set.select() == []
    finally:
        os.close(reader)


def test_keyword_parameters_handles_uninspectable_callable():
    assert backend_consoles._keyword_parameters(type) == (frozenset(), False)


def test_split_perl_arguments_leaves_unmatched_pairs_positional():
    assert backend_consoles._split_perl_arguments(["result", "fail"], frozenset({"timeout"})) == (
        ["result", "fail"],
        {},
    )


def test_proxy_console_call_reports_unknown_console(monkeypatch):
    backend = make_backend(monkeypatch)
    result = backend.proxy_console_call({"console": "missing", "function": "missing", "args": []})
    assert "exception" in result
