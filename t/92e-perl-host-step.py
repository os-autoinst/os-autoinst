# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Perl host step markers name the test-module caller chain."""

import re
import textwrap
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, log, perl_host

STEP_PM = textwrap.dedent(
    """
    package stepper;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub helper ($self) {
        testapi::record_info('Step', 'detail');
    }
    sub run ($self, $run_args = undef) {
        $self->helper();
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_perl_host_step_marker_uses_the_perl_caller_chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "stepper.pm").write_text(STEP_PM, encoding="utf-8")
    log_path = tmp_path / "autoinst-log.txt"
    monkeypatch.setattr(log.logger, "path", log_path)
    current = MagicMock()
    current.script = "tests/stepper.pm"
    current.category = "tests"
    current.name = "stepper"
    current.test_count = 2
    monkeypatch.setattr(autotest, "current_test", current)

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.run_module("stepper", None, "tests/stepper.pm")["status"] == "ok"
    finally:
        host.close()

    marker = next(
        line for line in log_path.read_text(encoding="utf-8").splitlines() if "[step:tests,stepper,3]" in line
    )
    assert " called " in marker
    assert re.search(r"tests/stepper\.pm:\d+ called ", marker)
