# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[unused-lambda-argument, pytest-composite-assertion, undocumented-public-class, undocumented-public-method, undocumented-public-init]

import textwrap
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, perl_host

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
