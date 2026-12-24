# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest

from os_autoinst.backend.consoles import ConsoleBackend
from os_autoinst.console.base import Console
from os_autoinst.console.console_proxy import ConsoleProxy, ConsoleProxyError
from os_autoinst.console.registry import ConsoleRegistry


class DummyConsole(Console):
    name = "dummy-console"

    def ret_scalar(self):
        return "scalar_val"

    def ret_array(self):
        return ["a", "b", "c"]

    def ret_none(self):
        return None

    def ret_echo(self, *args):
        return list(args)

    def ret_keyword_only(self, *, buffer_ready, output_delim=None, timeout=7):
        return [buffer_ready, output_delim, timeout]

    def ret_mixed(self, command, *, timeout=7):
        return [command, timeout]

    def ret_positions(self, command, window_name):
        return [command, window_name]

    def ret_kwargs(self, command, domain="default", **kwargs):
        return [command, domain, kwargs]

    def ret_perl_list(self, command, wantarray=0):
        return (0, command, "err") if wantarray else 0

    def ret_die(self):
        raise RuntimeError("Console explosion")


class FakeBackend(ConsoleBackend):
    def __init__(self, registry):
        self.console_registry = registry


def test_console_proxy_query_fn():
    calls = []
    screenshots = []

    def fake_query(cmd, wrapped_call):
        calls.append((cmd, wrapped_call))
        func = wrapped_call["function"]
        if func == "fail":
            return {"exception": "failed call"}
        if func == "scalar":
            return {"result": 42}
        if func == "empty":
            return {"result": None}
        return {"result": ["val1", "val2"]}

    def fake_screenshot():
        screenshots.append(1)

    proxy = ConsoleProxy("test_con", query_fn=fake_query, screenshot_fn=fake_screenshot)
    assert proxy.console == "test_con"
    assert proxy["console"] == "test_con"

    res = proxy.some_method("arg1", 2)
    assert res == ["val1", "val2"]
    assert len(screenshots) == 2
    assert calls[-1][0] == "backend_proxy_console_call"
    assert calls[-1][1]["args"] == ["arg1", 2]

    # wantarray conversion
    res_scalar = proxy.scalar(wantarray=True)
    assert res_scalar == [42]

    res_empty = proxy.empty(wantarray=True)
    assert res_empty == []

    with pytest.raises(ConsoleProxyError, match="failed call"):
        proxy.fail()


def test_console_proxy_no_backend_or_query():
    proxy = ConsoleProxy("orphan")
    with pytest.raises(ConsoleProxyError, match="No query function or backend available"):
        proxy.anything()


def test_console_proxy_with_backend():
    reg = ConsoleRegistry(
        {"dummy": {"class": "DummyConsole", "args": {}}},
        classes={"DummyConsole": DummyConsole},
        env={"OS_AUTOINST_IMPL_CONSOLE_DUMMY": "python"},
    )
    backend = FakeBackend(reg)
    proxy = ConsoleProxy("dummy", backend=backend)

    assert proxy.ret_scalar() == "scalar_val"
    assert proxy.ret_array() == ["a", "b", "c"]
    assert proxy.ret_echo("x", "y") == ["x", "y"]

    with pytest.raises(ConsoleProxyError, match="Console explosion"):
        proxy.ret_die()

    # backend_proxy_console_call alias
    alias_res = backend.backend_proxy_console_call({"console": "dummy", "function": "ret_scalar", "args": []})
    assert alias_res == {"result": "scalar_val"}


def make_proxy():
    reg = ConsoleRegistry(
        {"dummy": {"class": "DummyConsole", "args": {}}},
        classes={"DummyConsole": DummyConsole},
        env={"OS_AUTOINST_IMPL_CONSOLE_DUMMY": "python"},
    )
    return ConsoleProxy("dummy", backend=FakeBackend(reg))


def test_console_proxy_splits_perl_flat_named_arguments():
    proxy = make_proxy()

    assert proxy.ret_keyword_only("buffer_ready", "(?^:VM READ)", "output_delim", "(?^:VM)", "timeout", 20) == [
        "(?^:VM READ)",
        "(?^:VM)",
        20,
    ]


def test_console_proxy_combines_positional_and_perl_named_arguments():
    proxy = make_proxy()

    assert proxy.ret_mixed("Connect(localhost)", "timeout", 20) == ["Connect(localhost)", 20]


def test_console_proxy_keeps_plain_positional_calls_positional():
    proxy = make_proxy()

    assert proxy.ret_positions("one", "two") == ["one", "two"]
    assert proxy.ret_echo("x", "y") == ["x", "y"]


def test_console_proxy_passes_named_arguments_to_var_keyword_methods():
    proxy = make_proxy()

    assert proxy.ret_kwargs("cmd", "domain", "sshVMwareServer", "wantarray", 1) == [
        "cmd",
        "sshVMwareServer",
        {"wantarray": 1},
    ]


def test_console_proxy_collapses_tuple_results_like_perl_context():
    backend = FakeBackend(
        ConsoleRegistry(
            {"dummy": {"class": "DummyConsole", "args": {}}},
            classes={"DummyConsole": DummyConsole},
            env={"OS_AUTOINST_IMPL_CONSOLE_DUMMY": "python"},
        )
    )
    scalar = backend.proxy_console_call({
        "console": "dummy",
        "function": "ret_perl_list",
        "args": ["cmd", "wantarray", 1],
        "wantarray": False,
    })
    assert scalar == {"result": "err"}
    listing = backend.proxy_console_call({
        "console": "dummy",
        "function": "ret_perl_list",
        "args": ["cmd", "wantarray", 1],
        "wantarray": True,
    })
    assert listing == {"result": [0, "cmd", "err"]}


def test_console_proxy_returns_non_callable_attribute_without_calling_it():
    proxy = make_proxy()

    assert proxy.name() == "dummy-console"
    assert proxy.ret_scalar() == "scalar_val"


def test_console_proxy_reports_non_callable_attribute_given_arguments():
    proxy = make_proxy()

    with pytest.raises(ConsoleProxyError, match="is not callable"):
        proxy.name("unexpected")
