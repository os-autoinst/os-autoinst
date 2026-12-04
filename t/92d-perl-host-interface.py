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
