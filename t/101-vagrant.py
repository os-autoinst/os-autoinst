# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the Python Vagrant backend, matching t/33-vagrant.t."""

from __future__ import annotations

import types

import pytest

from os_autoinst.backend import vagrant
from os_autoinst.backend.base import Backend
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.vagrant import VagrantBackend

DEFAULT_CREDENTIALS = {
    "hostname": "localhost",
    "username": "vagrant",
    "password": "vagrant",
    "port": 22,
}


class FakeRun:
    """Stand in for subprocess.run and record every command line."""

    def __init__(self, results):
        """Store the scripted results and start with no recorded calls."""
        self.results = list(results)
        self.calls = []

    def __call__(self, argv, **kwargs):
        """Record one command call and return the next scripted result."""
        self.calls.append((list(argv), kwargs))
        retval, stdout, stderr = self.results.pop(0)
        return types.SimpleNamespace(returncode=retval, stdout=stdout, stderr=stderr)


class RecordingRegistry:
    """Record add_console calls instead of building a console."""

    def __init__(self):
        """Start with no recorded console registrations."""
        self.calls = []

    def add_console(self, name, args, class_name="consoles::console"):
        """Record one console registration."""
        self.calls.append((name, args, class_name))


def install_run(monkeypatch, results):
    fake = FakeRun(results)
    monkeypatch.setattr(vagrant.subprocess, "run", fake)
    return fake


def make_backend(monkeypatch, registry=None, **overrides):
    variables = {
        "VAGRANT_PROVIDER": "libvirt",
        "VAGRANT_BOX": "foobar",
        "QEMUCPUS": 1,
        "QEMURAM": 1024,
    }
    variables.update(overrides)
    monkeypatch.setattr(vagrant.random, "randrange", lambda _limit: 0)
    return VagrantBackend(variables, registry=registry)


def test_vagrantfile_for_libvirt(monkeypatch):
    backend = make_backend(monkeypatch, QEMUCPUS=3, QEMURAM=3072)
    assert backend.provider == "libvirt"
    assert backend.box_name == "foobar"
    assert backend.libvirt_pool_name == "vagrant0"
    assert backend.libvirt_storage_pool_path == backend.vagrant_cwd / "pool"
    assert backend.vagrantfile.read_text(encoding="utf-8") == (
        'Vagrant.configure("2") do |config|\n'
        '  config.vm.box = "foobar"\n'
        '  config.vm.synced_folder ".", "/vagrant", disabled: true\n'
        "  config.vm.provider :libvirt do |libvirt|\n"
        "    libvirt.cpus = 3\n"
        "    libvirt.memory = 3072\n"
        '    libvirt.storage_pool_name = "vagrant0"\n'
        "  end\n"
        "end\n"
    )


def test_vagrantfile_for_virtualbox(monkeypatch):
    backend = make_backend(monkeypatch, VAGRANT_PROVIDER="virtualbox", VAGRANT_BOX="barBaz", QEMUCPUS=18, QEMURAM=2042)
    assert backend.libvirt_pool_name is None
    assert backend.vagrantfile.read_text(encoding="utf-8") == (
        'Vagrant.configure("2") do |config|\n'
        '  config.vm.box = "barBaz"\n'
        '  config.vm.synced_folder ".", "/vagrant", disabled: true\n'
        '  config.vm.provider "virtualbox" do |v|\n'
        "    v.memory = 2042\n"
        "    v.cpus = 18\n"
        "  end\n"
        "end\n"
    )


def test_vagrantfile_with_box_url(monkeypatch):
    url = "http://download.opensuse.org/distribution/leap/15.2/appliances/boxes/Leap-15.2.x86_64.json"
    backend = make_backend(monkeypatch, VAGRANT_BOX="Leap-15.2.x86_64", VAGRANT_BOX_URL=url)
    assert backend.box_url == url
    assert backend.vagrantfile.read_text(encoding="utf-8") == (
        'Vagrant.configure("2") do |config|\n'
        '  config.vm.box = "Leap-15.2.x86_64"\n'
        f'  config.vm.box_url = "{url}"\n'
        '  config.vm.synced_folder ".", "/vagrant", disabled: true\n'
        "  config.vm.provider :libvirt do |libvirt|\n"
        "    libvirt.cpus = 1\n"
        "    libvirt.memory = 1024\n"
        '    libvirt.storage_pool_name = "vagrant0"\n'
        "  end\n"
        "end\n"
    )


def test_provider_is_required(monkeypatch):
    with pytest.raises(BackendError, match="Need variable 'VAGRANT_PROVIDER'"):
        VagrantBackend({"VAGRANT_BOX": "foobar"})


def test_box_is_required(monkeypatch):
    with pytest.raises(BackendError, match="Need variable 'VAGRANT_BOX'"):
        VagrantBackend({"VAGRANT_PROVIDER": "libvirt"})


def test_unknown_provider_dies(monkeypatch):
    with pytest.raises(BackendError, match="got an unknown vagrant provider superVirt"):
        make_backend(monkeypatch, VAGRANT_PROVIDER="superVirt")


def test_local_box_needs_assetdir(monkeypatch):
    with pytest.raises(BackendError, match="Need variable 'VAGRANT_ASSETDIR' when using local vagrant boxes"):
        make_backend(monkeypatch, VAGRANT_BOX="/foobar")


def test_local_box_assetdir_must_open(monkeypatch):
    missing = "/foo/bar/baz/duitraen/dont/create/this/folder/16"
    with pytest.raises(BackendError, match=f"Could not opendir {missing}"):
        make_backend(monkeypatch, VAGRANT_BOX="/foobar", VAGRANT_ASSETDIR=missing)


def test_local_box_must_exist(monkeypatch, tmp_path):
    with pytest.raises(BackendError, match=f"File {tmp_path}/foobar does not exist"):
        make_backend(monkeypatch, VAGRANT_BOX="/foobar", VAGRANT_ASSETDIR=tmp_path)


def test_local_box_resolves_to_absolute_path(monkeypatch, tmp_path):
    box_file = tmp_path / "Tumbleweed.box"
    box_file.touch()
    backend = make_backend(monkeypatch, VAGRANT_BOX="/Tumbleweed.box", VAGRANT_ASSETDIR=tmp_path)
    assert backend.box_name == str(box_file)
    assert f'  config.vm.box = "{box_file}"\n' in backend.vagrantfile.read_text(encoding="utf-8")


def test_get_ssh_credentials_defaults(monkeypatch):
    backend = make_backend(monkeypatch)
    fake = install_run(monkeypatch, [(0, "", "")])
    assert backend.get_ssh_credentials() == DEFAULT_CREDENTIALS
    assert fake.calls[0][0] == ["vagrant", "ssh-config"]
    assert fake.calls[0][1]["timeout"] == vagrant.ONE_MINUTE


def test_get_ssh_credentials_parses_the_config(monkeypatch):
    backend = make_backend(monkeypatch)
    stdout = (
        "Host default\n"
        "  HostName 192.168.122.9\n"
        "  User foobar\n"
        "  Port 2328\n"
        "  UserKnownHostsFile /dev/null\n"
        "  StrictHostKeyChecking no\n"
        "  PasswordAuthentication no\n"
        "  IdentityFile /home/dan/tmp/.vagrant/machines/default/libvirt/private_key\n"
        "  IdentitiesOnly yes\n"
        "  LogLevel FATAL\n\n"
    )
    install_run(monkeypatch, [(0, stdout, "")])
    assert backend.get_ssh_credentials() == {
        "hostname": "192.168.122.9",
        "username": "foobar",
        "password": "vagrant",
        "port": 2328,
    }


def test_get_ssh_credentials_fails_on_a_failed_command(monkeypatch):
    backend = make_backend(monkeypatch)
    install_run(monkeypatch, [(1, "", "")])
    with pytest.raises(BackendError, match="obtaining the ssh config failed!"):
        backend.get_ssh_credentials()


def test_run_vagrant_command_appends_machine_readable_and_defaults_timeout(monkeypatch):
    backend = make_backend(monkeypatch)
    fake = install_run(monkeypatch, [(0, "", "")])
    assert backend.run_vagrant_command({"cmd": "halt"}) == {"retval": 0, "stdout": "", "stderr": ""}
    argv, kwargs = fake.calls[0]
    assert argv == ["vagrant", "halt", "--machine-readable"]
    assert kwargs["cwd"] == backend.vagrant_cwd
    assert kwargs["timeout"] == vagrant.ONE_MINUTE


def test_run_cmd_invokes_vagrant_ssh(monkeypatch):
    backend = make_backend(monkeypatch)
    fake = install_run(monkeypatch, [(0, 'NAME="openSUSE Tumbleweed"\n', "")])
    assert backend.run_cmd("cat /etc/os-release") == 'NAME="openSUSE Tumbleweed"'
    assert fake.calls[0][0] == ["vagrant", "ssh", "--", "cat", "/etc/os-release"]


def test_do_start_vm_creates_the_pool_and_the_ssh_console(monkeypatch):
    registry = RecordingRegistry()
    backend = make_backend(monkeypatch, registry=registry)
    fake = install_run(monkeypatch, [(0, "", ""), (0, "", ""), (0, "", "")])
    assert backend.do_start_vm() == {}
    assert [call[0] for call in fake.calls] == [
        [
            "virsh",
            "pool-create-as",
            "--target",
            str(backend.libvirt_storage_pool_path),
            "--name",
            "vagrant0",
            "--type",
            "dir",
        ],
        ["vagrant", "up", "--machine-readable", "--provider", "libvirt"],
        ["vagrant", "ssh-config"],
    ]
    assert fake.calls[1][1]["timeout"] == vagrant.DEFAULT_UP_TIMEOUT
    assert fake.calls[2][1]["timeout"] == vagrant.ONE_MINUTE
    assert registry.calls == [("vagrant-ssh", DEFAULT_CREDENTIALS, "ssh-serial")]


def test_do_start_vm_dies_when_the_pool_cannot_be_created(monkeypatch):
    backend = make_backend(monkeypatch)
    install_run(monkeypatch, [(1, "fooStdout", "barStderr")])
    with pytest.raises(BackendError, match="Create libvirt storage pool failed with exit code: 1") as excinfo:
        backend.do_start_vm()
    assert "fooStdout" in str(excinfo.value)
    assert "barStderr" in str(excinfo.value)


def test_do_start_vm_accepts_an_existing_pool(monkeypatch):
    backend = make_backend(monkeypatch)
    stderr = (
        "error: Failed to create pool vagrant0\n"
        "error: operation failed: pool 'vagrant0' already exists with uuid "
        "0ad1d63e-a52f-4524-8b33-b20cca52d57b\n\n"
    )
    fake = install_run(monkeypatch, [(1, "", stderr), (0, "", ""), (0, "", "")])
    backend.do_start_vm()
    assert len(fake.calls) == 3


def test_do_start_vm_dies_when_vagrant_up_fails(monkeypatch):
    backend = make_backend(monkeypatch)
    install_run(monkeypatch, [(0, "", ""), (1, "fooStdout", "barStderr")])
    with pytest.raises(BackendError, match="Failed to execute vagrant up") as excinfo:
        backend.do_start_vm()
    assert "fooStdout" in str(excinfo.value)
    assert "barStderr" in str(excinfo.value)


def test_do_start_vm_skips_virsh_for_virtualbox(monkeypatch):
    backend = make_backend(monkeypatch, VAGRANT_PROVIDER="virtualbox")
    fake = install_run(monkeypatch, [(0, "", ""), (0, "", "")])
    backend.do_start_vm()
    assert [call[0] for call in fake.calls] == [
        ["vagrant", "up", "--machine-readable", "--provider", "virtualbox"],
        ["vagrant", "ssh-config"],
    ]


def test_do_stop_vm_skips_the_libvirt_pool_for_virtualbox(monkeypatch):
    backend = make_backend(monkeypatch, VAGRANT_PROVIDER="virtualbox", VAGRANT_BOX="baz")
    fake = install_run(monkeypatch, [(0, "", ""), (0, "", ""), (0, "", "")])
    backend.do_stop_vm()
    assert [call[0] for call in fake.calls] == [
        ["vagrant", "halt", "--machine-readable"],
        ["vagrant", "destroy", "--machine-readable", "-f"],
        ["vagrant", "box", "--machine-readable", "remove", "-af", "--provider", "virtualbox", "baz"],
    ]


def test_do_stop_vm_removes_the_box_and_the_libvirt_pool(monkeypatch):
    backend = make_backend(monkeypatch)
    fake = install_run(monkeypatch, [(0, "", ""), (0, "", ""), (0, "", ""), (0, "", "")])
    backend.do_stop_vm()
    assert [call[0] for call in fake.calls] == [
        ["vagrant", "halt", "--machine-readable"],
        ["vagrant", "destroy", "--machine-readable", "-f"],
        ["vagrant", "box", "--machine-readable", "remove", "-af", "--provider", "libvirt", "foobar"],
        ["virsh", "pool-destroy", "vagrant0"],
    ]


def test_do_stop_vm_warns_when_vagrant_halt_fails(monkeypatch):
    backend = make_backend(monkeypatch, VAGRANT_PROVIDER="virtualbox")
    install_run(monkeypatch, [(1, "", ""), (0, "", ""), (0, "", "")])
    warnings = []
    monkeypatch.setattr(vagrant.log, "fctwarn", warnings.append)
    backend.do_stop_vm()
    assert warnings == ["vagrant: failed to execute vagrant halt, got 1,\n\n"]


def test_do_stop_vm_warns_when_destroy_fails(monkeypatch):
    backend = make_backend(monkeypatch, VAGRANT_PROVIDER="virtualbox")
    install_run(monkeypatch, [(0, "", ""), (1, "", ""), (0, "", "")])
    warnings = []
    monkeypatch.setattr(vagrant.log, "fctwarn", warnings.append)
    backend.do_stop_vm()
    assert warnings == ["vagrant: failed to destroy the vagrant VM, got:\n\n"]


def test_do_stop_vm_warns_when_box_removal_fails(monkeypatch):
    backend = make_backend(monkeypatch, VAGRANT_PROVIDER="virtualbox")
    install_run(monkeypatch, [(0, "", ""), (0, "", ""), (1, "", "")])
    warnings = []
    monkeypatch.setattr(vagrant.log, "fctwarn", warnings.append)
    backend.do_stop_vm()
    assert warnings == ["vagrant: failed to destroy the vagrant box foobar, got:\n\n"]


def test_do_stop_vm_warns_when_the_pool_destroy_fails(monkeypatch):
    backend = make_backend(monkeypatch)
    install_run(monkeypatch, [(0, "", ""), (0, "", ""), (0, "", ""), (3, "", "")])
    warnings = []
    monkeypatch.setattr(vagrant.log, "fctwarn", warnings.append)
    backend.do_stop_vm()
    assert warnings == ["vagrant: failed to destroy the libvirt storage pool vagrant0, got 3\n\n"]


def test_is_shutdown_reports_the_status(monkeypatch):
    backend = make_backend(monkeypatch)
    running = (
        "1623931306,default,metadata,provider,libvirt\n"
        "1623931306,default,provider-name,libvirt\n"
        "1623931306,default,state,running\n"
    )
    shutoff = "1623931749,default,state,shutoff\n"
    not_created = "1623931891,default,state,not_created\n"
    fake = install_run(monkeypatch, [(0, running, ""), (0, shutoff, ""), (0, not_created, "")])
    assert backend.is_shutdown() is False
    assert backend.is_shutdown() is True
    assert backend.is_shutdown() is True
    assert [call[1]["timeout"] for call in fake.calls] == [5, 5, 5]


def test_can_handle_and_stop_serial_grab_are_noops(monkeypatch):
    backend = make_backend(monkeypatch)
    assert backend.can_handle() is None
    assert backend.stop_serial_grab() is None


def test_check_socket_calls_the_base_class(monkeypatch):
    backend = make_backend(monkeypatch)

    def fake_check_socket(self, handle, *, write=False):
        return {"handle": handle, "write": write}

    monkeypatch.setattr(Backend, "check_socket", fake_check_socket)
    assert backend.check_socket("16", write=True) == {"handle": "16", "write": True}


def test_backend_selects_vagrant_from_the_backend_variable(monkeypatch):
    monkeypatch.setattr(vagrant.random, "randrange", lambda _limit: 0)
    selected = Backend({"BACKEND": "vagrant", "VAGRANT_PROVIDER": "virtualbox", "VAGRANT_BOX": "baz"})
    assert isinstance(selected, VagrantBackend)
