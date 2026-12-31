# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-function, magic-value-comparison, unused-lambda-argument]
from __future__ import annotations

import re

import pytest
from s3270_helpers import install_expect, make_console

from os_autoinst.console import s3270


def test_expect_3270_backs_off_on_unchanged_screens_until_the_deadline(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    sleeps: list[float] = []
    responder, _ = install_expect(
        monkeypatch,
        console,
        [["InputLine", "RUNNING"]] * 20,
        [True] * 100,
        advance=0.5,
    )
    monkeypatch.setattr(s3270, "_sleep", sleeps.append)

    with pytest.raises(RuntimeError, match=re.escape("expect_3270: timed out.")):
        console.expect_3270(output_delim="never")

    assert sleeps[0] == pytest.approx(0.05)
    assert sleeps[-1] == pytest.approx(0.5)
    assert len(responder.commands) < 120


def test_expect_3270_delivers_output_after_many_unchanged_captures(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(
        monkeypatch,
        console,
        [["InputLine", "RUNNING"]] * 12 + [["delimiter", "InputLine", "RUNNING"]],
        [True] * 100,
        advance=0.01,
    )
    monkeypatch.setattr(s3270, "_sleep", lambda _seconds: None)

    assert console.expect_3270(output_delim="delimiter") == ["delimiter"]
