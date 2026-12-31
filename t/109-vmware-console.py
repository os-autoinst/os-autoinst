# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[import-private-name, private-member-access]

import pytest
from vmware_helpers import FakeResponse

from os_autoinst.console import vmware_soap as vmware_module
from os_autoinst.console.vmware_soap import (
    _find_text,
    _first_cookie,
    _get_vmware_error,
    _parse_dom,
    _post,
    _prepare_vmware_request,
    _without_credentials,
)


def test_post_sends_the_soap_request_and_reads_cookies(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout, context):
        captured["url"] = request.full_url
        captured["data"] = request.data
        captured["headers"] = dict(request.header_items())
        captured["timeout"] = timeout
        captured["context"] = context
        return FakeResponse("<ok/>", ["a=b; Path=/", "c=d"])

    monkeypatch.setattr(vmware_module.urllib.request, "urlopen", fake_urlopen)
    body, cookies = _post("https://host/sdk", "<xml/>", {"SOAPAction": "urn"}, insecure=False)
    assert body == "<ok/>"
    assert cookies == ["a=b; Path=/", "c=d"]
    assert captured["url"] == "https://host/sdk"
    assert captured["data"] == b"<xml/>"
    assert captured["headers"]["Soapaction"] == "urn"
    assert captured["timeout"] == vmware_module.HTTP_TIMEOUT
    assert captured["context"] is None


def test_post_uses_an_unverified_context_when_configured(monkeypatch):
    context = vmware_module.ssl.create_default_context()
    monkeypatch.setattr(vmware_module.ssl, "create_default_context", lambda: context)
    contexts = []

    def fake_urlopen(_request, timeout, context):
        contexts.append(context)
        return FakeResponse("")

    monkeypatch.setattr(vmware_module.urllib.request, "urlopen", fake_urlopen)
    _post("https://host/sdk", "", {}, insecure=True)
    assert contexts == [context]
    assert context.check_hostname is False
    assert context.verify_mode == vmware_module.ssl.CERT_NONE


def test_post_wraps_transport_errors(monkeypatch):
    def failing_urlopen(*_args, **_kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(vmware_module.urllib.request, "urlopen", failing_urlopen)
    with pytest.raises(RuntimeError, match="VMWare request failed: connection refused"):
        _post("https://host/sdk", "", {}, insecure=False)


def test_first_cookie_handles_missing_and_attributes():
    assert _first_cookie([]) is None
    assert _first_cookie(["vmware_soap_session=abc; Path=/"]) == "vmware_soap_session=abc"
    assert _first_cookie(["plain"]) == "plain"


def test_parse_dom_and_error_lookup():
    assert _parse_dom("") is None
    assert _parse_dom("   ") is None
    assert _parse_dom("not xml") is None
    dom = _parse_dom("<Envelope><faultstring>bad</faultstring></Envelope>")
    assert _get_vmware_error(dom) == "bad"
    assert not _get_vmware_error(None)
    assert not _get_vmware_error(_parse_dom("<Envelope/>"))
    assert not _get_vmware_error(_parse_dom("<Envelope><faultstring/></Envelope>"))
    assert _find_text(None, "url") is None
    assert _find_text(_parse_dom("<Envelope/>"), "url") is None
    assert _find_text(_parse_dom("<Envelope><url>wss://foo</url></Envelope>"), "url") == "wss://foo"


def test_soap_element_lookup_ignores_default_namespaces():
    response = (
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
        '<soapenv:Body><AcquireTicketResponse xmlns="urn:vim25"><returnval>'
        "<url>wss://esxi/ticket/abc</url></returnval></AcquireTicketResponse></soapenv:Body>"
        "</soapenv:Envelope>"
    )
    assert _find_text(_parse_dom(response), "url") == "wss://esxi/ticket/abc"


def test_without_credentials_keeps_the_rest_of_the_url():
    assert _without_credentials("https://root:secret%23@foo.bar") == "https://foo.bar"
    assert _without_credentials("https://root:secret@foo.bar:443/sdk?x=1") == "https://foo.bar:443/sdk?x=1"
    assert _without_credentials("https://foo.bar/sdk") == "https://foo.bar/sdk"


def test_prepare_vmware_request_sets_the_perl_headers():
    ua = vmware_module._UserAgent()
    transaction, headers = _prepare_vmware_request(ua, "https://host/sdk", "<xml/>")
    assert transaction.req.method == "POST"
    assert transaction.req.url == "https://host/sdk"
    assert transaction.req.body == "<xml/>"
    assert headers["SOAPAction"] == "urn:vim25/7.0.2.0"
    assert headers["Content-Type"] == "text/xml"
    assert headers["Content-Length"] == "6"


def test_user_agent_tracks_cookies_and_insecure_mode(monkeypatch):
    responses = [("", ["vmware_soap_session=abc; Path=/"]), ("", ["", "other=1"])]
    monkeypatch.setattr(vmware_module, "_post", lambda *_args, **_kwargs: responses.pop(0))
    ua = vmware_module._UserAgent()
    ua.insecure(1)
    ua.empty_cookie_jar()
    first = ua.build_tx("POST", "https://host/sdk")
    assert first.req.cookies == []
    ua.start(first)
    assert ua._cookie_jar == ["vmware_soap_session=abc"]
    second = ua.build_tx("POST", "https://host/sdk")
    assert second.req.cookies == ["vmware_soap_session=abc"]
    ua.start(second)
    assert ua._cookie_jar == ["other=1"]
    assert ua._insecure is True


def test_user_agent_keeps_an_explicit_cookie_header(monkeypatch):
    seen = []
    monkeypatch.setattr(
        vmware_module, "_post", lambda _url, _body, headers, **_kwargs: (seen.append(headers), ("", []))[1]
    )
    ua = vmware_module._UserAgent()
    ua._cookie_jar = ["from_jar=1"]
    transaction = ua.build_tx("POST", "https://host/sdk")
    transaction.req.headers["Cookie"] = "explicit=1"
    ua.start(transaction)
    assert seen[0]["Cookie"] == "explicit=1"
