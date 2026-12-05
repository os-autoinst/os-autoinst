# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Translate Perl regular expressions into Python-compatible patterns."""

from __future__ import annotations

import re

_PERL_RESET = re.compile(r"\(\?\^([a-zA-Z]*):")
_PYTHON_FLAGS = frozenset("imsx")
_PERL_ESCAPES = {
    "\\e": "\\x1b",
    "\\z": "\\Z",
    "\\h": "[ \\t]",
}


def to_python(pattern: str) -> str:
    """Rewrite Perl's `(?^flags...)` group prefix to the Python form.

    Perl stringifies `qr/login:/i` as `(?^i:login:)`; Python accepts the
    same flags without the reset marker and rejects the letters Perl keeps
    for its own modes (`a`, `d`, `l`, `n`, `u`).
    """

    def rewrite(match: re.Match[str]) -> str:
        flags = "".join(letter for letter in match.group(1) if letter in _PYTHON_FLAGS)
        return f"(?{flags}:"

    translated = _PERL_RESET.sub(rewrite, pattern)
    for perl_escape, python_escape in _PERL_ESCAPES.items():
        translated = translated.replace(perl_escape, python_escape)
    return translated
