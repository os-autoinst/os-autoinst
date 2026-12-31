# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument]

import textwrap
from pathlib import Path

from os_autoinst import perl_forwarders, perl_host

COMPAT_ARGS_PM = textwrap.dedent(
    """
    package compat_args_case;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        my %single = testapi::compat_args({timeout => 90, quiet => undef}, ['timeout'], 5, quiet => 0);
        die 'single positional timeout not applied' unless $single{timeout} == 5 && $single{quiet} == 0;
        my %named = testapi::compat_args({timeout => 90}, ['timeout'], timeout => 7);
        die 'named timeout not applied' unless $named{timeout} == 7;
        my %fixed = testapi::compat_args({log_upload => 0}, ['log_upload'], 1);
        die 'single fix key not applied' unless $fixed{log_upload} == 1;
        my %multi = testapi::compat_args({mode => 'a', force => 0}, ['force', 'mode'], 'x', 'y', mode => 'z');
        die 'multiple positional keys not applied' unless $multi{force} eq 'x' && $multi{mode} eq 'z';
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def test_testapi_compat_args_matches_perl_behavior(tmp_path: Path) -> None:
    assert "sub compat_args ($def_args, $fix_keys, @args)" in perl_forwarders.render("testapi")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "compat_args_case.pm").write_text(COMPAT_ARGS_PM, encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        response = host.run_module(
            "compat_args_case", None, "tests/compat_args_case.pm", category="console", name="compat_args_case"
        )
        assert response["status"] == "ok", response
    finally:
        host.close()
