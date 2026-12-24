# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SOAP request and response helpers mirroring consoles/VMWare.pm."""

from __future__ import annotations

import ssl
import urllib.request
import xml.etree.ElementTree as ET  # ruff: ignore[suspicious-xml-etree-import]
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit

if TYPE_CHECKING:
    from xml.etree.ElementTree import Element


HTTP_TIMEOUT = 60
SOAP_ACTION = "urn:vim25/7.0.2.0"
VMWARE_AUTH_FAILURE = "incorrect user name or password"
SHA512_DIGEST_LENGTH = 128


def _parse_dom(body: str) -> Element | None:
    """Parse a SOAP response body, returning None for an empty or invalid body."""
    if not body.strip():
        return None
    try:
        return ET.fromstring(body)  # ruff: ignore[suspicious-xml-element-tree-usage]
    except ET.ParseError:
        return None


def _element_text(dom: Element | None, tag: str) -> str | None:
    """Return the text of the first matching element regardless of XML namespace."""
    if dom is None:
        return None
    for element in dom.iter():
        if str(element.tag).rsplit("}", 1)[-1] == tag:
            return element.text
    return None


def _get_vmware_error(dom: Element | None) -> str:
    """Return the faultstring of a SOAP response, or an empty string."""
    text = _element_text(dom, "faultstring")
    return text or ""


def _find_text(dom: Element | None, tag: str) -> str | None:
    """Return the text of the first matching element."""
    return _element_text(dom, tag)


def _first_cookie(cookies: list[str]) -> str | None:
    """Return the name/value part of the first Set-Cookie header."""
    if not cookies:
        return None
    return cookies[0].split(";", 1)[0]


def _post(api_url: str, body: str, headers: dict[str, str], *, insecure: bool) -> tuple[str, list[str]]:
    """POST a SOAP request and return the response body and Set-Cookie headers."""
    request = urllib.request.Request(  # ruff: ignore[suspicious-url-open-usage]
        api_url, data=body.encode(), headers=headers, method="POST"
    )
    context = None
    if insecure:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(  # ruff: ignore[suspicious-url-open-usage]
            request, timeout=HTTP_TIMEOUT, context=context
        ) as response:
            response_body = response.read().decode()
            cookies = response.headers.get_all("Set-Cookie") or []
    except OSError as err:
        msg = f"VMWare request failed: {err}"
        raise RuntimeError(msg) from err
    return response_body, cookies


class _Request:
    """HTTP request data shared with the SOAP request builder."""

    def __init__(self, method: str, url: str) -> None:
        """Create a request without a body or headers."""
        self.method = method
        self.url = url
        self.body = ""
        self.headers: dict[str, str] = {}
        self.cookies: list[str] = []


class _Transaction:
    """Transaction holding its request and the response body."""

    def __init__(self, method: str, url: str) -> None:
        """Create a transaction with an empty result."""
        self.req = _Request(method, url)
        self.result = _Result("")


class _Result:
    """SOAP response body and its parsed DOM."""

    def __init__(self, body: str) -> None:
        """Store the body and parse it."""
        self.body = body
        self.dom = _parse_dom(body)


class _UserAgent:
    """Minimal HTTP user agent with the cookie semantics the SOAP exchange needs."""

    def __init__(self) -> None:
        """Create an agent without cookies and with certificate checks enabled."""
        self._insecure = False
        self._cookie_jar: list[str] = []

    def insecure(self, value: object) -> None:
        """Disable certificate verification when the configuration asks for it."""
        self._insecure = bool(value)

    def empty_cookie_jar(self) -> None:
        """Forget cookies from a previous login."""
        self._cookie_jar.clear()

    def build_tx(self, method: str, url: str) -> _Transaction:
        """Build a transaction carrying the current cookies."""
        transaction = _Transaction(method, url)
        transaction.req.cookies = list(self._cookie_jar)
        return transaction

    def start(self, transaction: _Transaction) -> None:
        """Send a transaction and keep the cookies the server returns."""
        headers = dict(transaction.req.headers)
        if transaction.req.cookies and "Cookie" not in headers:
            headers["Cookie"] = "; ".join(transaction.req.cookies)
        body, cookies = _post(transaction.req.url, transaction.req.body, headers, insecure=self._insecure)
        self._cookie_jar = [cookie for raw in cookies if (cookie := _first_cookie([raw]))]
        transaction.result = _Result(body)


def _prepare_vmware_request(ua: _UserAgent, api_url: str, xml: str) -> tuple[_Transaction, dict[str, str]]:
    """Build a SOAP POST request and return it with its mutable headers."""
    transaction = ua.build_tx("POST", api_url)
    headers = transaction.req.headers
    transaction.req.body = xml
    headers["SOAPAction"] = SOAP_ACTION
    headers["Content-Type"] = "text/xml"
    headers["Content-Length"] = str(len(xml.encode()))
    return transaction, headers


def _without_credentials(url: str) -> str:
    """Strip user information so a logged URL never contains a password."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))
