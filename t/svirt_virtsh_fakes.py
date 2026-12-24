# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]

from os_autoinst.console.ssh_virtsh import SshVirtshError


class FakeChannel:
    def __init__(self, write_result=None):
        self.written = []
        self.write_result = write_result
        self.eof_sent = False
        self.closed = False

    def write(self, data):
        self.written.append(data)
        return len(data) if self.write_result is None else self.write_result

    def send_eof(self):
        self.eof_sent = True

    def close(self):
        self.closed = True


class FakeSsh:
    def __init__(self):
        self.die_errors = []

    def die_with_error(self, msg=""):
        self.die_errors.append(msg)
        raise SshVirtshError(msg or "ssh command failed")


class FakeBackend:
    def __init__(self):
        self.ssh_cmds = []
        self.ssh_calls = []
        self.serial_grab_started = []
        self.serial_grab_stopped = []
        self.stopped_svirt = 0
        self.ssh_closed = 0
        self.run_ssh_cmd_result = (0, "output_stdout", "output_stderr")
        self.ssh = FakeSsh()
        self.serial_console_requests = []
        self.channel = FakeChannel()

    def run_ssh_cmd(self, cmd, **kwargs):
        self.ssh_cmds.append((cmd, kwargs))
        return self.run_ssh_cmd_result

    def run_ssh(self, cmd, *, blocking=True, **kwargs):
        self.ssh_calls.append((cmd, kwargs))
        return (self.ssh, self.channel)

    def start_serial_grab(self, name):
        self.serial_grab_started.append(name)

    def stop_serial_grab(self, name):
        self.serial_grab_stopped.append(name)

    def do_stop_vm_svirt(self):
        self.stopped_svirt += 1

    def close_ssh_connections(self):
        self.ssh_closed += 1

    def open_serial_console_via_ssh(self, domain, **kwargs):
        self.serial_console_requests.append((domain, kwargs))
        mock_ssh = MockSshConn()
        mock_chan = MockSshChan()
        return (mock_ssh, mock_chan)


class MockSshConn:
    def __init__(self):
        self.disconnected = False

    def disconnect(self):
        self.disconnected = True


class MockSshChan:
    def blocking(self):
        return False

    def read(self, size):
        return None

    def write(self, data):
        return len(data)


class SequencedBackend(FakeBackend):
    def __init__(self, results):
        super().__init__()
        self.results = list(results)

    def run_ssh_cmd(self, cmd, **kwargs):
        self.ssh_cmds.append((cmd, kwargs))
        return self.results.pop(0) if self.results else self.run_ssh_cmd_result
