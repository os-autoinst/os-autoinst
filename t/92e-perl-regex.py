# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[undocumented-public-function, private-member-access]

import re

import pytest

from os_autoinst.console.serial_terminal import SerialScreen
from os_autoinst.regex import to_python


def test_perl_reset_groups_become_python_groups() -> None:
    """Perl stringifies qr/login:/i as (?^i:login:), which Python rejects."""
    assert to_python(r"(?^i:login:\s*$)") == r"(?i:login:\s*$)"
    assert to_python("(?^:plain)") == "(?:plain)"
    assert to_python("(?^im:both)") == "(?im:both)"


def test_perl_only_flag_letters_are_dropped() -> None:
    """Python does not know Perl's a/d/l/n/u modes."""
    assert to_python("(?^a:ascii)") == "(?:ascii)"
    assert to_python("(?^adl:modes)") == "(?:modes)"


def test_plain_patterns_are_unchanged() -> None:
    assert to_python(r"login:\s*$") == r"login:\s*$"


def test_the_serial_screen_matches_a_perl_login_pattern() -> None:
    """system_prepare waits for the login prompt with a Perl regex."""
    pattern = r"(?^i:login:\s*$)"
    with pytest.raises(re.error):
        re.compile(pattern)
    assert SerialScreen._match_pattern("localhost login: ", pattern, no_regex=False) is not None


def test_perl_only_escapes_are_translated() -> None:
    """terminal.pm matches cursor reports with the escape character, which Python does not know."""
    assert to_python("\\e\\[1;1H") == "\\x1b\\[1;1H"
    assert to_python("\\z") == "\\Z"
    assert re.compile(to_python("\\e\\[\\d+;\\d+H")).search("\x1b[2;3H") is not None
