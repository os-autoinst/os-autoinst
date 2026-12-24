# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[unused-lambda-argument, pytest-composite-assertion, undocumented-public-class, undocumented-public-method, undocumented-public-init]

import re
import textwrap
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, perl_host, testapi
from os_autoinst.regex import to_python

INTERFACE_PM = textwrap.dedent(
    """
    package interface_check;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        die 'interface version not loaded' unless defined $OpenQA::Isotovideo::Interface::version;
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_the_host_loads_the_isotovideo_interface_version_for_test_modules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """isotovideo.pm in the distributions reads $OpenQA::Isotovideo::Interface::version."""
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "interface_check.pm").write_text(INTERFACE_PM, encoding="utf-8")
    monkeypatch.setattr(autotest, "get_current_test", MagicMock())

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.run_module("interface_check", None, "tests/interface_check.pm")["status"] == "ok"
    finally:
        host.close()


def test_the_host_does_not_predefine_subs_owned_by_the_legacy_modules() -> None:
    """Stubs for bmwqemu::diag and autotest::loadtest were redefined by the real modules on every job."""
    assert "package bmwqemu;" not in perl_host.RUNNER
    assert "package autotest;" not in perl_host.RUNNER


WAIT_SCREEN_CHANGE_PM = textwrap.dedent(
    """
    package wait_change;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        testapi::wait_screen_change(undef, 3, "similarity", 55);
        testapi::wait_screen_change(sub { 1 }, 3);
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_a_distribution_may_wait_for_a_screen_change_without_a_callback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """await_install.pm calls wait_screen_change(undef, 3, similarity => 55)."""
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "wait_change.pm").write_text(WAIT_SCREEN_CHANGE_PM, encoding="utf-8")
    monkeypatch.setattr(autotest, "get_current_test", MagicMock())
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.run_module("wait_change", None, "tests/wait_change.pm")["status"] == "ok"
    finally:
        host.close()


SCREEN_CHANGE_ARGUMENTS_PM = textwrap.dedent(
    """
    package screen_change_arguments;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        testapi::wait_screen_change(sub { 1 });
        testapi::wait_screen_change(sub { 1 }, 3, similarity_level => 55);
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_screen_change_forwards_only_the_arguments_the_caller_supplied(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    monkeypatch.setattr(testapi, "wait_screen_change", lambda *args, **kwargs: calls.append((args, kwargs)))
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "screen_change_arguments.pm").write_text(SCREEN_CHANGE_ARGUMENTS_PM, encoding="utf-8")
    monkeypatch.setattr(autotest, "get_current_test", MagicMock())

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.run_module("screen_change_arguments", None, "tests/screen_change_arguments.pm")["status"] == "ok"
    finally:
        host.close()
    assert len(calls) == 2
    no_arguments, no_keywords = calls[0]
    assert len(no_arguments) == 1
    assert no_keywords == {}
    explicit, explicit_keywords = calls[1]
    assert len(explicit) == 3
    assert explicit[1] == 3
    assert explicit[2] == 55
    assert explicit_keywords == {}


HOST_IP_PM = textwrap.dedent(
    """
    package host_address;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        testapi::set_var('BACKEND', 'qemu');
        my $ip = testapi::host_ip();
        die "unexpected host ip '$ip'" unless $ip eq '10.0.2.2';
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_host_ip_is_exported_for_the_distributions(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """network_utils.pm calls testapi::host_ip() to reach the worker from the SUT."""
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "host_address.pm").write_text(HOST_IP_PM, encoding="utf-8")
    monkeypatch.setattr(autotest, "get_current_test", MagicMock())

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.run_module("host_address", None, "tests/host_address.pm")["status"] == "ok"
    finally:
        host.close()


CONSOLE_DISTRI_PM = textwrap.dedent(
    """
    package customdistri;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub init ($self) { return 1 }
    sub activate_console ($self, $console, @args) { testapi::set_var('ACTIVATED', $console) }
    sub console_selected ($self, $console, @args) { testapi::set_var('SELECTED', $console) }
    1;
    """
).lstrip()

CONSOLE_USER_PM = textwrap.dedent(
    """
    package console_user;
    use feature 'signatures';
    use testapi;
    use autotest;
    use customdistri;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        testapi::set_distribution(customdistri->new());
        my $proxy = testapi::select_console('root-console');
        die 'select_console did not return a console proxy' unless ref $proxy eq 'backend::console_proxy';
        die 'activation hook not called' unless testapi::get_var('ACTIVATED') eq 'root-console';
        die 'selection hook not called' unless testapi::get_var('SELECTED') eq 'root-console';
        die 'selected console not tracked' unless $autotest::selected_console eq 'root-console';
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_select_console_runs_the_distribution_hooks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """testapi.pm activates and then announces a console to the distribution."""
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "customdistri.pm").write_text(CONSOLE_DISTRI_PM, encoding="utf-8")
    (class_dir / "console_user.pm").write_text(CONSOLE_USER_PM, encoding="utf-8")
    (tmp_path / "main.pm").write_text("use customdistri;\n1;\n", encoding="utf-8")
    monkeypatch.setattr(autotest, "get_current_test", MagicMock())
    monkeypatch.setattr(
        autotest,
        "query_isotovideo",
        lambda cmd, payload=None: {"activated": True} if cmd == "backend_select_console" else {},
    )

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.load_module("tests/console_user.pm")["status"] == "ok"
        assert host.run_module("console_user", None, "tests/console_user.pm")["status"] == "ok"
    finally:
        host.close()


REGEXP_PM = textwrap.dedent(
    """
    package regexp_user;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        testapi::wait_serial(qr/login:\\s*$/i, timeout => 1);
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_regular_expressions_cross_the_host_as_patterns(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Distributions pass qr// patterns to wait_serial; JSON must not null them."""
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "regexp_user.pm").write_text(REGEXP_PM, encoding="utf-8")
    seen: list[object] = []
    monkeypatch.setattr(autotest, "get_current_test", MagicMock())
    monkeypatch.setattr(
        autotest,
        "query_isotovideo",
        lambda cmd, payload=None: seen.append(payload) or {"matched": True, "string": "x"},
    )

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.run_module("regexp_user", None, "tests/regexp_user.pm")["status"] == "ok"
    finally:
        host.close()
    patterns = [payload.get("regexp") for payload in seen if isinstance(payload, dict) and "regexp" in payload]
    assert any(isinstance(pattern, str) and "login" in pattern for pattern in patterns)
    for pattern in patterns:
        if isinstance(pattern, str) and "login" in pattern:
            assert re.compile(to_python(pattern)).search("localhost login: ")
