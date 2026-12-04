# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""IPMI backend mirroring backend/ipmi.pm."""

from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time
from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst.backend.base import Backend
from os_autoinst.backend.errors import BackendError

if TYPE_CHECKING:
    from os_autoinst.console.registry import ConsoleRegistry

DEFAULT_OPTIONS = "-I lanplus"
MASKED = "[masked]"
DELL_SLEEP_S = 4
RETRY_SLEEP_S = 4
RESTART_HOST_TRIES = 3
POWER_POLL_SLEEP_S = 3
MC_RESET_FAILURE_SLEEP_S = 3
MC_RESET_MAX_TRIES = 5
MC_RESET_SLEEP_TIME_S = 10
MC_RESET_TIMEOUT = 60
MC_RESET_PING_COUNT = 1
MC_RESET_IPMI_TRIES = 3
SOL_CONSOLE_CLASS = "consoles::sshXtermIPMI"

_sleep = time.sleep


def perl_true(value: object) -> bool:
    """Return the truth value Perl gives a job variable."""
    return value is not None and value not in {"", "0", 0}


def variable_int(variables: dict[str, object], name: str, default: int) -> int:
    """Return a job variable as an integer, falling back to the default when undefined."""
    value = variables.get(name)
    return default if value is None else int(str(value))


def perl_split(text: str) -> list[str]:
    """Split on single spaces the way Perl's `split / /` does."""
    parts = text.split(" ")
    while parts and not parts[-1]:
        parts.pop()
    return parts


class IpmiBackend(Backend):
    """Power control and serial console for a machine reached over IPMI."""

    def __init__(
        self,
        variables: dict[str, object] | None = None,
        *,
        registry: ConsoleRegistry | None = None,
    ) -> None:
        """Require the worker hostname and initialise the backend."""
        vars_dict = variables if variables is not None else {}
        if not vars_dict.get("WORKER_HOSTNAME"):
            msg = "Need variable WORKER_HOSTNAME"
            raise BackendError(msg)
        super().__init__(vars_dict, registry=registry)

    def ipmi_cmdline(self) -> list[str]:
        """Return the `ipmitool` command prefix with the credentials."""
        for name in ("HOSTNAME", "USER", "PASSWORD"):
            if not self.variables.get(f"IPMI_{name}"):
                msg = f"Need variable IPMI_{name}"
                raise BackendError(msg)
        options = self.variables.get("IPMI_OPTIONS")
        if options is None:
            options = DEFAULT_OPTIONS
        return [
            "ipmitool",
            *perl_split(str(options)),
            "-H",
            str(self.variables["IPMI_HOSTNAME"]),
            "-U",
            str(self.variables["IPMI_USER"]),
            "-P",
            str(self.variables["IPMI_PASSWORD"]),
        ]

    def ipmitool(self, cmd: str, *, tries: int = 1) -> str:
        """Run one `ipmitool` command, retrying it and masking the password on error."""
        argv = [*self.ipmi_cmdline(), *perl_split(cmd)]
        stdout = stderr = ""
        returncode = 1
        for _attempt in range(tries):
            completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
                argv, check=False, capture_output=True, text=True, errors="replace"
            )
            stdout, stderr, returncode = completed.stdout, completed.stderr, completed.returncode
            if returncode == 0:
                self.dell_sleep()
                break
            _sleep(RETRY_SLEEP_S)
        stdout, stderr = stdout.removesuffix("\n"), stderr.removesuffix("\n")
        if returncode != 0:
            password = str(self.variables["IPMI_PASSWORD"])
            masked = " ".join(MASKED if part == password else part for part in argv)
            msg = f"{masked}: {stderr}"
            raise BackendError(msg)
        log.diag(f"IPMI: {stdout}")
        return stdout

    def dell_sleep(self) -> None:
        """Wait the DELL BMCs need after a command."""
        if self.variables.get("IPMI_HW", "") == "dell":
            _sleep(DELL_SLEEP_S)

    def restart_host(self) -> bool:
        """Power the host off until the BMC reports it off, then power it on."""
        tries = RESTART_HOST_TRIES
        if "is off" not in self.ipmitool("chassis power status", tries=tries):
            self.ipmitool("chassis power off")
            for _attempt in range(tries + 1):
                _sleep(POWER_POLL_SLEEP_S)
                if "is off" in self.ipmitool("chassis power status", tries=tries):
                    break
                self.ipmitool("chassis power off")
        self.ipmitool("chassis power on")
        for _attempt in range(tries + 1):
            _sleep(POWER_POLL_SLEEP_S)
            if "is on" in self.ipmitool("chassis power status", tries=tries):
                break
            self.ipmitool("chassis power on")
        return True

    def do_start_vm(self, *_args: object) -> dict[str, object]:
        """Reset the main board if asked, check the MC and register the SOL console."""
        if perl_true(self.variables.get("IPMI_BACKEND_MC_RESET")):
            self.do_mc_reset()
        self.get_mc_status()
        if not perl_true(self.variables.get("IPMI_DO_NOT_RESTART_HOST")):
            self.restart_host()
        self.truncate_serial_file()
        persistent = bool(variable_int(self.variables, "IPMI_SOL_PERSISTENT_CONSOLE", 1))
        self.console_registry.add_console(
            "sol",
            {
                "persistent": persistent,
                "log": self.variables.get("HARDWARE_CONSOLE_LOG", 0),
            },
            class_name=SOL_CONSOLE_CLASS,
            persistent=persistent,
        )
        self.console_registry.attach(self)
        return {}

    def do_stop_vm(self, *_args: object) -> dict[str, object]:
        """Power the host off and deactivate the SOL console."""
        if not perl_true(self.variables.get("IPMI_DO_NOT_POWER_OFF")):
            self.ipmitool("chassis power off")
        if "sol" in self.console_registry.names():
            self.deactivate_console({"testapi_console": "sol"})
        return {}

    def is_shutdown(self, *_args: object) -> bool:
        """Return whether the BMC reports the host as powered off."""
        return "is off" in self.ipmitool("chassis power status", tries=3)

    def check_socket(self, handle: object, *, write: bool = False) -> bool:
        """Handle the command pipe; the python base has no ssh serial grab to check first."""
        return super().check_socket(handle, write=write)

    def get_mc_status(self) -> None:
        """Log the MC guid and info and run the selftest unless it is skipped."""
        self.ipmitool("mc guid")
        self.ipmitool("mc info")
        if not perl_true(self.variables.get("IPMI_SKIP_SELFTEST")):
            self.ipmitool("mc selftest")

    def do_mc_reset(self) -> None:
        """Reset the management controller and wait until IPMI answers again."""
        if "sol" in self.console_registry.names():
            log.diag("Before doing mc reset, sol console exists, so cleanup it")
            self.console("sol").reset()
            log.diag("sol console reset done")
            self.deactivate_console({"testapi_console": "sol"})
            log.diag("deactivate console sol done")
        max_tries = variable_int(self.variables, "IPMI_MC_RESET_MAX_TRIES", MC_RESET_MAX_TRIES)
        for _attempt in range(max_tries):
            try:
                self.ipmitool("mc reset cold")
            except (BackendError, OSError) as err:
                log.diag(f"IPMI mc reset failure: {err}")
                _sleep(MC_RESET_FAILURE_SLEEP_S)
                continue
            log.diag("IPMI mc reset success, waiting some seconds before trying to connect again")
            _sleep(variable_int(self.variables, "IPMI_MC_RESET_SLEEP_TIME_S", MC_RESET_SLEEP_TIME_S))
            log.diag("sleep period ends, probing connection with ping")
            count = 0
            timeout = variable_int(self.variables, "IPMI_MC_RESET_TIMEOUT", MC_RESET_TIMEOUT)
            ping_count = variable_int(self.variables, "IPMI_MC_RESET_PING_COUNT", MC_RESET_PING_COUNT)
            ping_cmd = f"ping -c{ping_count} '{self.variables['IPMI_HOSTNAME']}'"
            ipmi_tries = variable_int(self.variables, "IPMI_MC_RESET_IPMI_TRIES", MC_RESET_IPMI_TRIES)
            while count < timeout:
                count += 1
                try:
                    subprocess.run(["/bin/sh", "-c", ping_cmd], check=True)  # ruff: ignore[subprocess-without-shell-equals-true]
                except subprocess.CalledProcessError:
                    _sleep(MC_RESET_FAILURE_SLEEP_S)
                    continue
                try:
                    self.ipmitool("chassis power status", tries=ipmi_tries)
                except (BackendError, OSError):
                    continue
                log.diag("IPMI: ipmitool is recovered after mc reset")
                return
        msg = f"IPMI mc reset failure after {max_tries} tries! Exit..."
        raise BackendError(msg)
