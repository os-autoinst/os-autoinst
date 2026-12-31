# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""VMware WebSocket console helper mirroring consoles/VMWare.pm."""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from xml.sax.saxutils import escape

from os_autoinst import log
from os_autoinst import vars as runtime_vars
from os_autoinst.console.vmware_soap import (
    VMWARE_AUTH_FAILURE,
    _find_text,
    _first_cookie,
    _get_vmware_error,
    _prepare_vmware_request,
    _UserAgent,
    _without_credentials,
)


class VMWare:
    """VMware WebSocket helper with the attributes of consoles/VMWare.pm."""

    def __init__(
        self,
        testapi_console: str = "sut",
        args: dict[str, object] | None = None,
        *,
        backend: object = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create a helper; console arguments are accepted for registry compatibility."""
        _ = testapi_console, args, backend, variables
        self.protocol = "https"
        self.host: str | None = None
        self.vm_id: str | None = None
        self.username: str | None = "root"
        self.password: str | None = None
        self.dewebsockify_pid: int | None = None
        self._vmware_ua: _UserAgent | None = None

    def configure_from_url(self, url: str) -> None:
        """Take protocol, host, credentials and VM ID from a URL."""
        parts = urlsplit(url)
        self.protocol = parts.scheme
        self.host = parts.hostname
        self.username = unquote(parts.username) if parts.username is not None else None
        self.password = unquote(parts.password) if parts.password is not None else None
        if len(parts.path) > 1:
            self.vm_id = unquote(parts.path[1:])

    def get_vmware_wss_url(self) -> tuple[str, str]:  # ruff: ignore[too-many-locals]
        """Log in to VMware and return its WebSocket URL and session cookie."""
        protocol = self.protocol or self._die("No protocol specified\n")
        host = self.host or self._die("No VMWare host specified\n")
        api_url = f"{protocol}://{host}/sdk"
        username = escape(self.username or "")
        password = escape(self.password or "")
        vm_id = escape(str(self.vm_id or runtime_vars.get_var("VIRSH_VM_ID", "")))
        auth_xml = (
            '<Envelope xmlns="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><Header><operationID>esxui-8fb8'
            '</operationID></Header><Body><Login xmlns="urn:vim25"><_this type="SessionManager">'
            f"ha-sessionmgr</_this><userName>{username}</userName><password>{password}</password>"
            "</Login></Body></Envelope>"
        )
        request_wss_xml = (
            '<Envelope xmlns="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><Header><operationID>esxui-c51d'
            '</operationID></Header><Body><AcquireTicket xmlns="urn:vim25"><_this type='
            f'"VirtualMachine">{vm_id}</_this><ticketType>webmks</ticketType></AcquireTicket>'
            "</Body></Envelope>"
        )
        ua = self._vmware_ua
        if ua is None:
            ua = self._vmware_ua = _UserAgent()
        ua.empty_cookie_jar()
        auth_txn, auth_headers = _prepare_vmware_request(ua, api_url, auth_xml)
        auth_headers["Cookie"] = "vmware_client=VMware"
        ua.insecure(runtime_vars.get_var("VMWARE_VNC_OVER_WS_INSECURE", 0))
        ua.start(auth_txn)
        auth_error = _get_vmware_error(auth_txn.result.dom)
        if auth_error:
            msg = f"VMWare auth request failed: {auth_error}\n"
            raise RuntimeError(msg)
        request_wss_txn, _headers = _prepare_vmware_request(ua, api_url, request_wss_xml)
        ua.start(request_wss_txn)
        result = request_wss_txn.result
        url_error = _get_vmware_error(result.dom)
        if url_error:
            msg = f"VMWare web socket URL request failed: {url_error}\n"
            raise RuntimeError(msg)
        wss_url = _find_text(result.dom, "url")
        if not wss_url:
            msg = f"VMWare did not return a web socket URL, it responsed:\n{result.body}"
            raise RuntimeError(msg)
        cookie = _first_cookie(request_wss_txn.req.cookies)
        if not cookie:
            msg = "VMWare did not return a session cookie\n"
            raise RuntimeError(msg)
        return wss_url, cookie

    @staticmethod
    def _die(message: str) -> None:
        raise RuntimeError(message)

    def _cleanup_previous_dewebsockify_process(self) -> None:
        """Stop a dewebsockify process left from a previous attempt."""
        pid = self.dewebsockify_pid
        if pid is None:
            return
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, 15)
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, 0)
        self.dewebsockify_pid = None

    def _start_dewebsockify_process(
        self,
        listen_port: int,
        websockets_url: str,
        session: str,
        log_level: str | None = None,
    ) -> int | None:
        """Fork dewebsockify and return its pid in the parent."""
        args = [
            f"{Path(__file__).resolve().parents[2]}/script/dewebsockify",
            "--listenport",
            str(listen_port),
            "--websocketurl",
            str(websockets_url),
            "--cookie",
            f"vmware_client=VMware; {session}",
        ]
        if log_level:
            args += ["--loglevel", log_level]
        if runtime_vars.get_var("VMWARE_VNC_OVER_WS_INSECURE"):
            args.append("--insecure")
        pid = os.fork()
        if pid:
            self.dewebsockify_pid = pid
            return pid
        os.execv(args[0], args)  # ruff: ignore[start-process-with-no-shell]
        return None

    def launch_vnc_server(self, listen_port: int) -> int | None:
        """Request a WebSocket URL, retrying transient failures, and start dewebsockify."""
        self._cleanup_previous_dewebsockify_process()
        attempts = runtime_vars.get_var("VMWARE_VNC_OVER_WS_REQUEST_ATTEMPTS", 11)
        delay = runtime_vars.get_var("VMWARE_VNC_OVER_WS_REQUEST_DELAY", 5)
        error = ""
        for remaining in range(int(attempts), -1, -1):
            try:
                websockets_url, session = self.get_vmware_wss_url()
            except Exception as err:
                if VMWARE_AUTH_FAILURE in str(err):
                    raise
                error = str(err).rstrip("\n")
                log.diag(f"{error}, trying {remaining} more times")
                time.sleep(float(delay))
                continue
            return self._start_dewebsockify_process(listen_port, websockets_url, session)
        raise RuntimeError(error)


def deduce_url_from_vars(vnc_console: object) -> str | None:
    """Return the WebSocket URL deduced from job variables, or None."""
    if not runtime_vars.get_var("VMWARE_VNC_OVER_WS"):
        return None
    hostname = getattr(vnc_console, "original_hostname", None) or getattr(vnc_console, "hostname", None)
    if (hostname or "") != (runtime_vars.get_var("VIRSH_GUEST") or ""):
        return None
    host = runtime_vars.get_var("VMWARE_HOST")
    if not host:
        msg = "VMWARE_VNC_OVER_WS set but not VMWARE_HOST\n"
        raise RuntimeError(msg)
    user = runtime_vars.get_var("VMWARE_USERNAME", "root")
    password = runtime_vars.get_var("VMWARE_PASSWORD")
    if not password:
        msg = "VMWARE_VNC_OVER_WS set but not VMWARE_PASSWORD\n"
        raise RuntimeError(msg)
    encoded_user = quote(str(user), safe="")
    encoded_password = quote(str(password), safe="")
    return f"https://{encoded_user}:{encoded_password}@{host}"


_vmware_handlers: dict[int, VMWare] = {}


def setup_for_vnc_console(vnc_console: object) -> VMWare | None:
    """Start dewebsockify for a VNC console that uses VMware over WebSockets."""
    ws_url = getattr(vnc_console, "vmware_vnc_over_ws_url", None) or deduce_url_from_vars(vnc_console)
    if not ws_url:
        return None
    port = getattr(vnc_console, "port", None) or 5900
    handler = getattr(vnc_console, "_vmware_handler", None)
    if handler is None:
        handler = _vmware_handlers.get(port)
    if handler is None:
        handler = VMWare()
    _vmware_handlers[port] = handler
    vnc_console._vmware_handler = handler  # ruff: ignore[private-member-access]
    log.diag(f"Establishing VNC connection over WebSockets via {_without_credentials(str(ws_url))}")
    if not getattr(vnc_console, "original_hostname", None):
        vnc_console.original_hostname = vnc_console.hostname  # type: ignore[attr-defined]
    vnc_console.hostname = "127.0.0.1"  # type: ignore[attr-defined]
    vnc_console.description = "VNC over WebSockets server provided by VMWare"  # type: ignore[attr-defined]
    handler.configure_from_url(str(ws_url))
    handler.launch_vnc_server(port)
    return handler
