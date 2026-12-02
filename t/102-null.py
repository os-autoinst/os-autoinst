# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the Python null backend, matching t/29-backend-null.t."""

from __future__ import annotations

from os_autoinst.backend.base import Backend
from os_autoinst.backend.null import NullBackend


def test_backend_dispatch_selects_the_null_backend():
    assert isinstance(Backend({"BACKEND": "null"}), NullBackend)


def test_do_start_vm_returns_an_empty_mapping():
    assert NullBackend().do_start_vm() == {}


def test_do_stop_vm_returns_none():
    assert NullBackend().do_stop_vm() is None


def test_do_extract_assets_returns_none():
    assert NullBackend().do_extract_assets({}) is None


def test_run_cmd_returns_none():
    assert NullBackend().run_cmd("true") is None


def test_can_handle_returns_none():
    assert NullBackend().can_handle({}) is None


def test_is_shutdown_returns_one():
    assert NullBackend().is_shutdown() == 1


def test_stop_serial_grab_returns_none():
    assert NullBackend().stop_serial_grab() is None
