# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""QEMURAM/QEMUCPUS defaults: the Python VM backends against their Perl classes.

Retire this module with backend/virt.pm when S7 removes the Perl oracle.
"""
# ruff: file-ignore[private-member-access]

from __future__ import annotations

import json
import subprocess  # ruff: ignore[suspicious-subprocess-import]
from pathlib import Path

import pytest
from os_autoinst import vars as vars_module
from os_autoinst.backend.base import Backend
from os_autoinst.backend.pvm_hmc import PvmHmcBackend
from os_autoinst.backend.qemu import QemuBackend
from os_autoinst.backend.spvm import SpvmBackend
from os_autoinst.backend.svirt import SvirtBackend
from os_autoinst.backend.vagrant import VagrantBackend
from os_autoinst.backend.virt import (
    DEFAULT_QEMUCPUS,
    DEFAULT_QEMURAM,
    VirtBackend,
    apply_virt_defaults,
)
from os_autoinst.qemu.builder import QemuBuilder

REPO = Path(__file__).resolve().parent.parent
PERL = "/usr/bin/perl"
PERL_PROBE = """
    use strict;
    use warnings;
    use bmwqemu;
    use __MODULE__;

    bmwqemu::load_vars();
    __MODULE__->new();
    my %result = map { $_ => $bmwqemu::vars{$_} } qw(QEMURAM QEMUCPUS);
    open my $fh, '>', $ARGV[0] or die "cannot write result: $!";
    print {$fh} Cpanel::JSON::XS->new->canonical->encode(\\%result);
"""
DEFAULTS = {"QEMURAM": DEFAULT_QEMURAM, "QEMUCPUS": DEFAULT_QEMUCPUS}
BACKENDS = {
    "virt": ("backend::virt", VirtBackend, {}),
    "qemu": ("backend::qemu", QemuBackend, {}),
    "vagrant": (
        "backend::vagrant",
        VagrantBackend,
        {"VAGRANT_PROVIDER": "virtualbox", "VAGRANT_BOX": "opensuse"},
    ),
}
CASES = (
    pytest.param({}, DEFAULTS, id="unset"),
    pytest.param({"QEMURAM": 2048}, {"QEMURAM": 2048, "QEMUCPUS": DEFAULT_QEMUCPUS}, id="ram-set"),
    pytest.param({"QEMUCPUS": 4}, {"QEMURAM": DEFAULT_QEMURAM, "QEMUCPUS": 4}, id="cpus-set"),
    pytest.param({"QEMURAM": 2048, "QEMUCPUS": 4}, {"QEMURAM": 2048, "QEMUCPUS": 4}, id="both-set"),
    pytest.param({"QEMURAM": 0, "QEMUCPUS": 0}, {"QEMURAM": 0, "QEMUCPUS": 0}, id="zero"),
    pytest.param({"QEMURAM": None, "QEMUCPUS": None}, DEFAULTS, id="null"),
    pytest.param({"QEMURAM": "2048", "QEMUCPUS": "4"}, {"QEMURAM": "2048", "QEMUCPUS": "4"}, id="numeric-strings"),
    pytest.param({"QEMURAM": "", "QEMUCPUS": ""}, {"QEMURAM": "", "QEMUCPUS": ""}, id="empty-strings"),
    pytest.param({"QEMURAM": "lots", "QEMUCPUS": "many"}, {"QEMURAM": "lots", "QEMUCPUS": "many"}, id="non-numeric"),
    pytest.param({"QEMURAM": -512, "QEMUCPUS": -1}, {"QEMURAM": -512, "QEMUCPUS": -1}, id="negative"),
    pytest.param({"QEMURAM": "0", "QEMUCPUS": "0"}, {"QEMURAM": "0", "QEMUCPUS": "0"}, id="string-zero"),
)


def perl_defaults(
    tmp_path: Path,
    module: str,
    variables: dict[str, object],
) -> tuple[dict[str, object], str, str]:
    """Run one Perl backend over a vars.json file and return its values and diagnostics."""
    (tmp_path / "vars.json").write_text(json.dumps(variables), encoding="utf-8")
    (tmp_path / "probe.pl").write_text(PERL_PROBE.replace("__MODULE__", module), encoding="utf-8")
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [PERL, "-I", str(REPO), "-I", str(REPO / "ppmclibs"), "probe.pl", "result.json"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    values: dict[str, object] = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    return values, completed.stdout, completed.stderr


def python_defaults(
    tmp_path: Path,
    backend_class: type[Backend],
    variables: dict[str, object],
) -> dict[str, object]:
    """Run one Python backend over the same vars.json file and return its values."""
    path = tmp_path / "vars.json"
    path.write_text(json.dumps(variables), encoding="utf-8")
    backend = backend_class(vars_module.load_relaxed_json(path))
    return {name: backend.variables[name] for name in ("QEMURAM", "QEMUCPUS")}


@pytest.mark.parametrize("backend_name", BACKENDS)
@pytest.mark.parametrize(("variables", "expected"), CASES)
def test_vm_backend_defaults_match_perl(
    backend_name: str,
    variables: dict[str, object],
    expected: dict[str, object],
    tmp_path: Path,
) -> None:
    perl_module, python_class, base = BACKENDS[backend_name]
    given = {**base, **variables}
    perl_values, _stdout, _stderr = perl_defaults(tmp_path, perl_module, given)
    python_values = python_defaults(tmp_path, python_class, given)

    assert python_values == perl_values
    assert perl_values == expected


def test_virt_defaults_emit_no_diagnostics(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    perl_values, perl_stdout, perl_stderr = perl_defaults(tmp_path, "backend::virt", {})
    VirtBackend({})
    python_output = capsys.readouterr()

    assert perl_values == DEFAULTS
    assert not perl_stdout
    assert not perl_stderr
    assert not python_output.out
    assert not python_output.err


def test_apply_virt_defaults_fills_null_and_absent_values() -> None:
    variables: dict[str, object] = {"QEMURAM": None}
    apply_virt_defaults(variables)
    assert variables == DEFAULTS


@pytest.mark.parametrize(
    "backend_class",
    [QemuBackend, VagrantBackend, SpvmBackend, PvmHmcBackend, SvirtBackend, VirtBackend],
)
def test_every_vm_backend_inherits_virt_backend(backend_class: type[Backend]) -> None:
    assert issubclass(backend_class, VirtBackend)


def test_defaults_are_visible_to_the_console_registry() -> None:
    backend = QemuBackend({})

    assert backend.console_registry._variables is backend.variables
    assert backend.console_registry._variables["QEMURAM"] == DEFAULT_QEMURAM
    assert backend.console_registry._variables["QEMUCPUS"] == DEFAULT_QEMUCPUS


def test_registry_selects_virt_backend_for_backend_name() -> None:
    backend = Backend({"BACKEND": "virt", "QEMURAM": 4096})

    assert isinstance(backend, VirtBackend)
    assert backend.variables["QEMURAM"] == 4096
    assert backend.variables["QEMUCPUS"] == DEFAULT_QEMUCPUS


@pytest.mark.parametrize(("backend_name", "backend_class"), [("qemu", QemuBackend), ("vagrant", VagrantBackend)])
def test_registry_selects_vm_backends_for_backend_name(
    backend_name: str,
    backend_class: type[Backend],
) -> None:
    backend = Backend({"BACKEND": backend_name, "VAGRANT_PROVIDER": "virtualbox", "VAGRANT_BOX": "opensuse"})

    assert isinstance(backend, backend_class)
    assert backend.variables["QEMURAM"] == DEFAULT_QEMURAM
    assert backend.variables["QEMUCPUS"] == DEFAULT_QEMUCPUS


def test_qemu_defaults_reach_smp_memory_and_numa() -> None:
    backend = QemuBackend({})

    assert QemuBuilder().with_smp(backend.variables).params == ["-smp", str(DEFAULT_QEMUCPUS)]

    memory = QemuBuilder()
    backend._add_base_hardware(memory)
    assert memory.params == ["-m", str(DEFAULT_QEMURAM)]

    numa = QemuBuilder().with_numa({**backend.variables, "QEMU_NUMA": 1})
    assert numa.params == [
        "-object",
        f"memory-backend-ram,size={DEFAULT_QEMURAM}m,id=m0",
        "-numa",
        "node,nodeid=0,memdev=m0,cpus=0",
    ]


def test_qemu_default_ram_reaches_balloon(mocker) -> None:
    backend = QemuBackend({"QEMU_BALLOON_TARGET": 512})
    command = mocker.patch.object(backend, "handle_qmp_command", return_value={})

    backend.deflate_balloon()

    command.assert_called_once_with(
        {"execute": "balloon", "arguments": {"value": DEFAULT_QEMURAM * 1_048_576}},
        fatal=True,
    )


@pytest.mark.parametrize(
    ("provider", "expected_lines"),
    [
        ("virtualbox", ["    v.memory = 1024", "    v.cpus = 1"]),
        ("libvirt", ["    libvirt.memory = 1024", "    libvirt.cpus = 1"]),
    ],
)
def test_vagrant_defaults_reach_the_vagrantfile(provider: str, expected_lines: list[str]) -> None:
    backend = VagrantBackend({"VAGRANT_PROVIDER": provider, "VAGRANT_BOX": "opensuse"})
    contents = backend.vagrantfile.read_text(encoding="utf-8")

    for line in expected_lines:
        assert line in contents
