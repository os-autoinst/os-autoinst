# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Distribution abstraction matching distribution.pm."""

from __future__ import annotations

import contextlib
import re
from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst import vars as autoinst_vars

if TYPE_CHECKING:
    from collections.abc import Generator

CONSOLE_CLASS_NAMES: dict[str, str] = {
    "tty-console": "ttyConsole",
    "ssh-serial": "sshSerial",
    "ssh-xterm": "sshXtermVt",
    "ssh-virtsh": "sshVirtsh",
    "ssh-virtsh-serial": "sshVirtshSUT",
    "vnc-base": "vnc_base",
    "local-Xvnc": "localXvnc",
    "ssh-iucvconn": "sshIucvconn",
    "virtio-terminal": "virtio_terminal",
    "ipmi-sol": "ipmiSol",
    "ipmi-xterm": "sshXtermIPMI",
    "video-stream": "video_stream",
}

ERR_TERMINATOR_AMP = (
    "Terminator '&' found in script_run call. "
    "script_run can not check script success. Use 'background_script_run' instead."
)
DEFAULT_TYPING_WAIT_TIMEOUT = 30
LEVEL_1 = 1
LEVEL_2 = 2
LEVEL_3 = 3
FINGERPRINT_LEN = 4


def _no_marker_prefix(
    cmd: str,
    force: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
) -> str:
    """Prefix command with _OANM=1 to suppress shell prompt markers."""
    from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

    return f"_OANM=1; {cmd}" if (force or testapi.is_serial_terminal()) else cmd


def _handle_cmd_typing_error(cmd: str, args: dict[str, object]) -> None:
    """Signal error or warning when command echo timed out."""
    msg = f"typing command '{cmd}' timed out"
    if args.get("check_typing_cmd", 1):
        raise RuntimeError(msg)
    log.fctwarn(msg)


class Distribution:
    """Distribution base class implementing console and execution helpers."""

    def __init__(self) -> None:
        """Initialize distribution state, console maps and failure tables."""
        self.consoles: dict[str, object] = {}
        self.console_configs: dict[str, dict[str, object]] = {}
        self.serial_failures: list[dict[str, object]] = []
        self.autoinst_failures: list[dict[str, object]] = []
        self._serial_marker_level: dict[str, int] = {}
        self._serial_marker_hook_installed: dict[str, int] = {}
        self._serial_marker_hook_persistent: dict[str, int] = {}
        self._pretty_serial_marker: object = None
        self.serial_term_prompt: str = "# "
        self.default_console: str | None = None

    def init(self) -> None:
        """Initialize distribution hooks (overridden by sub-distributions)."""

    def add_console(
        self,
        testapi_console: str,
        backend_console: str,
        backend_args: object = None,
    ) -> object:
        """Instantiate and register console handler."""
        required = CONSOLE_CLASS_NAMES.get(backend_console, backend_console)
        from os_autoinst.console.registry import console_class  # ruff: ignore[import-outside-top-level]

        cls = console_class(backend_console) or console_class(f"consoles::{required}")
        if cls is None:
            msg = f"Can't locate consoles/{required}.pm in @INC"
            raise RuntimeError(msg)
        inst = cls(testapi_console, backend_args)
        self.consoles[testapi_console] = inst
        self.console_configs[testapi_console] = {"console_class": backend_console, "console_args": backend_args or {}}
        return inst

    def get_console(self, testapi_console: str) -> object | None:
        """Return registered console object."""
        return self.consoles.get(testapi_console)

    def x11_start_program(  # ruff: ignore[no-self-use]
        self,
        *_args: object,
        **_kwargs: object,
    ) -> None:
        """Start GUI application."""
        distri_name = autoinst_vars.get_var("DISTRI") or ""
        msg = f"TODO: implement x11_start_program for your distri {distri_name}"
        raise RuntimeError(msg)

    def ensure_installed(self, *pkglist: str) -> None:  # ruff: ignore[no-self-use]
        """Ensure packages are installed on target system."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        distri_name = str(testapi.get_var("DISTRI", ""))
        pkg_str = " ".join(pkglist)
        if testapi.check_var("DISTRI", "debian"):
            testapi.x11_start_program(f"su -c 'aptitude -y install {pkg_str}'", 4, terminal=1)
        elif testapi.check_var("DISTRI", "fedora"):
            testapi.x11_start_program(f"su -c 'yum -y install {pkg_str}'", 4, terminal=1)
        else:
            msg = f"TODO: implement 'ensure_installed' for your distri {distri_name}"
            raise RuntimeError(msg)
        if testapi.get_password():
            testapi.type_password()
            testapi.send_key("ret")
        testapi.wait_still_screen(7, 90)

    def become_root(self) -> None:
        """Switch session to root user via sudo and reset hooks."""
        self.script_sudo("bash", 0)
        self.invalidate_serial_marker_hook()

        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        console = testapi.current_console() or "sut"
        level = self._serial_marker_level.get(console, LEVEL_1)
        if level > LEVEL_1:
            self.install_serial_marker_hook(level)

        uid = self.script_run("id -u")
        if uid is None or str(uid).strip() != "0":
            msg = "Failed to become root"
            raise RuntimeError(msg)
        self.script_run("cd /tmp")

    def become_user(self, user: str) -> None:
        """Switch session to target user."""
        if not re.match(r"^[a-zA-Z0-9_.-]+$", user):
            msg = f"Invalid username: {user}"
            raise RuntimeError(msg)
        self.script_run(f"su - {user}", 0)
        self.invalidate_serial_marker_hook()
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        console = testapi.current_console() or "sut"
        level = self._serial_marker_level.get(console, LEVEL_1)
        self.install_serial_marker_hook(level)

    def disable_key_repeat(self) -> None:  # ruff: ignore[no-self-use]
        """Disable console keyboard auto-repeat."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        testapi.enter_cmd("kbdrate -s -d99999")

    def _check_sudo_password(self, args: dict[str, object]) -> None:  # ruff: ignore[no-self-use]
        """Enter sudo password if prompted."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        if args.get("check_password") and testapi.check_screen("sudo-passwordprompt", 3):
            testapi.type_password()
            testapi.send_key("ret")

    def _prepare_script_args(self, args: tuple[object, ...], kwargs: dict[str, object]) -> dict[str, object]:  # ruff: ignore[no-self-use]
        """Normalize positional and keyword arguments for script commands."""
        timeout_val = kwargs.get("timeout")
        if timeout_val is None:
            timeout_val = DEFAULT_TYPING_WAIT_TIMEOUT
        if args and isinstance(args[0], (int, float)):
            timeout_val = args[0]
        return {
            "timeout": timeout_val,
            "check_typing_cmd": kwargs.get("check_typing_cmd", 1),
            "output": kwargs.get("output", ""),
            "quiet": kwargs.get("quiet"),
            "max_interval": kwargs.get("max_interval"),
            "check_password": kwargs.get("check_password"),
        }

    def _run_level3_script(self, cmd: str, parsed: dict[str, object]) -> object:
        """Execute command using Level 3 shell marker correlation."""
        from os_autoinst import autotest, testapi  # ruff: ignore[import-outside-top-level]

        autotest.query_isotovideo("backend_clear_serial_buffer", {})
        testapi.type_string(f"{cmd}\n", max_interval=parsed.get("max_interval"))
        self._check_sudo_password(parsed)
        fp = self.sut_marker(cmd)
        pattern = rf"OA:DONE-[0-9a-f]{{4}}-(\d+)-{re.escape(fp)}"
        res = testapi.wait_serial(
            pattern,
            timeout=parsed.get("timeout"),
            quiet=parsed.get("quiet"),
            record_command=cmd,
            internal_marker=1,
            capture_name="Exit code",
        )
        if not res:
            return None
        match = re.search(pattern, str(res))
        return int(match.group(1)) if match else None

    def _run_legacy_level_script(self, cmd: str, level: int, parsed: dict[str, object]) -> object:
        """Execute command using Level 1 or Level 2 markers."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        token = testapi.hashed_string(f"SR{cmd}{parsed.get('timeout')}")
        wait_pattern = rf"{token}-(\d+)-"
        if level == LEVEL_2:
            testapi.type_string(f"export _OAM={token}; {cmd}\n", max_interval=parsed.get("max_interval"))
        else:
            comment = f"Comment: {parsed['output']}" if parsed.get("output") else ""
            marker = f"; echo {token}-$?-[{comment}]"
            final_cmd = _no_marker_prefix(cmd)
            dev = testapi.get_serialdev() or "serial0"
            if testapi.is_serial_terminal():
                testapi.type_string(f"{final_cmd}{marker}", max_interval=parsed.get("max_interval"))
                # A carriage return reaches the tty line discipline as a newline, so the
                # terminal echo can never match the typed command.
                if "\r" not in final_cmd:
                    matched = testapi.wait_serial(
                        f"{final_cmd}{marker}",
                        no_regex=1,
                        quiet=1,
                        buffer_size=len(final_cmd) + 128,
                        internal_marker=1,
                    )
                    if not matched:
                        _handle_cmd_typing_error(final_cmd, parsed)
                testapi.type_string("\n", max_interval=parsed.get("max_interval"))
            else:
                testapi.type_string(f"{final_cmd}", max_interval=parsed.get("max_interval"))
                testapi.type_string(f"{marker} > /dev/{dev}\n", max_interval=parsed.get("max_interval"))

        self._check_sudo_password(parsed)
        res = testapi.wait_serial(
            wait_pattern,
            timeout=parsed.get("timeout"),
            quiet=parsed.get("quiet"),
            record_command=cmd,
            internal_marker=1,
            capture_name="Exit code",
        )
        if not res:
            return None
        match = re.search(wait_pattern, str(res))
        return int(match.group(1)) if match else None

    def script_run(self, cmd: str, *args: object, **kwargs: object) -> object:
        """Type command into console and return exit code."""
        parsed = self._prepare_script_args(args, kwargs)
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        if testapi.is_serial_terminal():
            testapi.wait_serial(self.serial_term_prompt, no_regex=1, quiet=1)

        timeout = float(parsed["timeout"]) if isinstance(parsed["timeout"], (int, float)) else 0.0
        if timeout <= 0:
            testapi.type_string(cmd, max_interval=parsed.get("max_interval"))
            testapi.send_key("ret")
            self._check_sudo_password(parsed)
            return None

        if re.search(r"(?<!\\)&$", cmd):
            raise RuntimeError(ERR_TERMINATOR_AMP)

        level = self.detect_serial_marker_capability()
        dev = testapi.get_serialdev()
        if level > LEVEL_1 and dev and re.search(rf"(?:>|>>|\btee)\s+(?:-a\s+)?/dev/{re.escape(dev)}\b", cmd):
            log.diag(
                "Temporarily disabling PRETTY_SERIAL_MARKER to prevent corruption with serial terminal redirection"
            )
            level = LEVEL_1
        if level > LEVEL_1 and re.search(r"\t|\n.+$", cmd):
            log.diag("Temporarily disabling PRETTY_SERIAL_MARKER for command containing newline or tab characters")
            level = LEVEL_1

        if level == LEVEL_3:
            return self._run_level3_script(cmd, parsed)
        return self._run_legacy_level_script(cmd, level, parsed)

    def assert_script_run(self, cmd: str, *args: object, **kwargs: object) -> object:
        """Run command and assert exit code 0."""
        ret = self.script_run(cmd, *args, **kwargs)
        if ret is None or ret != 0:
            detail = kwargs.get("fail_message") or (args[1] if len(args) > 1 else "")
            msg = f"command '{cmd}' failed with exit code {ret}"
            if detail:
                msg = f"{msg}: {detail}"
            raise RuntimeError(msg)
        return ret

    def script_sudo(self, prog: str, wait: int = 10) -> object:
        """Run program via sudo with password prompt handling."""
        return self.script_run(f"sudo {prog}", timeout=wait, check_password=1)

    def assert_script_sudo(self, prog: str, wait: int = 10) -> object:
        """Assert program runs successfully via sudo."""
        return self.assert_script_run(f"sudo {prog}", timeout=wait, check_password=1)

    def background_script_run(self, cmd: str, **kwargs: object) -> str:
        """Execute command in background and return its process ID."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        if testapi.is_serial_terminal():
            testapi.wait_serial(self.serial_term_prompt, no_regex=1, quiet=1)

        wrapped = _no_marker_prefix(f"( {cmd} )")
        testapi.type_string(wrapped)
        token = testapi.hashed_string(f"SR{wrapped}")
        dev = testapi.get_serialdev() or "serial0"
        marker = f"& echo {token}-" + "$!-" + (f"Comment: {kwargs.get('output')}" if kwargs.get("output") else "")

        if testapi.is_serial_terminal():
            testapi.type_string(marker)
            matched = testapi.wait_serial(f"{wrapped}{marker}", no_regex=1, quiet=1, internal_marker=1)
            if not matched:
                _handle_cmd_typing_error(wrapped, kwargs)  # type: ignore[arg-type]
            testapi.type_string("\n")
        else:
            testapi.type_string(f"{marker} > /dev/{dev}\n")

        pattern = rf"{token}-(\d+)-"
        res = testapi.wait_serial(pattern, quiet=kwargs.get("quiet"), internal_marker=1)
        match = re.search(pattern, str(res or ""))
        if not match:
            msg = "PID marker not found"
            raise RuntimeError(msg)
        return match.group(1)

    def script_output(self, script: str, *args: object, **kwargs: object) -> str:
        """Run script on target and return its stdout output string."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        timeout = kwargs.get("timeout")
        if timeout is None and args and isinstance(args[0], (int, float)):
            timeout = args[0]
        marker = testapi.hashed_string(f"SO{script}")
        script_path = f"/tmp/script{marker}.sh"  # ruff: ignore[hardcoded-temp-file]

        if testapi.get_var("OFFLINE_SUT"):
            testapi.record_info("forced type_cmd", "Forced typing the command as we are offline")

        heretag = f"EOT_{marker}"
        cat_cmd = f"cat > {script_path} << '{heretag}'; echo {marker}-$?-"
        if testapi.is_serial_terminal():
            testapi.wait_serial(self.serial_term_prompt, no_regex=1, quiet=1)
            testapi.type_string(f"{cat_cmd}\n")
            testapi.wait_serial(cat_cmd, no_regex=1, quiet=1)
            testapi.wait_serial("> ", no_regex=1, quiet=1)
            testapi.type_string(f"{script}\n{heretag}\n")
            testapi.wait_serial(f"> {heretag}", no_regex=1, quiet=1)
            testapi.wait_serial(rf"{marker}-(0)-", capture_name="Exit code", quiet=1, internal_marker=1)
        else:
            testapi.type_string(f"{cat_cmd}\n{script}\n{heretag}\n")

        shell_cmd = "bash -oe pipefail" if testapi.is_serial_terminal() else "bash -eox pipefail"
        run_script = _no_marker_prefix(f"echo {marker}; {shell_cmd} {script_path} ; echo SCRIPT_FINISHED{marker}-$?-")
        dev = testapi.get_serialdev() or "serial0"
        if testapi.is_serial_terminal():
            testapi.wait_serial(self.serial_term_prompt, no_regex=1, quiet=1)
            testapi.type_string(f"{run_script}\n")
            testapi.wait_serial(run_script, no_regex=1, quiet=1)
        else:
            testapi.type_string(f"({run_script}) | tee /dev/{dev}\n")

        pattern = rf"SCRIPT_FINISHED{marker}-(\d+)-"
        out_raw = testapi.wait_serial(
            pattern,
            timeout=timeout,
            capture_name="Exit code",
            record_output=1,
            quiet=kwargs.get("quiet"),
            internal_marker=1,
        )
        if not out_raw:
            msg = f"script timeout: {script}"
            raise RuntimeError(msg)

        out_str = str(out_raw)
        if f"SCRIPT_FINISHED{marker}-0-" not in out_str:
            err_msg = f"script failed with: {out_str}"
            if not kwargs.get("proceed_on_failure"):
                raise RuntimeError(err_msg)
            log.diag(err_msg)

        match = re.search(rf"{marker}\r?\n(?P<out>.*?)SCRIPT_FINISHED{marker}-\d+-", out_str, re.DOTALL)
        result = match.group("out") if match else out_str
        return result.strip()

    def validate_script_output(self, script: str, verify_fn: object, *args: object, **kwargs: object) -> str:
        """Run script and validate stdout with predicate."""
        from os_autoinst.perl_host import PerlCallback  # ruff: ignore[import-outside-top-level]

        out = self.script_output(script, *args, **kwargs)
        if callable(verify_fn):
            valid = verify_fn(topic=out) if isinstance(verify_fn, PerlCallback) else verify_fn(out)
            if not valid:
                msg = f"Output validation failed: {out}"
                raise RuntimeError(msg)
        return out

    def set_expected_serial_failures(self, failures: list[dict[str, object]]) -> None:
        """Register serial failure pattern matching table."""
        self.serial_failures = list(failures)

    def set_expected_autoinst_failures(self, failures: list[dict[str, object]]) -> None:
        """Register autoinst log failure pattern matching table."""
        self.autoinst_failures = list(failures)

    def activate_console(self, console: str) -> None:
        """Console activation hook."""

    def console_selected(self, console: str) -> None:
        """Console selection hook."""

    def sut_marker(self, cmd: str) -> str:  # ruff: ignore[no-self-use]
        """Generate fingerprint token for level 3 marker matching."""
        cleaned = cmd.strip()
        length = len(cleaned)
        head = cleaned[:FINGERPRINT_LEN]
        tail = cleaned[-FINGERPRINT_LEN:] if length >= FINGERPRINT_LEN else cleaned
        return f"OA:{head}{length}{tail}"

    def install_serial_marker_hook(self, level: int) -> None:
        """Install shell prompt hooks in SUT to emit serial markers."""
        if level < LEVEL_2:
            return
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        dev = f"/dev/{testapi.get_serialdev() or 'serial0'}"
        tag = "_OAPV=3"
        pc = "PROMPT_COMMAND=_oap"
        if level == LEVEL_3:
            func = (
                '_oap(){ r=$?;if [ -n "$_OANM" ];then unset _OANM;'
                "else c=$(HISTTIMEFORMAT= history 1);c=${c#*[0-9]  };"
                "c=${c#${c%%[![:space:]]*}};c=${c%${c##*[![:space:]]}};"
                "l=${#c};t=$c;[ $l -ge 4 ]&&t=${c: -4};"
                f'printf "OA:DONE-%04x-%d-OA:%s%d%s\\nOA:START\\n" $RANDOM $r "${{c:0:4}}" $l "$t">{dev};fi;}}'
            )
        else:
            func = (
                f'_oap(){{ r=$?;if [ -n "$_OANM" ];then unset _OANM;'
                f'elif [ -n "$_OAM" ];then echo "$_OAM-$r-">{dev};unset _OAM;fi;echo "OA:START">{dev};}}'
            )

        install_cmd = (
            f"grep -q '{tag}' ~/.bashrc 2>/dev/null||{{ sed -i '/_oap/d;/{tag}/d' ~/.bashrc ~/.profile 2>/dev/null;"
            f"echo '{tag};{func};{pc}'|tee -a ~/.bashrc ~/.profile>/dev/null;}}; "
            ". ~/.bashrc\n"
        )
        testapi.type_string(install_cmd)
        console = testapi.current_console() or "sut"
        self._serial_marker_hook_installed[console] = 1
        self._serial_marker_hook_persistent[console] = 1

    def reset_serial_marker(self, console: str | None = None) -> None:
        """Reset serial marker state for given or current console."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        c = console or testapi.current_console() or "sut"
        self._serial_marker_level.pop(c, None)
        self.invalidate_serial_marker_hook(c)

    def invalidate_serial_marker_hook(self, console: str | None = None) -> None:
        """Invalidate installed shell hook flag for given or current console."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        c = console or testapi.current_console() or "sut"
        self._serial_marker_hook_installed.pop(c, None)

    def _disable_inherited_prompt_hook(
        self,
        wait_prompt: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
    ) -> None:
        """Disable inherited PROMPT_COMMAND hook."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        testapi.type_string("unset PROMPT_COMMAND\n")
        if wait_prompt and self.serial_term_prompt:
            testapi.wait_serial(self.serial_term_prompt, no_regex=1, quiet=1)

    def get_pretty_serial_marker(self) -> object:
        """Return configured pretty serial marker level."""
        if self._pretty_serial_marker is not None:
            return self._pretty_serial_marker
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        return testapi.get_var("PRETTY_SERIAL_MARKER", 1)

    def set_pretty_serial_marker(self, value: object) -> None:
        """Update pretty serial marker level and reset console markers."""
        old = self.get_pretty_serial_marker()
        if old is not None and old == value:
            return
        log.diag(f"set_pretty_serial_marker: {value}")
        self._pretty_serial_marker = value
        if not value:
            self._disable_inherited_prompt_hook()
        self.reset_serial_marker()

    @contextlib.contextmanager
    def pretty_serial_marker_guard(self, value: object) -> Generator[None, None, None]:
        """Context manager temporarily overriding PRETTY_SERIAL_MARKER."""
        old = self.get_pretty_serial_marker()
        self.set_pretty_serial_marker(value)
        try:
            yield
        finally:
            self.set_pretty_serial_marker(old)

    def detect_serial_marker_capability(self) -> int:
        """Detect SUT shell capability level for pretty serial markers."""
        from os_autoinst import testapi  # ruff: ignore[import-outside-top-level]

        console = testapi.current_console() or "sut"
        cached = self._serial_marker_level.get(console)
        if cached is not None:
            if cached < LEVEL_2 or self._serial_marker_hook_installed.get(console):
                return cached
            self.install_serial_marker_hook(cached)
            return cached

        pretty = self.get_pretty_serial_marker()
        serial_term = testapi.is_serial_terminal()
        if not pretty or serial_term:
            if serial_term:
                self._disable_inherited_prompt_hook(wait_prompt=True)
            self._serial_marker_level[console] = LEVEL_1
            return LEVEL_1

        dev = testapi.get_serialdev() or "serial0"
        testapi.type_string(f'echo "BASH:$BASH_VERSION:" > /dev/{dev}\n')
        out = testapi.wait_serial(r"BASH:([^:]*):", 10)
        out_str = str(out or "")
        if "BASH:" in out_str and re.search(r"BASH:(?:[3-9]|\d{2,})", out_str):
            level = LEVEL_3
            self.install_serial_marker_hook(level)
            log.diag(f"serial_marker: console '{console}' Level {level} detected")
        else:
            log.diag(f"serial_marker: console '{console}' Level 1 detected (fallback)")
            level = LEVEL_1

        self._serial_marker_level[console] = level
        return level
