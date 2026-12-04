# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Backend command surface of the sshVirtsh consoles."""

from __future__ import annotations

from os_autoinst import log
from os_autoinst.console.virsh_errors import SshVirtshError

MIN_CMD_OUTPUT_PARTS = 3


class VirshCommandMixin:
    """Commands, retries and serial-grab delegation from consoles/sshVirtsh.pm."""

    def run_cmd(self, cmd: str, domain: str = "default", **kwargs: object) -> object:
        """Run cmd on the hypervisor host through the backend over SSH."""
        run_ssh_cmd = self._backend_method("run_ssh_cmd")
        credentials = self.get_ssh_credentials(domain)
        return run_ssh_cmd(cmd, **credentials, **kwargs)

    def _backend_method(self, name: str) -> object:
        """Return one backend method, refusing to continue without a usable backend."""
        backend = self.backend
        if backend is None:
            msg = "No backend available to run svirt console operations"
            raise SshVirtshError(msg)
        method = getattr(backend, name, None)
        if not callable(method):
            msg = f"Backend does not support {name}"
            raise SshVirtshError(msg)
        return method

    def run_cmd_retrying_on_timeouts(self, command: str, *args: object, **kwargs: object) -> object:
        """Run command, retrying with a fresh connection after a timeout."""
        attempts = int(self.variables.get("SVIRT_ASSET_DOWNLOAD_ATTEMPTS", 1))
        return self._retry_run_cmd(command, attempts, 1, args, kwargs)

    def _retry_run_cmd(
        self,
        command: str,
        attempts: int,
        attempt: int,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> object:
        """Run one attempt, retrying on a timeout until attempts are exhausted."""
        try:
            return self.run_cmd(command, *args, **kwargs)
        except Exception as exc:
            if attempt >= attempts or "LIBSSH2_ERROR_TIMEOUT" not in str(exc):
                raise
            next_attempt = attempt + 1
            log.diag(f"Retrying '{command}' after running into timeout (attempt {next_attempt} of {attempts})")
            self._backend_method("close_ssh_connections")()
            return self._retry_run_cmd(command, attempts, next_attempt, args, kwargs)

    def get_cmd_output(self, cmd: str, args: dict[str, object] | None = None) -> object:
        """Run command and return its stdout or stdout and stderr."""
        params = args or {}
        run_ssh_cmd = self._backend_method("run_ssh_cmd")
        credentials = self.get_ssh_credentials(str(params.get("domain", "default")))
        ret = run_ssh_cmd(cmd, **credentials, timeout=params.get("timeout"), wantarray=True)
        if not isinstance(ret, (list, tuple)) or len(ret) < MIN_CMD_OUTPUT_PARTS:
            msg = f"Unexpected run_ssh_cmd result for '{cmd}': {ret!r}"
            raise SshVirtshError(msg)
        stdout, stderr = ret[1], ret[2]
        return [stdout, stderr] if params.get("wantarray") else stdout

    def attach_to_running(self, args: object = None) -> None:
        """Attach to an already running VM."""
        name = args.get("name") if isinstance(args, dict) else args
        if name:
            self.name = str(name)
        self._backend_method("start_serial_grab")(self.name)
        stop_vm_arg = args.get("stop_vm") if isinstance(args, dict) else False
        if not stop_vm_arg:
            self.variables["SVIRT_KEEP_VM_RUNNING"] = 1

    def stop_vm(self) -> None:
        """Stop VM via backend."""
        self._backend_method("do_stop_vm_svirt")()

    def virsh(self) -> str:
        """Return the virsh command prefix including a remote VMM connection."""
        command = "virsh"
        remote = self.variables.get("VMWARE_REMOTE_VMM")
        if remote:
            command = f"{command} {remote}"
        return command

    def start_serial_grab(self) -> None:
        """Start serial grab on backend."""
        self._backend_method("start_serial_grab")(self.name)

    def stop_serial_grab(self) -> None:
        """Stop serial grab on backend."""
        self._backend_method("stop_serial_grab")(self.name)
