# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-init, no-self-use, private-member-access, magic-value-comparison, hardcoded-password-string]

import io
import sys
from types import SimpleNamespace

import pytest
from backend_helpers import FakeConsole
from os_autoinst.backend import generalhw as generalhw_module
from os_autoinst.backend.base import Backend
from os_autoinst.backend.errors import BackendError, BackendNotImplementedError, LegacyConsoleError
from os_autoinst.backend.generalhw import VIDEO_CONSOLE_CLASS, VNC_CONSOLE_CLASS, GeneralhwBackend
from os_autoinst.console.registry import ConsoleRegistry

CONSOLE = "sut"
SERIAL_GRAB = ("start_serial_grab",)


class Recorder:
    def __init__(self):
        self.events = []
        self.retcode = 0

    def system(self, cmd):
        self.events.append(("cmd", *cmd))
        return self.retcode

    def sleep(self, seconds):
        self.events.append(("sleep", seconds))

    def mark_start_serial_grab(self):
        return lambda _backend: self.events.append(SERIAL_GRAB)


class FailingConsole(FakeConsole):
    def activate(self):
        raise RuntimeError("connect_remote failed")


def make_vars(cmd_dir, **extra):
    variables = {
        "WORKER_HOSTNAME": "worker-hostname",
        "GENERAL_HW_CMD_DIR": str(cmd_dir),
        "GENERAL_HW_POWERON_CMD": "ctl poweron",
        "GENERAL_HW_POWEROFF_CMD": "ctl poweroff",
        "GENERAL_HW_EJECT_CMD": "ctl eject",
        "GENERAL_HW_SOL_CMD": "ctl console",
        "GENERAL_HW_SOL_ARGS": "console",
        "GENERAL_HW_FLASH_CMD": "ctl flash",
        "GENERAL_HW_FLASH_ARGS": "light",
        "GENERAL_HW_VNC_IP": "vnc.server",
        "GENERAL_HW_VNC_PORT": 5900,
        "HDD_1": "/hdd",
        "HDDSIZEGB_1": 5,
    }
    variables.update(extra)
    return variables


def make_registry(variables, **env):
    return ConsoleRegistry(
        {},
        classes={VNC_CONSOLE_CLASS: FakeConsole, VIDEO_CONSOLE_CLASS: FakeConsole},
        env={"OS_AUTOINST_IMPL_CONSOLE_SUT": "python", **env},
        variables=variables,
    )


@pytest.fixture
def cmd_dir(tmp_path):
    directory = tmp_path / "bin"
    directory.mkdir()
    return directory


@pytest.fixture
def variables(cmd_dir, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return make_vars(cmd_dir)


@pytest.fixture
def recorder(monkeypatch):
    records = Recorder()
    monkeypatch.setattr(generalhw_module, "_system", records.system)
    monkeypatch.setattr(generalhw_module, "_sleep", records.sleep)
    return records


def make_backend(variables=None, registry=None):
    return GeneralhwBackend({} if variables is None else variables, registry=registry)


def test_backend_requires_worker_hostname():
    with pytest.raises(BackendError, match="Need variable WORKER_HOSTNAME"):
        GeneralhwBackend({})
    assert isinstance(GeneralhwBackend({"WORKER_HOSTNAME": ""}), GeneralhwBackend)


def test_backend_selection_returns_the_generalhw_backend():
    assert isinstance(Backend({"BACKEND": "generalhw", "WORKER_HOSTNAME": "worker"}), GeneralhwBackend)


def test_backend_selection_without_a_backend_stays_legacy():
    assert type(Backend({"WORKER_HOSTNAME": "worker"})) is Backend


def test_start_vm_flashes_restarts_and_starts_the_serial_grab(variables, recorder, monkeypatch):
    monkeypatch.setattr(GeneralhwBackend, "start_serial_grab", recorder.mark_start_serial_grab())
    backend = make_backend(variables, make_registry(variables))

    assert backend.do_start_vm() == {}
    assert recorder.events == [
        ("cmd", f"{variables['GENERAL_HW_CMD_DIR']}/ctl", "poweroff"),
        ("cmd", f"{variables['GENERAL_HW_CMD_DIR']}/ctl", "flash", "light", "/hdd", "5G"),
        ("cmd", f"{variables['GENERAL_HW_CMD_DIR']}/ctl", "poweroff"),
        ("sleep", 3),
        ("cmd", f"{variables['GENERAL_HW_CMD_DIR']}/ctl", "poweron"),
        SERIAL_GRAB,
    ]
    assert backend.console_registry.console(CONSOLE).args["hostname"] == "vnc.server"


def test_start_vm_without_flash_does_not_flash(variables, recorder, monkeypatch):
    variables.pop("GENERAL_HW_FLASH_CMD")
    monkeypatch.setattr(GeneralhwBackend, "start_serial_grab", recorder.mark_start_serial_grab())
    backend = make_backend(variables, make_registry(variables))
    ctl = f"{variables['GENERAL_HW_CMD_DIR']}/ctl"

    assert backend.do_start_vm() == {}
    assert recorder.events == [("cmd", ctl, "poweroff"), ("sleep", 3), ("cmd", ctl, "poweron"), SERIAL_GRAB]


def test_start_vm_selects_the_video_stream_console(variables, recorder, monkeypatch):
    variables.pop("GENERAL_HW_VNC_IP")
    variables["GENERAL_HW_VIDEO_STREAM_URL"] = "udp://@:5004"
    variables["GENERAL_HW_INPUT_CMD"] = "ctl input"
    monkeypatch.setattr(GeneralhwBackend, "start_serial_grab", recorder.mark_start_serial_grab())
    backend = make_backend(variables, make_registry(variables))

    assert backend.do_start_vm() == {}
    assert recorder.events[-1] == SERIAL_GRAB
    console = backend.console_registry.console(CONSOLE)
    assert console.args["url"] == "udp://@:5004"
    assert console.args["input_cmd"] == f"{variables['GENERAL_HW_CMD_DIR']}/ctl input"


def test_start_vm_skips_the_serial_grab_without_serial(variables, recorder, monkeypatch):
    variables["GENERAL_HW_NO_SERIAL"] = 1
    monkeypatch.setattr(GeneralhwBackend, "start_serial_grab", recorder.mark_start_serial_grab())
    backend = make_backend(variables, make_registry(variables))

    backend.do_start_vm()
    assert SERIAL_GRAB not in recorder.events


def test_start_vm_starts_the_serial_grab_for_the_hardware_console_log(variables, recorder, monkeypatch):
    variables["GENERAL_HW_NO_SERIAL"] = 1
    variables["HARDWARE_CONSOLE_LOG"] = 1
    monkeypatch.setattr(GeneralhwBackend, "start_serial_grab", recorder.mark_start_serial_grab())
    backend = make_backend(variables, make_registry(variables))

    backend.do_start_vm()
    assert recorder.events[-1] == SERIAL_GRAB


def test_compute_hdd_args_passes_every_disk(variables):
    variables["NUMDISKS"] = "2"
    variables["HDD_2"] = "/hdd2"
    variables["HDDSIZEGB_2"] = "10"

    assert make_backend(variables).compute_hdd_args() == ["/hdd", "5G", "/hdd2", "10G"]


def test_compute_hdd_args_falls_back_to_the_shared_size(variables):
    variables["HDDSIZEGB"] = 15
    variables.pop("HDDSIZEGB_1")

    assert make_backend(variables).compute_hdd_args() == ["/hdd", "15G"]


def test_compute_hdd_args_falls_back_to_the_default_size(variables):
    variables.pop("HDDSIZEGB_1")

    assert make_backend(variables).compute_hdd_args() == ["/hdd", f"{generalhw_module.DEFAULT_HDD_SIZE_GB}G"]


def test_compute_hdd_args_without_hdd_1_is_empty(variables):
    variables.pop("HDD_1")

    assert make_backend(variables).compute_hdd_args() == []


def test_compute_hdd_args_requires_every_disk_path(variables):
    variables["NUMDISKS"] = 2

    with pytest.raises(BackendError, match="Need variable HDD_2"):
        make_backend(variables).compute_hdd_args()


def test_stop_vm_powers_off_and_disables_consoles(variables, recorder):
    backend = make_backend(variables, make_registry(variables))
    backend.console_registry.add_console(CONSOLE, {}, VNC_CONSOLE_CLASS)
    console = backend.console_registry.console(CONSOLE)

    assert backend.do_stop_vm() == {}
    assert recorder.events == [("cmd", f"{variables['GENERAL_HW_CMD_DIR']}/ctl", "poweroff")]
    assert console.disabled == 1


def test_stop_vm_without_serial_does_not_stop_the_grab(variables, recorder, monkeypatch):
    variables["GENERAL_HW_NO_SERIAL"] = 1
    stopped = []
    monkeypatch.setattr(GeneralhwBackend, "stop_serial_grab", lambda _backend: stopped.append(1))
    backend = make_backend(variables, make_registry(variables))

    assert backend.do_stop_vm() == {}
    assert stopped == []


def test_is_shutdown_without_a_probe_is_unknown(variables, recorder):
    assert make_backend(variables).is_shutdown() == -1
    assert recorder.events == []


def test_is_shutdown_reports_a_powered_off_host(variables, recorder):
    variables["GENERAL_HW_IS_SHUTDOWN_CMD"] = "ctl is_shutdown"

    assert make_backend(variables).is_shutdown() is True
    assert recorder.events == [("cmd", f"{variables['GENERAL_HW_CMD_DIR']}/ctl", "is_shutdown")]


def test_is_shutdown_reports_a_running_host(variables, recorder):
    variables["GENERAL_HW_IS_SHUTDOWN_CMD"] = "ctl is_shutdown"
    recorder.retcode = 1

    assert make_backend(variables).is_shutdown() is False


def test_eject_cd_passes_the_optional_arguments(variables, recorder):
    backend = make_backend(variables)
    backend.eject_cd()
    backend.eject_cd({"id": "cd1"})
    backend.eject_cd({"force": 1})
    ctl = f"{variables['GENERAL_HW_CMD_DIR']}/ctl"

    assert recorder.events == [
        ("cmd", ctl, "eject"),
        ("cmd", ctl, "eject", "--id=cd1"),
        ("cmd", ctl, "eject", "--force"),
    ]


def test_run_cmd_error_names_the_command_and_the_variable(variables, recorder):
    recorder.retcode = -1
    ctl = f"{variables['GENERAL_HW_CMD_DIR']}/ctl"

    with pytest.raises(
        BackendError,
        match=rf"Failed to run command '{ctl} poweroff' \(deduced from test variable GENERAL_HW_POWEROFF_CMD\): -1",
    ):
        make_backend(variables).run_cmd("GENERAL_HW_POWEROFF_CMD")


def test_get_cmd_requires_the_cmd_dir(variables):
    variables.pop("GENERAL_HW_CMD_DIR")

    with pytest.raises(BackendError, match="Need variable GENERAL_HW_CMD_DIR"):
        make_backend(variables).get_cmd("GENERAL_HW_POWEROFF_CMD")


def test_get_cmd_requires_a_cmd_dir_directory(variables):
    variables["GENERAL_HW_CMD_DIR"] = "does-not-exist"

    with pytest.raises(BackendError, match="GENERAL_HW_CMD_DIR is not pointing to a directory"):
        make_backend(variables).get_cmd("GENERAL_HW_POWEROFF_CMD")


def test_get_cmd_requires_the_command_variable(variables):
    variables.pop("GENERAL_HW_POWERON_CMD")

    with pytest.raises(BackendError, match="Need test variable 'GENERAL_HW_POWERON_CMD'"):
        make_backend(variables).get_cmd("GENERAL_HW_POWERON_CMD")


def test_get_cmd_uses_only_the_base_name_of_the_command(variables):
    variables["GENERAL_HW_POWERON_CMD"] = "/somewhere/else/ctl poweron"

    assert make_backend(variables).get_cmd("GENERAL_HW_POWERON_CMD") == (
        f"{variables['GENERAL_HW_CMD_DIR']}/ctl poweron"
    )


def test_power_runs_the_power_commands(recorder, variables):
    backend = make_backend(variables)
    backend.power({"action": "on"})
    backend.power({"action": "off"})

    assert recorder.events == [
        ("cmd", f"{variables['GENERAL_HW_CMD_DIR']}/ctl", "poweron"),
        ("cmd", f"{variables['GENERAL_HW_CMD_DIR']}/ctl", "poweroff"),
    ]


def test_power_rejects_an_unknown_action(variables):
    with pytest.raises(BackendNotImplementedError, match="not implemented"):
        make_backend(variables).power({"action": "foo"})


def test_relogin_vnc_closes_the_socket_and_selects_the_console(variables, recorder, tmp_path):
    backend = make_backend(variables, make_registry(variables))
    socket = (tmp_path / "socket").open("wb")
    backend.vnc = SimpleNamespace(socket=socket)

    assert backend.relogin_vnc() is True
    assert socket.closed
    assert recorder.events == [("sleep", 1)]
    console = backend.console_registry.console(CONSOLE)
    assert console.args == {
        "hostname": "vnc.server",
        "port": 5900,
        "password": None,
        "depth": generalhw_module.DEFAULT_VNC_DEPTH,
        "connect_timeout": generalhw_module.CONNECT_TIMEOUT,
        "jpeg": generalhw_module.DEFAULT_VNC_JPEG,
    }
    assert console.backend is backend


def test_relogin_vnc_passes_every_configured_vnc_option(variables):
    variables["GENERAL_HW_VNC_DEPTH"] = 24
    variables["GENERAL_HW_VNC_JPEG"] = 1
    variables["GENERAL_HW_VNC_PASSWORD"] = "secret"
    backend = make_backend(variables, make_registry(variables))

    assert backend.relogin_vnc() is True
    assert backend.console_registry.console(CONSOLE).args == {
        "hostname": "vnc.server",
        "port": 5900,
        "password": "secret",
        "depth": 24,
        "connect_timeout": generalhw_module.CONNECT_TIMEOUT,
        "jpeg": 1,
    }


def test_relogin_vnc_requires_the_vnc_ip():
    backend = make_backend({"WORKER_HOSTNAME": "worker"}, make_registry({}))

    with pytest.raises(BackendError, match="Need variable GENERAL_HW_VNC_IP"):
        backend.relogin_vnc()


def test_relogin_vnc_raises_the_console_error(variables):
    registry = ConsoleRegistry(
        {},
        classes={VNC_CONSOLE_CLASS: FailingConsole},
        env={"OS_AUTOINST_IMPL_CONSOLE_SUT": "python"},
        variables=variables,
    )

    with pytest.raises(BackendError, match="connect_remote failed"):
        make_backend(variables, registry).relogin_vnc()


def test_relogin_vnc_leaves_the_console_to_the_legacy_implementation(variables):
    variables["OS_AUTOINST_IMPL_CONSOLE_SUT"] = "legacy"
    registry = ConsoleRegistry({}, env={}, variables=variables)

    with pytest.raises(LegacyConsoleError, match=CONSOLE):
        make_backend(variables, registry).relogin_vnc()


def test_reconnect_video_stream_passes_the_console_options(variables):
    variables["GENERAL_HW_VIDEO_STREAM_URL"] = "udp://@:5004"
    variables["GENERAL_HW_VIDEO_CMD_PREFIX"] = "ssh root@pikvm"
    variables["GENERAL_HW_EDID"] = "type=hdmi"
    backend = make_backend(variables, make_registry(variables))

    assert backend.reconnect_video_stream() is True
    assert backend.console_registry.console(CONSOLE).args == {
        "url": "udp://@:5004",
        "connect_timeout": generalhw_module.CONNECT_TIMEOUT,
        "video_cmd_prefix": "ssh root@pikvm",
        "input_cmd": None,
        "edid": "type=hdmi",
    }


def test_reconnect_video_stream_raises_the_console_error(variables):
    variables["GENERAL_HW_VIDEO_STREAM_URL"] = "udp://@:5004"
    registry = ConsoleRegistry(
        {},
        classes={VIDEO_CONSOLE_CLASS: FailingConsole},
        env={"OS_AUTOINST_IMPL_CONSOLE_SUT": "python"},
        variables=variables,
    )

    with pytest.raises(BackendError, match="connect_remote failed"):
        make_backend(variables, registry).reconnect_video_stream()


def test_serial_grab_captures_the_command_output(variables, tmp_path):
    variables["GENERAL_HW_CMD_DIR"] = "/usr/bin"
    variables["GENERAL_HW_SOL_CMD"] = "echo -n foo"
    variables["GENERAL_HW_SOL_ARGS"] = "infinity"
    serialfile = tmp_path / "serial0"
    backend = make_backend(variables)
    backend.serialfile = str(serialfile)

    backend.start_serial_grab()
    assert backend.serialpid == backend.serial_process.pid
    backend.serial_process.wait()
    assert serialfile.read_text() == "foo infinity"


def test_serial_grab_cmd_duplicates_the_output_only_for_the_hardware_console_log(variables):
    backend = make_backend(variables)
    plain = f"{variables['GENERAL_HW_CMD_DIR']}/ctl console console"

    assert backend._serial_grab_cmd() == plain
    variables["HARDWARE_CONSOLE_LOG"] = 1
    assert backend._serial_grab_cmd() == f"{plain} 2>&1 | tee -a ulogs/hardware-console-log.txt"


def test_serial_grab_writes_the_hardware_console_log(variables, tmp_path):
    variables["GENERAL_HW_CMD_DIR"] = "/usr/bin"
    variables["GENERAL_HW_SOL_CMD"] = "echo -n foo"
    variables["GENERAL_HW_SOL_ARGS"] = "infinity"
    variables["HARDWARE_CONSOLE_LOG"] = 1
    serialfile = tmp_path / "serial0"
    backend = make_backend(variables)
    backend.serialfile = str(serialfile)

    backend.start_serial_grab()
    backend.serial_process.wait()
    assert serialfile.read_text() == "foo infinity"
    assert (tmp_path / "ulogs" / "hardware-console-log.txt").read_text() == "foo infinity"


def test_serial_grab_without_serial_writes_only_the_hardware_console_log(variables, tmp_path):
    variables["GENERAL_HW_CMD_DIR"] = "/usr/bin"
    variables["GENERAL_HW_SOL_CMD"] = "echo -n foo"
    variables["GENERAL_HW_SOL_ARGS"] = "infinity"
    variables["GENERAL_HW_NO_SERIAL"] = 1
    variables["HARDWARE_CONSOLE_LOG"] = 1
    serialfile = tmp_path / "serial0"
    serialfile.write_text("")
    backend = make_backend(variables)
    backend.serialfile = str(serialfile)

    backend.start_serial_grab()
    backend.serial_process.wait()
    assert not serialfile.read_text()
    assert (tmp_path / "ulogs" / "hardware-console-log.txt").read_text() == "foo infinity"


def test_stop_serial_grab_terminates_the_grab(variables):
    variables["GENERAL_HW_CMD_DIR"] = "/usr/bin"
    variables["GENERAL_HW_SOL_CMD"] = "echo -n foo && sleep"
    backend = make_backend(variables)

    backend.start_serial_grab()
    process = backend.serial_process
    assert backend.stop_serial_grab() != -1
    assert process.poll() is not None
    assert backend.stop_serial_grab() == -1


def test_stop_serial_grab_without_a_grab():
    assert make_backend({"WORKER_HOSTNAME": "worker"}).stop_serial_grab() == 0


def test_extract_assets_runs_the_image_command(variables, recorder):
    variables["GENERAL_HW_IMAGE_CMD"] = "ctl image"
    variables["GENERAL_HW_IMAGE_ARGS"] = "fast"
    backend = make_backend(variables)

    backend.do_extract_assets({"name": "foo", "dir": "bar", "hdd_num": 42})
    assert recorder.events == [("cmd", f"{variables['GENERAL_HW_CMD_DIR']}/ctl", "image", "fast", "41", "bar/foo")]


def test_extract_assets_rejects_pflash_variables(variables):
    with pytest.raises(BackendError, match="extracting pflash vars not supported"):
        make_backend(variables).do_extract_assets({"name": "foo", "dir": "bar", "hdd_num": 42, "pflash_vars": 1})


def test_check_socket_delegates_to_the_base_command_pipe(variables):
    assert make_backend(variables).check_socket(io.BytesIO()) is False


def test_system_runs_a_real_command():
    assert generalhw_module._system([sys.executable, "-c", "import sys; sys.exit(3)"]) == 3
    assert generalhw_module._system([sys.executable, "-c", "pass"]) == 0
