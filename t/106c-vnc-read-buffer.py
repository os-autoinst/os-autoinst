# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access]

from vnc_helpers import make_vnc

from os_autoinst.console.vnc_constants import MSG_BELL


def test_receive_message_reuses_bytes_read_ahead():
    client = make_vnc(bytes([MSG_BELL, MSG_BELL]))
    assert client._receive_message() == MSG_BELL
    assert client._receive_message() == MSG_BELL
    assert client._receive_message() is None


def test_read_exact_uses_buffered_lookahead_bytes():
    client = make_vnc(b"abcdef")
    assert client._read_exact(2) == b"ab"
    assert client._read_exact(4) == b"cdef"
