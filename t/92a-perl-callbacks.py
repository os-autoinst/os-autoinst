# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prove Perl callbacks run legacy-style with their topic in `$_` and return values."""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

from os_autoinst import autotest, distribution, perl_host, testapi

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

CALLBACK_TOPIC_MATCH_PM = textwrap.dedent(
    """
    package callback_topic_match;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        testapi::validate_script_output('probe', sub { die 'positional argument' if @_; m,probe output, });
        testapi::set_var('CALLBACK_TOPIC_MATCH', 1);
        return {result => 'ok'};
    }
    1;
    """
).lstrip()

CALLBACK_TOPIC_TRUE_PM = textwrap.dedent(
    """
    package callback_topic_true;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        testapi::validate_script_output('probe', sub { return 1 });
        testapi::set_var('CALLBACK_TOPIC_TRUE', 1);
        return {result => 'ok'};
    }
    1;
    """
).lstrip()

CALLBACK_TOPIC_FALSE_PM = textwrap.dedent(
    """
    package callback_topic_false;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        my $error = '';
        eval { testapi::validate_script_output('probe', sub { return 0 }); 1 } or $error = $@;
        testapi::set_var('CALLBACK_TOPIC_FALSE', $error);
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


SCREEN_CHANGE_REFERENCE_ORDER_PM = textwrap.dedent(
    """
    package screen_change_reference_order;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        testapi::wait_screen_change(sub { testapi::send_key('ctrl-u') });
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


def run_probe_module(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, module: str, source: str) -> dict[str, object]:
    class_dir = tmp_path / "tests"
    class_dir.mkdir(exist_ok=True)
    (class_dir / f"{module}.pm").write_text(source, encoding="utf-8")

    class ProbeDistribution(distribution.Distribution):
        def script_output(self, _script: str, *_args: object, **_kwargs: object) -> str:  # ruff: ignore[no-self-use]
            return "probe output"

    monkeypatch.setattr(autotest, "get_distri", ProbeDistribution)
    host = perl_host.PerlHost(casedir=tmp_path, productdir=class_dir)
    host.start()
    try:
        return host.run_module(module, None, f"tests/{module}.pm")
    finally:
        host.close()


def test_validate_script_output_gives_the_predicate_its_input_in_global_topic(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result = run_probe_module(monkeypatch, tmp_path, "callback_topic_match", CALLBACK_TOPIC_MATCH_PM)
    assert result["status"] == "ok"
    assert testapi.get_var("CALLBACK_TOPIC_MATCH") == 1


def test_validate_script_output_accepts_a_predicate_returning_true(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result = run_probe_module(monkeypatch, tmp_path, "callback_topic_true", CALLBACK_TOPIC_TRUE_PM)
    assert result["status"] == "ok"
    assert testapi.get_var("CALLBACK_TOPIC_TRUE") == 1


def test_validate_script_output_rejects_a_predicate_returning_false(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result = run_probe_module(monkeypatch, tmp_path, "callback_topic_false", CALLBACK_TOPIC_FALSE_PM)
    assert result["status"] == "ok"
    assert "Output validation failed: probe output" in testapi.get_var("CALLBACK_TOPIC_FALSE")


def test_wait_screen_change_sets_the_reference_before_running_the_callback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, *_args: calls.append(cmd) or {})
    result = run_probe_module(monkeypatch, tmp_path, "screen_change_reference_order", SCREEN_CHANGE_REFERENCE_ORDER_PM)
    assert result["status"] == "ok"
    assert calls == ["backend_set_reference_screenshot", "backend_send_key", "backend_wait_screen_change"]


def test_perl_callback_forwards_positional_arguments() -> None:
    class RecordingHost:
        def __init__(self) -> None:
            self.calls: list[tuple[int, tuple[object, ...], object]] = []

        def call_perl_callback(self, handle: int, *args: object, topic: object = None) -> str:
            self.calls.append((handle, args, topic))
            return "callback result"

    host = RecordingHost()
    callback = perl_host.PerlCallback(host, 7)  # type: ignore[arg-type]
    assert callback("first", "second") == "callback result"
    assert host.calls == [(7, ("first", "second"), None)]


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
