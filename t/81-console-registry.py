# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import pytest

from os_autoinst import impl_switch
from os_autoinst.backend.errors import ERR_NO_CONSOLE, BackendError
from os_autoinst.console.base import Console
from os_autoinst.console.registry import ConsoleRegistry, console_class, register_console


class WorkingConsole(Console):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.activated_calls = 0
        self.disabled_calls = 0
        self.triggered = 0

    def activate(self):
        self.activated_calls += 1

    def screen(self):
        return {"screen": self.testapi_console}

    def disable(self):
        self.disabled_calls += 1

    def trigger_select(self):
        self.triggered += 1


class FailingConsole(WorkingConsole):
    def activate(self):
        raise RuntimeError("cannot activate")


class SnapshotConsole(WorkingConsole):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.saved = []
        self.loaded = []

    def save_snapshot(self, name):
        self.saved.append(name)

    def load_snapshot(self, name):
        self.loaded.append(name)


class NoDisableConsole(WorkingConsole):
    disable = None


class RetActivateConsole(WorkingConsole):
    def activate(self):
        return "already-active"


DISTRIBUTION_CONSOLE_CLASSES = [
    ("root-virtio-terminal", "virtio-terminal"),
    ("root-virtio-terminal1", "virtio-terminal"),
    ("user-virtio-terminal", "virtio-terminal"),
    ("root-console", "tty-console"),
    ("install-shell", "tty-console"),
    ("install-shell2", "tty-console"),
    ("installation", "tty-console"),
    ("user-console", "tty-console"),
    ("log-console", "tty-console"),
    ("displaymanager", "tty-console"),
    ("x11", "tty-console"),
    ("tunnel-console", "tty-console"),
    ("sut", "vnc-base"),
    ("x11", "vnc-base"),
    ("installation", "vnc-base"),
    ("root-sut-serial", "ssh-virtsh-serial"),
    ("user-sut-serial", "ssh-virtsh-serial"),
    ("svirt", "ssh-virtsh"),
    ("hyperv-intermediary", "ssh-virtsh"),
    ("root-ssh", "ssh-xterm"),
    ("root-ssh-virt", "ssh-xterm"),
    ("root-console", "ssh-xterm"),
    ("log-console", "ssh-xterm"),
    ("user-console", "ssh-xterm"),
    ("install-shell", "ssh-xterm"),
    ("installation", "ssh-xterm"),
    ("root-serial-ssh", "ssh-serial"),
    ("user-serial-ssh", "ssh-serial"),
    ("iucvconn", "ssh-iucvconn"),
    ("sol", "ipmi-sol"),
    ("sol", "ipmi-xterm"),
    ("x3270", "s3270"),
    ("powerhmc-ssh", "consoles::sshXtermVt"),
    ("novalink-ssh", "consoles::sshXtermVt"),
    ("vagrant-ssh", "ssh-serial"),
    ("sut", "video-stream"),
]


def test_console_base(monkeypatch):
    console = Console("testapi", {"tty": 2}, variables={"VIRSH_VMM_FAMILY": "hyperv"})
    assert console.testapi_console == "testapi"
    assert console.args == {"tty": 2}
    assert console.console_hotkey == "alt-f"
    assert console.console_key() == "alt-f2"
    console.init()
    console.reset()
    assert console.activated is False
    with pytest.raises(NotImplementedError, match="screen needs to be implemented"):
        console.screen()
    console.trigger_select()
    assert console.select() is True
    assert console.activated is True
    assert console.select() is None
    console.disable()
    assert console.is_serial_terminal() is False
    console.set_args(tty=3)
    assert console.args["tty"] == 3
    console.set_tty(4)
    assert console.args["tty"] == 4
    console.console_hotkey = None
    assert console.console_key() is None
    console.console_hotkey = "ctrl-alt-f"
    console.set_tty(0)
    assert console.console_key() is None

    normal = Console("normal")
    assert normal.console_hotkey == "ctrl-alt-f"
    backend = object()
    normal.backend = backend
    assert normal.backend is backend

    success = WorkingConsole("success")
    assert success.select() is True

    ret = RetActivateConsole("ret")
    assert ret.select() == "already-active"


def test_console_select_activation_failure():
    console = FailingConsole("failing")
    with pytest.raises(RuntimeError, match="cannot activate"):
        console.select()


def make_registry(env, classes=None):
    return ConsoleRegistry(
        {
            "work": {"class": "consoles::work", "args": {"a": 1}},
            "snap": {"class": "consoles::snap", "args": {}, "persistent": True},
        },
        classes=classes
        or {
            "consoles::work": WorkingConsole,
            "consoles::snap": SnapshotConsole,
        },
        env=env,
    )


def test_registered_console_class_lookup():
    register_console("consoles::test-working", WorkingConsole)
    assert console_class("consoles::test-working") is WorkingConsole
    assert console_class("consoles::missing-class") is None


def test_registry_uses_registered_python_implementations():
    registry = make_registry({})
    assert registry.names() == ["work", "snap"]
    assert registry.implementation("work") == "python"
    assert isinstance(registry.console("work"), WorkingConsole)
    with pytest.raises(BackendError, match=ERR_NO_CONSOLE.format(name="missing")):
        registry.console("missing")

    unknown = ConsoleRegistry({"unported": {"class": "consoles::unported", "args": {}}})
    assert unknown.implementation("unported") == "legacy"
    with pytest.raises(BackendError, match=r"unknown console 'unported'.*no Python implementation"):
        unknown.console("unported")

    registry = make_registry({"OS_AUTOINST_IMPL_CONSOLE_WORK": "python"})
    assert registry.implementation("work") == "python"
    first = registry.console("work")
    assert first is registry.console("work")
    assert first.args == {"a": 1}
    assert first.backend is None


@pytest.mark.parametrize(("name", "class_name"), DISTRIBUTION_CONSOLE_CLASSES)
def test_distribution_console_names_resolve_and_select(name, class_name):
    assert console_class(class_name) is not None
    registry = ConsoleRegistry({name: {"class": class_name, "args": {}}}, classes={class_name: WorkingConsole})
    assert registry.implementation(name) == "python"
    assert registry.select(name) == {"activated": True}


def test_registry_attach_and_select():
    registry = make_registry({
        "OS_AUTOINST_IMPL_CONSOLE_WORK": "python",
        "OS_AUTOINST_IMPL_CONSOLE_SNAP": "python",
    })
    backend = object()
    registry.attach(backend)
    existing = registry.console("work")
    assert existing.backend is backend
    registry.attach(backend)
    assert existing.backend is backend
    assert registry.select("work") == {"activated": True}

    failing = ConsoleRegistry(
        {"fail": {"class": "consoles::fail", "args": {}}},
        classes={"consoles::fail": FailingConsole},
        env={"OS_AUTOINST_IMPL_CONSOLE_FAIL": "python"},
    )
    assert "cannot activate" in failing.select("fail")["error"]


def test_registry_reset_disable_reenable(monkeypatch):
    registry = make_registry(
        {
            "OS_AUTOINST_IMPL_CONSOLE_WORK": "python",
            "OS_AUTOINST_IMPL_CONSOLE_SNAP": "python",
        },
        classes={
            "consoles::work": WorkingConsole,
            "consoles::snap": SnapshotConsole,
        },
    )
    work = registry.console("work")
    snap = registry.console("snap")
    work.activated = True
    registry.reset_all()
    assert work.activated is False
    assert snap.activated is False

    registry.disable()
    assert work.disabled_calls == 1

    work.activated = True
    snap.activated = False
    registry.reenable()
    assert work.activated_calls == 1

    registry.save_snapshots("snap")
    registry.load_snapshots("snap")
    assert snap.saved == ["snap"]
    assert snap.loaded == ["snap"]

    no_disable = ConsoleRegistry(
        {"node": {"class": "consoles::node", "args": {}}},
        classes={"consoles::node": NoDisableConsole},
        env={"OS_AUTOINST_IMPL_CONSOLE_NODE": "python"},
    )
    no_disable.disable()
    console = no_disable.console("node")
    console.activated = True
    no_disable.reenable()
    assert console.activated_calls == 0


def test_registry_lifecycle_skips_legacy_consoles():
    registry = ConsoleRegistry({"legacy": {"class": "consoles::legacy", "args": {}}})
    registry.disable()
    registry.reenable()
    registry.save_snapshots("legacy")
    registry.load_snapshots("legacy")


def test_registry_add_console_and_persistence():
    registry = make_registry({
        "OS_AUTOINST_IMPL_CONSOLE_WORK": "python",
        "OS_AUTOINST_IMPL_CONSOLE_EXTRA": "python",
    })
    registry.add_console("extra", {"value": 1}, "consoles::work")
    assert registry.persistent("extra") is False
    assert registry.persistent("snap") is True
    console = registry.console("extra")
    assert console.args == {"value": 1}
    registry.add_console("extra", {"value": 2}, "consoles::work")
    assert registry.console("extra") is not console


def test_registry_with_legacy_consoles():
    registry = make_registry({})
    registry.disable()
    registry.reenable()
    registry.save_snapshots("snap")
    registry.load_snapshots("snap")


def test_register_console():
    register_console("consoles::registered", WorkingConsole)
    registry = ConsoleRegistry(
        {"registered": {"class": "consoles::registered", "args": {}}},
        env={"OS_AUTOINST_IMPL_CONSOLE_REGISTERED": "python"},
    )
    assert isinstance(registry.console("registered"), WorkingConsole)


def test_svirt_backend_console_wiring(monkeypatch):
    messages = []
    monkeypatch.setattr(impl_switch.log, "fctwarn", messages.append)
    # BACKEND=svirt and OS_AUTOINST_IMPL_BACKEND=python selects svirt consoles
    registry = ConsoleRegistry(
        {
            "svirt": {"class": "consoles::sshVirtsh", "args": {"hostname": "h", "password": "p"}},
            "sut": {"class": "consoles::sshVirtshSUT", "args": {}},
            "other": {"class": "consoles::vnc", "args": {}},
        },
        env={"OS_AUTOINST_IMPL_BACKEND": "python"},
        variables={"BACKEND": "svirt"},
    )
    assert registry.implementation("svirt") == "python"
    assert registry.implementation("sut") == "python"
    assert registry.implementation("other") == "legacy"

    # A retained legacy override warns once and runs the current console implementation
    impl_switch.reset_legacy_warnings()
    messages.clear()
    reg_override = ConsoleRegistry(
        {
            "svirt": {"class": "consoles::sshVirtsh", "args": {"hostname": "h", "password": "p"}},
        },
        env={"OS_AUTOINST_IMPL_BACKEND": "python", "OS_AUTOINST_IMPL_CONSOLE_SVIRT": "legacy"},
        variables={"BACKEND": "svirt"},
    )
    assert reg_override.implementation("svirt") == "python"
    assert reg_override.implementation("svirt") == "python"
    assert messages == [impl_switch.warning_text("OS_AUTOINST_IMPL_CONSOLE_SVIRT")]

    # A registered console class resolves to Python regardless of the backend
    reg_qemu = ConsoleRegistry(
        {
            "svirt": {"class": "consoles::sshVirtsh", "args": {}},
        },
        env={"OS_AUTOINST_IMPL_BACKEND": "python"},
        variables={"BACKEND": "qemu"},
    )
    assert reg_qemu.implementation("svirt") == "python"

    # Can instantiate svirt console directly from registered classes
    con = registry.console("svirt")
    assert con.name == "openQA-SUT-1"
