# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, undocumented-public-class, undocumented-public-method, undocumented-public-init, undocumented-magic-method, boolean-type-hint-positional-argument, boolean-default-value-positional-argument, suspicious-subprocess-import]

import subprocess

from os_autoinst import vars as runtime_vars
from os_autoinst.console import vmware_soap as soap


class FakeHeaders:
    def __init__(self, cookies):
        self.cookies = cookies

    def get_all(self, name):
        return self.cookies if name == "Set-Cookie" else None


class FakeResponse:
    def __init__(self, body, cookies=()):
        self.body = body
        self.headers = FakeHeaders(list(cookies))

    def read(self):
        return self.body.encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class RecordingUserAgent:
    def __init__(self, responses, cookies=("vmware_soap_session=session",)):
        self.responses = list(responses)
        self.session_cookies = list(cookies)
        self.jar = []
        self.insecure_value = None
        self.transactions = []

    def empty_cookie_jar(self):
        self.jar.clear()

    def insecure(self, value):
        self.insecure_value = value

    def build_tx(self, method, url):
        transaction = soap._Transaction(method, url)
        transaction.req.cookies = list(self.jar)
        return transaction

    def start(self, transaction):
        self.transactions.append(transaction)
        transaction.result = soap._Result(self.responses.pop(0))
        self.jar = list(self.session_cookies)


class ConsoleStub:
    def __init__(self, hostname="guest", port=5900, url=None, original=None):
        self.hostname = hostname
        self.port = port
        self.vmware_vnc_over_ws_url = url
        self.original_hostname = original


class StaticSvirt:
    name = "openQA-SUT-1"

    def __init__(self, result=(0, "", "")):
        self.result = result
        self.commands = []

    def run_cmd(self, cmd, wantarray=False, **kwargs):
        self.commands.append((cmd, {**kwargs, "wantarray": wantarray}))
        return self.result if wantarray else self.result[0]


class LocalSvirt:
    name = "openQA-SUT-1"

    def __init__(self):
        self.commands = []
        self.results = []

    def run_cmd(self, cmd, wantarray=False, **_kwargs):
        self.commands.append(cmd)
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            ["/bin/sh", "-c", cmd], capture_output=True, text=True, check=False
        )
        result = (completed.returncode, completed.stdout, completed.stderr)
        self.results.append(result)
        return result if wantarray else completed.returncode


class SequencedSvirt:
    name = "openQA-SUT-1"

    def __init__(self, results):
        self.results = list(results)
        self.commands = []

    def run_cmd(self, cmd, wantarray=False, **_kwargs):
        _ = wantarray
        self.commands.append(cmd)
        return self.results.pop(0)


def make_datastore(tmp_path):
    source = tmp_path / "nfs" / "iso" / "image.iso"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"verified image payload")
    datastore = tmp_path / "ds" / "openQA"
    datastore.mkdir(parents=True)
    runtime_vars.set_var("VMWARE_NFS_DATASTORE", "nfs")
    runtime_vars.set_var("VIRSH_OPENQA_BASEDIR", str(tmp_path / "nfs"))
    return source, datastore
