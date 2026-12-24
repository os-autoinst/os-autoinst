# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

"""Prove the backend forwarders cover what os-autoinst-distri-opensuse imports."""

from __future__ import annotations

import socket
import textwrap
import threading
from typing import TYPE_CHECKING

import pytest

from os_autoinst import autotest, ipc, perl_forwarders, perl_host, testapi_console
from os_autoinst.backend import perl_compat, svirt
from os_autoinst.backend.consoles import ConsoleBackend
from os_autoinst.console.base import Console
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.isotovideo import command_handler

if TYPE_CHECKING:
    from pathlib import Path

DISTRI_IMPORTS = {
    "backend::svirt": (
        "SERIAL_TERMINAL_DEFAULT_DEVICE",
        "SERIAL_TERMINAL_DEFAULT_PORT",
        "SERIAL_USER_TERMINAL_DEFAULT_DEVICE",
        "SERIAL_USER_TERMINAL_DEFAULT_PORT",
    ),
    "backend::console_proxy": (),
    "backend::qemu": (),
}

MAIN_PM = textwrap.dedent(
    """
    use testapi;
    use OpenQA::Test::RunArgs;
    my $run_args = OpenQA::Test::RunArgs->new();
    $run_args->{phase} = 'pre';
    die 'run args lost their context' unless $run_args->{phase} eq 'pre';
    use backend::console_proxy;
    use backend::qemu;
    use backend::svirt qw(SERIAL_TERMINAL_DEFAULT_DEVICE SERIAL_TERMINAL_DEFAULT_PORT
      SERIAL_USER_TERMINAL_DEFAULT_DEVICE SERIAL_USER_TERMINAL_DEFAULT_PORT);
    die 'wrong terminal device' unless SERIAL_TERMINAL_DEFAULT_DEVICE eq 'console';
    die 'wrong terminal port' unless SERIAL_TERMINAL_DEFAULT_PORT == 1;
    die 'wrong user terminal device' unless SERIAL_USER_TERMINAL_DEFAULT_DEVICE eq 'console';
    die 'wrong user terminal port' unless SERIAL_USER_TERMINAL_DEFAULT_PORT == 2;
    die 'svirt asset extractor missing' unless defined &backend::svirt::do_extract_assets;
    my $proxy = backend::console_proxy->new('root-console');
    die 'console proxy is not an object' unless ref $proxy;
    backend::svirt->new;
    backend::qemu->new;
    backend::svirt->do_start_vm('main-pm');
    backend::qemu->is_shutdown;
    my $s390 = backend::console_proxy->new('x3270');
    $s390->sequence_3270('ENTER');
    open my $marker, '>', $ENV{S18_DISTRI_MARKER} or die "open marker: $!";
    print $marker "loaded\n";
    close $marker;
    1;
    """
).lstrip()

LIFECYCLE_PM = textwrap.dedent(
    """
    package lifecycle;
    use feature 'signatures';
    use backend::console_proxy;
    use backend::qemu;
    use backend::svirt;
    sub new ($class) { bless {}, $class }
    sub run ($self) {
        backend::svirt->new;
        backend::qemu->new;
        backend::svirt->do_start_vm('svirt-start');
        backend::svirt->stop_vm;
        backend::qemu->is_shutdown;
        backend::qemu->do_extract_assets('asset');
        my $proxy = backend::console_proxy->new('root-console');
        my $scalar = $proxy->screenshot;
        my @list = $proxy->list;
        return {scalar => $scalar, list => join(',', @list)};
    }
    1;
    """
).lstrip()

CONSOLE_PROXY_PM = textwrap.dedent(
    """
    package console_proxy_user;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self) {
        my $proxy = testapi::console('x3270');
        die 'testapi::console did not return a backend::console_proxy'
          unless ref $proxy eq 'backend::console_proxy';
        $proxy->sequence_3270('ENTER');
        die 'testapi::console did not cache the proxy for x3270'
          unless testapi::console('x3270') == $proxy;
        return {console => 'x3270'};
    }
    1;
    """
).lstrip()

CURRENT_CONSOLE_PM = textwrap.dedent(
    """
    package current_console_user;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self) {
        testapi::console()->screenshot;
        return 1;
    }
    1;
    """
).lstrip()

SELECT_CONSOLE_PM = textwrap.dedent(
    """
    package select_console_user;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self) {
        testapi::set_distribution(bless {}, 'select_console_distri');
        my $svirt = testapi::select_console('svirt');
        die 'testapi::select_console did not return a backend::console_proxy'
          unless ref $svirt eq 'backend::console_proxy';
        my $name = $svirt->name;
        die "console proxy lost the console name: $name" unless $name eq 'svirt';
        die 'testapi::select_console did not share the console proxy cache'
          unless testapi::console('svirt') == $svirt;
        return {name => $name};
    }
    1;
    """
).lstrip()

RPC_CONSOLE_PM = textwrap.dedent(
    """
    package rpc_console;
    use feature 'signatures';
    use backend::console_proxy;
    sub new ($class) { bless {}, $class }
    sub run ($self) {
        my $proxy = backend::console_proxy->new('x3270');
        my $scalar = $proxy->screenshot;
        my @list = $proxy->list;
        return {scalar => $scalar, list => join(',', @list)};
    }
    1;
    """
).lstrip()


class FakeBackend:
    """Record forwarded backend and console calls for one Perl host run."""

    def __init__(self) -> None:
        """Start with an empty call log."""
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.console_calls: list[dict[str, object]] = []

    def do_start_vm(self, *args: object) -> dict[str, object]:
        """Record a VM start."""
        self.calls.append(("do_start_vm", args))
        return {"started": True}

    def stop_vm(self, *args: object) -> None:
        """Record a VM stop."""
        self.calls.append(("stop_vm", args))

    def is_shutdown(self, *args: object) -> int:
        """Report the VM as shut down."""
        self.calls.append(("is_shutdown", args))
        return 1

    def do_extract_assets(self, *args: object) -> None:
        """Record an asset extraction."""
        self.calls.append(("do_extract_assets", args))

    def proxy_console_call(self, wrapped_call: dict[str, object]) -> dict[str, object]:
        """Serve the console calls the Perl proxy forwards."""
        function = str(wrapped_call["function"])
        self.calls.append(("proxy_console_call", (function,)))
        self.console_calls.append(wrapped_call)
        if function == "explode":
            return {"exception": "console exploded"}
        if function == "name":
            return {"result": self.console_calls[-1]["console"]}
        return {"result": "png" if function == "screenshot" else ["first", "second"]}


class NamedConsole(Console):
    """Console whose method accepts only the Perl-style keyword arguments."""

    def expect_named(self, *, buffer_ready, output_delim=None, timeout=7):  # ruff: ignore[no-self-use]
        """Return the received named arguments in call order."""
        return [buffer_ready, output_delim, timeout]


@pytest.fixture(autouse=True)
def _reset_backend() -> None:
    previous = command_handler.registered_backend()
    yield
    command_handler.set_backend(previous)


def _serve_backend_console_rpc(
    sock: socket.socket, backend: FakeBackend, calls: list[dict[str, object]], count: int
) -> None:
    for _ in range(count):
        request = ipc.read_json(sock)
        assert request is not None
        calls.append(request)
        try:
            reply = backend.proxy_console_call(request)
        except (KeyError, TypeError) as exc:
            reply = {"exception": f"fake backend failed: {exc!r}"}
        ipc.send_json(sock, {"ret": reply, "json_cmd_token": request["json_cmd_token"]})


def test_every_distri_import_has_a_generated_forwarder() -> None:
    for module, names in DISTRI_IMPORTS.items():
        assert module in perl_forwarders.FORWARDER_MODULES
        assert module in perl_host._DISPATCH_MODULES  # ruff: ignore[private-member-access]
        source = perl_forwarders.render(module)
        assert f"package {module};" in source
        assert "main::rpc_call" in source
        for name in names:
            assert name in source


@pytest.mark.parametrize("module", ["backend::svirt", "backend::qemu"])
def test_backend_forwarders_keep_the_distribution_entry_points(module: str) -> None:
    source = perl_forwarders.render(module)
    for name in ("new", "do_start_vm", "stop_vm", "is_shutdown", "do_extract_assets"):
        assert f"sub {name} " in source


def test_backend_constants_match_the_python_implementation() -> None:
    source = perl_forwarders.render("backend::svirt")
    for name in (
        "SERIAL_CONSOLE_DEFAULT_DEVICE",
        "SERIAL_CONSOLE_DEFAULT_PORT",
        "SERIAL_TERMINAL_DEFAULT_DEVICE",
        "SERIAL_TERMINAL_DEFAULT_PORT",
        "SERIAL_USER_TERMINAL_DEFAULT_DEVICE",
        "SERIAL_USER_TERMINAL_DEFAULT_PORT",
        "SERIAL_TERMINAL_LOG_PATH",
    ):
        assert f"use constant {name} => {getattr(svirt, name)!r};" in source


def test_distri_style_main_pm_loads_each_backend_through_the_perl_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = FakeBackend()
    command_handler.set_backend(backend)
    marker = tmp_path / "loaded"
    monkeypatch.setenv("S18_DISTRI_MARKER", str(marker))
    main = tmp_path / "main.pm"
    main.write_text(MAIN_PM, encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        response = host.load_main(main)
    finally:
        host.close()
    assert response["status"] == "ok", response.get("message")
    assert marker.read_text(encoding="utf-8") == "loaded\n"
    assert backend.calls == [
        ("do_start_vm", ("main-pm",)),
        ("is_shutdown", ()),
        ("proxy_console_call", ("sequence_3270",)),
    ]
    assert backend.console_calls == [
        {"console": "x3270", "function": "sequence_3270", "args": ["ENTER"], "wantarray": False}
    ]


def test_backend_and_console_calls_reach_python(tmp_path: Path) -> None:
    backend = FakeBackend()
    command_handler.set_backend(backend)
    (tmp_path / "lifecycle.pm").write_text(LIFECYCLE_PM, encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.load_module("lifecycle.pm")["status"] == "ok"
        response = host.run_module("lifecycle")
    finally:
        host.close()
    assert response["status"] == "ok", response.get("message")
    assert response["ret"] == {"scalar": "png", "list": "first,second"}
    assert backend.calls == [
        ("do_start_vm", ("svirt-start",)),
        ("stop_vm", ()),
        ("is_shutdown", ()),
        ("do_extract_assets", ("asset",)),
        ("proxy_console_call", ("screenshot",)),
        ("proxy_console_call", ("list",)),
    ]


def test_perl_host_console_call_reaches_a_backend_through_isotovideo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    command_handler.set_backend(None)
    backend = FakeBackend()
    requests: list[dict[str, object]] = []
    local, peer = socket.socketpair()
    monkeypatch.setattr(autotest, "isotovideo", local)
    (tmp_path / "rpc_console.pm").write_text(RPC_CONSOLE_PM, encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    server = threading.Thread(target=_serve_backend_console_rpc, args=(peer, backend, requests, 2), daemon=True)
    server.start()
    try:
        assert host.load_module("rpc_console.pm")["status"] == "ok"
        response = host.run_module("rpc_console")
    finally:
        host.close()
        server.join(timeout=10)
        local.close()
        peer.close()
    assert not server.is_alive()
    assert response["status"] == "ok", response.get("message")
    assert response["ret"] == {"scalar": "png", "list": "first,second"}
    assert [request["cmd"] for request in requests] == ["backend_proxy_console_call", "backend_proxy_console_call"]
    assert all(request.get("json_cmd_token") for request in requests)
    assert [
        {key: value for key, value in call.items() if key != "json_cmd_token"} for call in backend.console_calls
    ] == [
        {
            "cmd": "backend_proxy_console_call",
            "console": "x3270",
            "function": "screenshot",
            "args": [],
            "wantarray": False,
        },
        {
            "cmd": "backend_proxy_console_call",
            "console": "x3270",
            "function": "list",
            "args": [],
            "wantarray": True,
        },
    ]


def test_console_call_uses_a_registered_local_backend_instead_of_isotovideo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = FakeBackend()
    command_handler.set_backend(backend)

    def fail_query(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("console_call queried isotovideo despite a registered local backend")

    monkeypatch.setattr(autotest, "query_isotovideo", fail_query)
    assert perl_compat.console_call("x3270", "screenshot", [], 0) == "png"
    assert backend.console_calls == [{"console": "x3270", "function": "screenshot", "args": [], "wantarray": False}]


def test_console_call_splits_perl_named_arguments_for_the_backend() -> None:
    registry = ConsoleRegistry(
        {"named": {"class": "NamedConsole", "args": {}}},
        classes={"NamedConsole": NamedConsole},
        env={"OS_AUTOINST_IMPL_CONSOLE_NAMED": "python"},
    )
    backend = ConsoleBackend()
    backend.console_registry = registry
    command_handler.set_backend(backend)

    result = perl_compat.console_call(
        "named",
        "expect_named",
        ["buffer_ready", "(?^:VM READ)", "output_delim", "(?^:VM)", "timeout", 20],
        1,
    )

    assert result == ["(?^:VM READ)", "(?^:VM)", 20]


def test_console_call_rejects_a_reply_without_a_console_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    command_handler.set_backend(None)
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *_args, **_kwargs: None)
    with pytest.raises(TypeError, match="backend returned no console reply"):
        perl_compat.console_call("x3270", "screenshot", [], 0)


def test_console_exception_reaches_perl(tmp_path: Path) -> None:
    command_handler.set_backend(FakeBackend())
    (tmp_path / "explode.pm").write_text(
        "package explode;\nuse feature 'signatures';\nuse backend::console_proxy;\n"
        "sub run ($self) { backend::console_proxy->new('root-console')->explode; return 1 }\n1;\n",
        encoding="utf-8",
    )
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.load_module("explode.pm")["status"] == "ok"
        response = host.run_module("explode")
    finally:
        host.close()
    assert response["status"] == "error"
    assert "console exploded" in str(response["message"])


def test_testapi_console_returns_a_cached_proxy_for_a_named_console(tmp_path: Path) -> None:
    backend = FakeBackend()
    command_handler.set_backend(backend)
    (tmp_path / "console_proxy_user.pm").write_text(CONSOLE_PROXY_PM, encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.load_module("console_proxy_user.pm")["status"] == "ok"
        response = host.run_module("console_proxy_user")
    finally:
        host.close()
    assert response["status"] == "ok", response.get("message")
    assert backend.console_calls == [
        {"console": "x3270", "function": "sequence_3270", "args": ["ENTER"], "wantarray": False}
    ]


def test_testapi_console_defaults_to_the_current_console(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = FakeBackend()
    command_handler.set_backend(backend)
    monkeypatch.setattr(testapi_console, "_current_console", "root-console")  # ruff: ignore[private-member-access]
    (tmp_path / "current_console_user.pm").write_text(CURRENT_CONSOLE_PM, encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.load_module("current_console_user.pm")["status"] == "ok"
        response = host.run_module("current_console_user")
    finally:
        host.close()
    assert response["status"] == "ok", response.get("message")
    assert backend.console_calls == [
        {"console": "root-console", "function": "screenshot", "args": [], "wantarray": False}
    ]


def test_select_console_returns_the_cached_console_proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = FakeBackend()
    command_handler.set_backend(backend)
    monkeypatch.setattr(testapi_console, "_current_console", None)  # ruff: ignore[private-member-access]
    selected: list[dict[str, object]] = []

    def record_select(cmd: str, payload: dict[str, object] | None = None) -> dict[str, object]:
        selected.append({"cmd": cmd, **(payload or {})})
        return {}

    monkeypatch.setattr(autotest, "query_isotovideo", record_select)
    (tmp_path / "select_console_user.pm").write_text(SELECT_CONSOLE_PM, encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.load_module("select_console_user.pm")["status"] == "ok"
        response = host.run_module("select_console_user")
    finally:
        host.close()
    assert response["status"] == "ok", response.get("message")
    assert response["ret"] == {"name": "svirt"}
    assert selected == [{"cmd": "backend_select_console", "testapi_console": "svirt"}]
    assert backend.console_calls == [{"console": "svirt", "function": "name", "args": [], "wantarray": False}]


def test_testapi_console_is_generated_once_and_no_longer_forwarded() -> None:
    source = perl_forwarders.render("testapi")
    assert source.count("sub console ") == 1
    assert "_rpc('console'," not in source
    assert "our %testapi_console_proxies;" in source
    assert "sub current_console " in source
    assert "return _console_proxy($console);" in source


def test_missing_backend_method_and_module_attribute_fail_loudly() -> None:
    command_handler.set_backend(FakeBackend())
    with pytest.raises(AttributeError, match="backend does not implement missing"):
        perl_compat._backend_call("missing")  # ruff: ignore[private-member-access]
    missing = "nope"
    with pytest.raises(AttributeError, match="has no attribute 'nope'"):
        getattr(perl_compat, missing)


@pytest.mark.parametrize(
    ("result", "wantarray", "expected"),
    [
        ("png", 0, "png"),
        ("png", 1, ["png"]),
        (["one"], 0, "one"),
        (["one", "two"], 0, ["one", "two"]),
        (["one", "two"], 1, ["one", "two"]),
    ],
)
def test_console_results_take_the_requested_perl_shape(result: object, wantarray: int, expected: object) -> None:
    assert perl_compat._unwrap_console_result(result, wantarray=bool(wantarray)) == expected  # ruff: ignore[private-member-access]
