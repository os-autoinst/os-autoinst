# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]


class DummyConsole:
    def __init__(self, testapi_console, args=None, *, backend=None, variables=None):
        self.testapi_console = testapi_console
        self.args = dict(args or {})
        self.backend = backend
        self.variables = variables or {}
        self.activated = False

    def activate(self):
        self.activated = True

    def screen(self):
        return None

    def select(self):
        self.activate()
        return {"activated": True}

    def reset(self):
        self.activated = False

    def disable(self):
        return None

    def is_serial_terminal(self):
        return False


def option_values(argv: list[str], flag: str) -> list[str]:
    return [argv[index + 1] for index, token in enumerate(argv[:-1]) if token == flag]


class FakeQmp:
    def __init__(self):
        self.calls = []

    def qmp_cmd(self, command: str, arguments=None, *, fatal=False, send_fd=None):
        self.calls.append((command, arguments, fatal, send_fd))
        if "fail" in command:
            msg = "simulated qmp error"
            raise RuntimeError(msg)
        return {"return": {"status": "running"}}

    def negotiate_capabilities(self):
        self.calls.append(("qmp_capabilities", None, False))
        return {"return": {}}


def no_sleep(seconds: float) -> None:
    assert seconds > 0
