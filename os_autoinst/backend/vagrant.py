# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vagrant backend mirroring backend/vagrant.pm."""

from __future__ import annotations

import random
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, cast

from os_autoinst import log
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.virt import VirtBackend

if TYPE_CHECKING:
    from os_autoinst.console.registry import ConsoleRegistry

__all__ = ["VagrantBackend"]

ONE_MINUTE = 60
DEFAULT_UP_TIMEOUT = 300
POOL_NAME_LIMIT = 100_000
SHUTDOWN_STATES = re.compile(r"default,state,(?:shutoff|not_created|poweroff)")
POOL_EXISTS = r"pool '{}' already exists with uuid"


def _run(argv: list[str], *, cwd: Path | None = None, timeout: float | None = None) -> dict[str, object]:
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        argv, cwd=cwd, input="", capture_output=True, text=True, timeout=timeout, check=False
    )
    return {"retval": result.returncode, "stdout": result.stdout, "stderr": result.stderr}


class VagrantBackend(VirtBackend):
    """Backend driving a Vagrant box through the vagrant CLI."""

    def __init__(
        self,
        variables: dict[str, object] | None = None,
        *,
        registry: ConsoleRegistry | None = None,
    ) -> None:
        """Write the Vagrantfile and resolve the configured box."""
        super().__init__(variables, registry=registry)
        self._vagrant_dir = tempfile.TemporaryDirectory()
        self.vagrant_cwd = Path(self._vagrant_dir.name)
        self.up_timeout = self.variables.get("VAGRANT_UP_TIMEOUT", DEFAULT_UP_TIMEOUT)
        self.provider = str(self._required("VAGRANT_PROVIDER"))
        self.box_name = str(self._required("VAGRANT_BOX"))
        self.box_url = self.variables.get("VAGRANT_BOX_URL")
        self._resolve_local_box()
        self.libvirt_pool_name: str | None = None
        self._write_vagrantfile()

    def _required(self, name: str, suffix: str = "") -> object:
        value = self.variables.get(name)
        if value is None:
            msg = f"Need variable '{name}'{suffix}"
            raise BackendError(msg)
        return value

    def _resolve_local_box(self) -> None:
        if not self.box_name.startswith("/"):
            return
        asset_dir = str(self._required("VAGRANT_ASSETDIR", " when using local vagrant boxes"))
        try:
            list(Path(asset_dir).iterdir())
        except OSError as err:
            msg = f"Could not opendir {asset_dir}: {err.strerror}"
            raise BackendError(msg) from err
        box_path = Path(f"{asset_dir}{self.box_name}").resolve()
        if not box_path.exists():
            msg = f"File {box_path} does not exist"
            raise BackendError(msg)
        self.box_name = str(box_path)

    def _write_vagrantfile(self) -> None:
        contents = f'Vagrant.configure("2") do |config|\n  config.vm.box = "{self.box_name}"\n'
        if self.box_url is not None:
            contents += f'  config.vm.box_url = "{self.box_url}"\n'
        contents += '  config.vm.synced_folder ".", "/vagrant", disabled: true\n'
        contents += self._provider_config()
        contents += "end\n"
        self.vagrant_cwd.mkdir(parents=True, exist_ok=True)
        self.vagrantfile = self.vagrant_cwd / "Vagrantfile"
        log.diag(f"Writing Vagrantfile to {self.vagrantfile}")
        self.vagrantfile.write_text(contents, encoding="utf-8")

    def _provider_config(self) -> str:
        if self.provider == "virtualbox":
            return (
                '  config.vm.provider "virtualbox" do |v|\n'
                f"    v.memory = {self.variables.get('QEMURAM', '')}\n"
                f"    v.cpus = {self.variables.get('QEMUCPUS', '')}\n"
                "  end\n"
            )
        if self.provider == "libvirt":
            self.libvirt_storage_pool_path = self.vagrant_cwd / "pool"
            self.libvirt_storage_pool_path.mkdir()
            pool_number = random.randrange(POOL_NAME_LIMIT)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
            self.libvirt_pool_name = f"vagrant{pool_number}"
            return (
                "  config.vm.provider :libvirt do |libvirt|\n"
                f"    libvirt.cpus = {self.variables.get('QEMUCPUS', '')}\n"
                f"    libvirt.memory = {self.variables.get('QEMURAM', '')}\n"
                f'    libvirt.storage_pool_name = "{self.libvirt_pool_name}"\n'
                "  end\n"
            )
        msg = f"got an unknown vagrant provider {self.provider}"
        raise BackendError(msg)

    def run_vagrant_command(self, args: dict[str, object]) -> dict[str, object]:
        """Run one vagrant command in the generated project directory."""
        argv = ["vagrant", str(args["cmd"])]
        if not args.get("not_machine_readable"):
            argv.append("--machine-readable")
        extra_args = args.get("extra_args")
        if extra_args is not None:
            argv.extend(str(arg) for arg in cast("list[object]", extra_args))
        timeout = args.get("timeout")
        if timeout is None:
            timeout = ONE_MINUTE
        log.diag(f"Invoking vagrant command: {' '.join(argv)}")
        return _run(argv, cwd=self.vagrant_cwd, timeout=timeout)

    def get_ssh_credentials(self) -> dict[str, object]:
        """Parse the credentials from ``vagrant ssh-config``."""
        result = self.run_vagrant_command({"cmd": "ssh-config", "not_machine_readable": True})
        if result["retval"] != 0:
            msg = "obtaining the ssh config failed!"
            raise BackendError(msg)
        stdout = str(result["stdout"])
        credentials: dict[str, object] = {
            "hostname": "localhost",
            "username": "vagrant",
            "password": "vagrant",
            "port": 22,
        }
        if match := re.search(r"\w*HostName (.*)", stdout):
            credentials["hostname"] = match.group(1)
        if match := re.search(r"\w*User (.*)", stdout):
            credentials["username"] = match.group(1)
        if match := re.search(r"\w*Port (\d+)", stdout):
            credentials["port"] = int(match.group(1))
        return credentials

    def _create_libvirt_pool(self) -> None:
        argv = [
            "virsh",
            "pool-create-as",
            "--target",
            str(self.libvirt_storage_pool_path),
            "--name",
            str(self.libvirt_pool_name),
            "--type",
            "dir",
        ]
        result = _run(argv)
        if result["retval"] == 0:
            return
        if re.search(POOL_EXISTS.format(self.libvirt_pool_name), str(result["stderr"])):
            return
        msg = (
            f"Create libvirt storage pool failed with exit code: {result['retval']}\n, "
            f"{result['stdout']}\n, {result['stderr']}\n"
        )
        raise BackendError(msg)

    def do_start_vm(self, *_args: object) -> dict[str, object]:
        """Create the libvirt pool, run ``vagrant up`` and add the SSH console."""
        if self.libvirt_pool_name is not None:
            self._create_libvirt_pool()
        args = {"cmd": "up", "extra_args": ["--provider", self.provider], "timeout": self.up_timeout}
        result = self.run_vagrant_command(args)
        if result["retval"] != 0:
            msg = f"Failed to execute vagrant up, got:\n{result['stdout']}\n\n{result['stderr']}\n"
            raise BackendError(msg)
        self.console_registry.add_console("vagrant-ssh", self.get_ssh_credentials(), class_name="ssh-serial")
        return {}

    def _destroy_libvirt_pool(self) -> None:
        result = _run(["virsh", "pool-destroy", str(self.libvirt_pool_name)])
        if result["retval"] != 0:
            log.fctwarn(
                f"vagrant: failed to destroy the libvirt storage pool {self.libvirt_pool_name}, "
                f"got {result['retval']}\n{result['stdout']}\n{result['stderr']}"
            )

    def do_stop_vm(self, *_args: object) -> None:
        """Halt and destroy the VM, then remove the box and the libvirt pool."""
        result = self.run_vagrant_command({"cmd": "halt"})
        if result["retval"] != 0:
            log.fctwarn(
                f"vagrant: failed to execute vagrant halt, got {result['retval']},\n"
                f"{result['stdout']}\n{result['stderr']}"
            )
        result = self.run_vagrant_command({"cmd": "destroy", "extra_args": ["-f"]})
        if result["retval"] != 0:
            log.fctwarn(f"vagrant: failed to destroy the vagrant VM, got:\n{result['stdout']}\n{result['stderr']}")
        extra_args = ["remove", "-af", "--provider", self.provider, self.box_name]
        result = self.run_vagrant_command({"cmd": "box", "extra_args": extra_args})
        if result["retval"] != 0:
            log.fctwarn(
                f"vagrant: failed to destroy the vagrant box {self.box_name}, "
                f"got:\n{result['stdout']}\n{result['stderr']}"
            )
        if self.libvirt_pool_name is not None:
            self._destroy_libvirt_pool()

    def run_cmd(self, cmd: str) -> str:
        """Run a command inside the VM through ``vagrant ssh``."""
        args = {"cmd": "ssh", "not_machine_readable": True, "extra_args": ["--", *cmd.split(" ")]}
        result = self.run_vagrant_command(args)
        return str(result["stdout"]).removesuffix("\n")

    def can_handle(self, *_args: object) -> None:
        """Do nothing; vagrant cannot handle optional backend features."""

    def is_shutdown(self, *_args: object) -> bool:
        """Return whether ``vagrant status`` reports a stopped machine."""
        result = self.run_vagrant_command({"cmd": "status", "timeout": 5})
        return SHUTDOWN_STATES.search(str(result["stdout"])) is not None

    def check_socket(self, handle: object, *, write: bool = False) -> bool:
        """Delegate socket checking to the base backend."""
        return super().check_socket(handle, write=write)

    def stop_serial_grab(self, *_args: object) -> None:
        """Do nothing; vagrant does not grab a serial line."""
