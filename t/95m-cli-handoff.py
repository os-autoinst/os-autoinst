# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access]

import pytest

from os_autoinst.isotovideo import cli


def test_main_does_not_print_exit_after_handoff(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_run", lambda *_args: (0, True))
    assert cli.main([]) == 0
    assert not capsys.readouterr().out
