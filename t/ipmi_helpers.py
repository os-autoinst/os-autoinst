# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, unused-function-argument, unused-lambda-argument, too-many-arguments, magic-value-comparison, hardcoded-password-string, hardcoded-password-func-arg, boolean-positional-value-in-call]

import subprocess  # ruff: ignore[suspicious-subprocess-import]

from os_autoinst.backend.ipmi import IpmiBackend
from os_autoinst.console.registry import ConsoleRegistry

SOL_CLASS = "consoles::sshXtermIPMI"


def make_vars(**extra):
    base = {
        "WORKER_HOSTNAME": "localhost",
        "IPMI_HOSTNAME": "fake_HOSTNAME",
        "IPMI_USER": "fake_USER",
        "IPMI_PASSWORD": "fake_PASSWORD",
    }
    base.update(extra)
    return base


def make_backend(registry=None, **extra):
    return IpmiBackend(make_vars(**extra), registry=registry)


def completed(stdout="", stderr="", code=0):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class Runner:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, argv, **_kwargs):
        self.calls.append(argv)
        result = self.results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


class DummyConsole:
    def __init__(self, testapi_console, args=None, *, backend=None, variables=None):
        self.testapi_console = testapi_console
        self.args = dict(args or {})
        self.backend = backend
        self.variables = variables or {}
        self.activated = False
        self.resets = 0
        self.disabled = 0

    def reset(self):
        self.resets += 1
        self.activated = False

    def disable(self):
        self.disabled += 1

    def is_serial_terminal(self):
        return False

    def screen(self):
        return None


def make_registry(consoles=None, env=None, classes=None):
    default_classes = {"consoles::ipmiSol": DummyConsole, SOL_CLASS: DummyConsole}
    default_classes.update(classes or {})
    return ConsoleRegistry(
        consoles or {},
        env=env or {"OS_AUTOINST_IMPL_CONSOLE_SOL": "python"},
        classes=default_classes,
        variables={"BACKEND": "ipmi"},
    )


class FakeConsole:
    def __init__(self, stdout, pid=4711):
        self.stdout = stdout
        self.pid = pid
        self.terminated = False
        self.waited = False

    def terminate(self):
        self.terminated = True

    def wait(self):
        self.waited = True
        return 0


class FakeKey:
    def __init__(self, fileobj):
        self.fileobj = fileobj


class FakeSelector:
    def __init__(self, script):
        self.script = list(script)
        self.registered = []

    def register(self, fileobj, _events):
        self.registered.append(fileobj)

    def unregister(self, fileobj):
        self.registered.remove(fileobj)

    def select(self):
        return [(FakeKey(fileobj), None) for fileobj in self.script.pop(0)]


def record_ipmitool(backend, monkeypatch, results):
    calls = []

    def fake_ipmitool(cmd, *, tries=1):
        calls.append((cmd, tries))
        result = results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(backend, "ipmitool", fake_ipmitool)
    return calls
