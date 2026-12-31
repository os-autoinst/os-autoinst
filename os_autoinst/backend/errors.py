# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exit codes and error message shapes shared by the backend framework."""

EXIT_STATUS_OK = 0
EXIT_STATUS_ERR = 1
EXIT_STATUS_NO_TESTS = 100
EXIT_STATUS_TEST_FAILED = 101

ERR_UNKNOWN_COMMAND = "not supported command: {name}"
ERR_UNKNOWN_BACKEND = "Can't locate backend/{name}.pm in @INC"
ERR_ONLY_ONE = "there can be only one!"
ERR_INVALID_NUMERIC_VARIABLE = "invalid numeric value for backend variable {name}: {value!r}"
ERR_NO_COMMAND = "no command in {command}"
ERR_CLOSE = "close {error}"
ERR_NO_CONSOLE = "unknown console '{name}': not configured"
ERR_NOT_IMPLEMENTED = "backend method '{method}' not implemented for class '{class_name}'"
ERR_WRITE_SOCKET = "error checking socket for write: {fh}\n"
ERR_READ_SOCKET = "error checking socket for read: {fh}\n"
ERR_ENCODER_WRITE = "{program} not accepting data: {error}"
ERR_READ_ATTEMPTS = (
    "The file descriptor {fd} ({name}) hit the read attempts threshold of {hits_limit}/{wait_time_limit}s by {count}. "
    "Active console '{console}' is not responding, it could be a half-open socket or you need to increase "
    "_CHKSEL_RATE_HITS value. Make sure the console is reachable or disable stall detection on expected "
    "disconnects with '{console}->disable_vnc_stalls', for example in case of intended machine shutdown."
)
ERR_SERIAL_READ = "Could not read serial file {path}: {error}"
ERR_KEY_EVENT_QUEUE_FULL = "QEMU: Shutting down the job"


class BackendError(RuntimeError):
    """Base error for backend protocol failures."""


class UnknownCommandError(BackendError):
    """Raised when the command pipe carries a command the backend cannot dispatch."""


class ConsoleReadError(BackendError):
    """Raised when a console file descriptor keeps firing without producing data."""


class LegacyConsoleError(BackendError):
    """Raised when a console is still served by the legacy implementation."""


class BackendNotImplementedError(BackendError):
    """Raised by the abstract backend methods that a backend stage has to implement."""
