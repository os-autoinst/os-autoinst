# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access]

import types
from pathlib import Path

import pytest
from vmware_helpers import ConsoleStub, RecordingUserAgent

from os_autoinst import vars as runtime_vars
from os_autoinst.console import vmware_console as vmware_module
from os_autoinst.console.vmware_console import VMWare, deduce_url_from_vars, setup_for_vnc_console


@pytest.fixture(autouse=True)
def clean_runtime_vars():
    runtime_vars.clear_vars()
    vmware_module._vmware_handlers.clear()
    yield
    vmware_module._vmware_handlers.clear()
    runtime_vars.clear_vars()


def test_vmware_defaults_and_url_configuration():
    helper = VMWare()
    assert helper.protocol == "https"
    assert helper.username == "root"
    assert helper.password is None
    assert helper.host is None
    assert helper.vm_id is None
    assert helper.dewebsockify_pid is None
    helper.configure_from_url("https://root:secret%23@foo.bar")
    assert helper.host == "foo.bar"
    assert helper.username == "root"
    assert helper.password == "secret#"
    assert helper.vm_id is None
    helper.configure_from_url("https://not-root:123@another-host/42")
    assert helper.protocol == "https"
    assert helper.host == "another-host"
    assert helper.vm_id == "42"
    helper.configure_from_url("https://another-host")
    assert helper.username is None
    assert helper.password is None
    assert helper.vm_id == "42"


def test_get_vmware_wss_url_rejects_missing_protocol_and_host():
    helper = VMWare()
    helper.protocol = ""
    with pytest.raises(RuntimeError, match="No protocol specified"):
        helper.get_vmware_wss_url()
    helper.protocol = "https"
    with pytest.raises(RuntimeError, match="No VMWare host specified"):
        helper.get_vmware_wss_url()


def test_get_vmware_wss_url_reports_authentication_errors(monkeypatch):
    fake = RecordingUserAgent(["<faultstring>some error</faultstring>"])
    monkeypatch.setattr(vmware_module, "_UserAgent", lambda: fake)
    helper = VMWare()
    helper.host = "mocked"
    helper.vm_id = "42"
    runtime_vars.set_var("VMWARE_VNC_OVER_WS_INSECURE", 1)
    with pytest.raises(RuntimeError, match="VMWare auth request failed: some error"):
        helper.get_vmware_wss_url()
    assert helper._vmware_ua is fake
    assert fake.insecure_value == 1
    auth = fake.transactions[0]
    assert "vmware_client=VMware" in auth.req.headers["Cookie"]
    assert 'type="SessionManager"' in auth.req.body
    assert "<userName>root</userName>" in auth.req.body
    assert "<password></password>" in auth.req.body


def test_get_vmware_wss_url_reports_websocket_url_errors(monkeypatch):
    fake = RecordingUserAgent(["", "<faultstring>another error</faultstring>"])
    monkeypatch.setattr(vmware_module, "_UserAgent", lambda: fake)
    helper = VMWare()
    helper.host = "mocked"
    with pytest.raises(RuntimeError, match="VMWare web socket URL request failed: another error"):
        helper.get_vmware_wss_url()


def test_get_vmware_wss_url_requires_a_url_and_a_cookie(monkeypatch):
    fake = RecordingUserAgent(["", "foo"])
    monkeypatch.setattr(vmware_module, "_UserAgent", lambda: fake)
    helper = VMWare()
    helper.host = "mocked"
    with pytest.raises(RuntimeError, match="VMWare did not return a web socket URL, it responsed:\nfoo"):
        helper.get_vmware_wss_url()
    fake = RecordingUserAgent(["", "<url>wss://foo.bar</url>"], cookies=())
    helper._vmware_ua = fake
    with pytest.raises(RuntimeError, match="VMWare did not return a session cookie"):
        helper.get_vmware_wss_url()


def test_get_vmware_wss_url_returns_url_and_session(monkeypatch):
    fake = RecordingUserAgent(["", "<url>wss://foo.bar</url>"])
    monkeypatch.setattr(vmware_module, "_UserAgent", lambda: fake)
    helper = VMWare()
    helper.host = "mocked"
    helper.password = "p&s"
    runtime_vars.set_var("VIRSH_VM_ID", 7)
    url, cookie = helper.get_vmware_wss_url()
    assert url == "wss://foo.bar"
    assert cookie == "vmware_soap_session=session"
    assert "<password>p&amp;s</password>" in fake.transactions[0].req.body
    assert 'type="VirtualMachine">7<' in fake.transactions[1].req.body
    assert fake.transactions[1].req.cookies == ["vmware_soap_session=session"]


def test_cleanup_previous_dewebsockify_process(monkeypatch):
    killed = []
    waited = []
    monkeypatch.setattr(vmware_module.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    monkeypatch.setattr(vmware_module.os, "waitpid", lambda pid, options: waited.append((pid, options)))
    helper = VMWare()
    helper._cleanup_previous_dewebsockify_process()
    assert killed == []
    helper.dewebsockify_pid = 123
    helper._cleanup_previous_dewebsockify_process()
    assert killed == [(123, 15)]
    assert waited == [(123, 0)]
    assert helper.dewebsockify_pid is None


def test_start_dewebsockify_process_parent_and_child(monkeypatch):
    monkeypatch.setattr(vmware_module.os, "fork", lambda: 123)
    runtime_vars.set_var("VMWARE_VNC_OVER_WS_INSECURE", 1)
    helper = VMWare()
    assert helper._start_dewebsockify_process(42, "ws://foo", "session", "trace") == 123
    assert helper.dewebsockify_pid == 123
    arguments = []
    monkeypatch.setattr(vmware_module.os, "fork", lambda: 0)
    monkeypatch.setattr(vmware_module.os, "execv", lambda path, args: arguments.append((path, args)))
    runtime_vars.clear_vars()
    assert helper._start_dewebsockify_process(42, "ws://foo", "session") is None
    assert arguments[0][1] == [
        str(Path(vmware_module.__file__).resolve().parents[2] / "script" / "dewebsockify"),
        "--listenport",
        "42",
        "--websocketurl",
        "ws://foo",
        "--cookie",
        "vmware_client=VMware; session",
    ]


def test_launch_vnc_server_retries_transient_errors(monkeypatch):
    attempts = iter([RuntimeError("transient\n"), ("wss://foo", "session")])
    slept = []
    logged = []

    def get_url(_self):
        result = next(attempts)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(VMWare, "get_vmware_wss_url", get_url)
    monkeypatch.setattr(VMWare, "_start_dewebsockify_process", lambda _self, port, *_rest: port)
    monkeypatch.setattr(vmware_module, "time", types.SimpleNamespace(sleep=slept.append))
    monkeypatch.setattr(vmware_module.log, "diag", logged.append)
    runtime_vars.set_var("VMWARE_VNC_OVER_WS_REQUEST_ATTEMPTS", 1)
    runtime_vars.set_var("VMWARE_VNC_OVER_WS_REQUEST_DELAY", 0)
    assert VMWare().launch_vnc_server(1234) == 1234
    assert slept == [0.0]
    assert logged == ["transient, trying 1 more times"]


def test_launch_vnc_server_does_not_retry_bad_credentials(monkeypatch):
    def get_url(_self):
        raise RuntimeError("incorrect user name or password")

    slept = []
    monkeypatch.setattr(VMWare, "get_vmware_wss_url", get_url)
    monkeypatch.setattr(vmware_module, "time", types.SimpleNamespace(sleep=slept.append))
    with pytest.raises(RuntimeError, match="incorrect user name or password"):
        VMWare().launch_vnc_server(1234)
    assert slept == []


def test_launch_vnc_server_raises_the_last_error(monkeypatch):
    def get_url(_self):
        raise RuntimeError("boom\n")

    slept = []
    monkeypatch.setattr(VMWare, "get_vmware_wss_url", get_url)
    monkeypatch.setattr(vmware_module, "time", types.SimpleNamespace(sleep=slept.append))
    runtime_vars.set_var("VMWARE_VNC_OVER_WS_REQUEST_ATTEMPTS", 0)
    runtime_vars.set_var("VMWARE_VNC_OVER_WS_REQUEST_DELAY", 0)
    with pytest.raises(RuntimeError, match=r"^boom$"):
        VMWare().launch_vnc_server(1234)


def test_deduce_url_from_vars_follows_the_perl_checks():
    console = ConsoleStub(hostname="foo")
    assert deduce_url_from_vars(console) is None
    runtime_vars.set_var("VMWARE_VNC_OVER_WS", 1)
    assert deduce_url_from_vars(console) is None
    console.hostname = "virsh-guest-host"
    runtime_vars.set_var("VIRSH_GUEST", "virsh-guest-host")
    with pytest.raises(RuntimeError, match="VMWARE_VNC_OVER_WS set but not VMWARE_HOST"):
        deduce_url_from_vars(console)
    runtime_vars.set_var("VMWARE_HOST", "the-host")
    with pytest.raises(RuntimeError, match="VMWARE_VNC_OVER_WS set but not VMWARE_PASSWORD"):
        deduce_url_from_vars(console)
    runtime_vars.set_var("VMWARE_PASSWORD", "bar")
    assert deduce_url_from_vars(console) == "https://root:bar@the-host"
    runtime_vars.set_var("VMWARE_USERNAME", "foo@bar")
    runtime_vars.set_var("VMWARE_PASSWORD", "baz%20qux")
    console.original_hostname = "virsh-guest-host"
    console.hostname = "127.0.0.1"
    assert deduce_url_from_vars(console) == "https://foo%40bar:baz%2520qux@the-host"


def test_setup_for_vnc_console_without_a_url_is_a_noop():
    assert setup_for_vnc_console(ConsoleStub()) is None


def test_setup_for_vnc_console_starts_the_handler(monkeypatch):
    console = ConsoleStub(hostname="guest", port=12345, url="https://root:secret%23@foo.bar")
    launched = []
    logged = []
    monkeypatch.setattr(VMWare, "launch_vnc_server", lambda _self, port: launched.append(port))
    monkeypatch.setattr(vmware_module.log, "diag", logged.append)
    helper = setup_for_vnc_console(console)
    assert isinstance(helper, VMWare)
    assert console._vmware_handler is helper
    assert console.original_hostname == "guest"
    assert console.hostname == "127.0.0.1"
    assert console.description == "VNC over WebSockets server provided by VMWare"
    assert helper.host == "foo.bar"
    assert helper.password == "secret#"
    assert launched == [12345]
    assert logged == ["Establishing VNC connection over WebSockets via https://foo.bar"]
    assert "secret" not in logged[0]


def test_setup_for_vnc_console_reuses_the_port_handler_across_vnc_objects(monkeypatch):
    first = ConsoleStub(hostname="guest", port=12345, url="https://root:secret@foo.bar")
    second = ConsoleStub(hostname="guest", port=12345, url="https://root:secret@foo.bar")
    launched = []
    monkeypatch.setattr(
        VMWare,
        "launch_vnc_server",
        lambda self, port: launched.append((self, port)),
    )
    monkeypatch.setattr(vmware_module.log, "diag", lambda _message: None)

    first_handler = setup_for_vnc_console(first)
    second_handler = setup_for_vnc_console(second)

    assert second_handler is first_handler
    assert launched == [(first_handler, 12345), (first_handler, 12345)]


def test_setup_for_vnc_console_reuses_the_handler_and_defaults_the_port(monkeypatch):
    console = ConsoleStub(hostname="guest", port=None, url="https://foo.bar", original="saved")
    existing = VMWare()
    console._vmware_handler = existing
    launched = []
    monkeypatch.setattr(VMWare, "launch_vnc_server", lambda _self, port: launched.append(port))
    monkeypatch.setattr(vmware_module.log, "diag", lambda _message: None)
    assert setup_for_vnc_console(console) is existing
    assert console.original_hostname == "saved"
    assert launched == [5900]


def test_setup_for_vnc_console_deduces_the_url(monkeypatch):
    console = ConsoleStub(hostname="guest")
    runtime_vars.set_var("VMWARE_VNC_OVER_WS", 1)
    runtime_vars.set_var("VIRSH_GUEST", "guest")
    runtime_vars.set_var("VMWARE_HOST", "the-host")
    runtime_vars.set_var("VMWARE_PASSWORD", "bar")
    launched = []
    monkeypatch.setattr(VMWare, "launch_vnc_server", lambda _self, port: launched.append(port))
    monkeypatch.setattr(vmware_module.log, "diag", lambda _message: None)
    helper = setup_for_vnc_console(console)
    assert helper.host == "the-host"
    assert helper.username == "root"
    assert launched == [5900]
