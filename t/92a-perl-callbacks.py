# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prove Perl callbacks receive their positional arguments and return values."""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

from os_autoinst import autotest, distribution, perl_host, testapi

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

CALLBACK_ONE_ARGUMENT_PM = textwrap.dedent(
    """
    package callback_one_argument;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        my $argument;
        testapi::validate_script_output('probe', sub { $argument = $_[0]; return $_[0] eq 'probe output' });
        testapi::set_var('CALLBACK_ONE_ARGUMENT', $argument);
        return {result => 'ok'};
    }
    1;
    """
).lstrip()

CALLBACK_NO_ARGUMENTS_PM = textwrap.dedent(
    """
    package callback_no_arguments;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        testapi::wait_screen_change(sub { testapi::set_var('CALLBACK_NO_ARGUMENTS', 1); return 'callback result' });
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_perl_callback_forwards_one_argument_and_returns_its_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "callback_one_argument.pm").write_text(CALLBACK_ONE_ARGUMENT_PM, encoding="utf-8")

    class ProbeDistribution(distribution.Distribution):
        def __init__(self) -> None:
            super().__init__()
            self.output = "probe output"

        def script_output(self, _script: str, *_args: object, **_kwargs: object) -> str:
            return self.output

    def probe_distribution() -> ProbeDistribution:
        return ProbeDistribution()

    monkeypatch.setattr(autotest, "get_distri", probe_distribution)
    host = perl_host.PerlHost(casedir=tmp_path, productdir=class_dir)
    host.start()
    try:
        result = host.run_module("callback_one_argument", None, "tests/callback_one_argument.pm")
    finally:
        host.close()
    assert result["status"] == "ok"
    assert testapi.get_var("CALLBACK_ONE_ARGUMENT") == "probe output"


def test_perl_callback_runs_without_arguments(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "callback_no_arguments.pm").write_text(CALLBACK_NO_ARGUMENTS_PM, encoding="utf-8")
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *_args, **_kwargs: {})

    host = perl_host.PerlHost(casedir=tmp_path, productdir=class_dir)
    host.start()
    try:
        result = host.run_module("callback_no_arguments", None, "tests/callback_no_arguments.pm")
    finally:
        host.close()
    assert result["status"] == "ok"
    assert testapi.get_var("CALLBACK_NO_ARGUMENTS") == 1
