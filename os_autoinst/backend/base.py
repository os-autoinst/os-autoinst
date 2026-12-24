# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Backend base class mirroring backend/baseclass.pm."""

from __future__ import annotations

import base64
import contextlib
import importlib
import os
import pathlib
import signal
import time
from typing import Self

from os_autoinst import core, ipc, log, needle, state
from os_autoinst.backend.abstract import AbstractBackend
from os_autoinst.backend.capture import CaptureBackend, NamedSelect, _fileno, _variable_number
from os_autoinst.backend.consoles import ConsoleBackend
from os_autoinst.backend.errors import (
    ERR_CLOSE,
    ERR_NO_COMMAND,
    ERR_ONLY_ONE,
    ERR_UNKNOWN_BACKEND,
    ERR_UNKNOWN_COMMAND,
    BackendError,
    UnknownCommandError,
)
from os_autoinst.backend.screenshot import ScreenshotBackend
from os_autoinst.backend.serial import SerialBackend
from os_autoinst.backend.ssh_connection import SshConnectionMixin
from os_autoinst.console.registry import ConsoleRegistry

# The backend process owns three responsibilities that would otherwise be
# spread across the driver, the command server and the test API:
# * dispatch one JSON command to a method with the same name, so the Perl
#   command names stay the wire contract;
# * keep the capture loop and the console registry alive for the whole run;
# * answer the screen assertion commands from the scheduler.
# Keeping the dispatch table implicit in method names means a missing command
# fails loudly instead of being silently ignored. The assertion helpers below
# deliberately mirror backend/baseclass.pm: the scheduler polls the same
# command names and expects the same found/timeout fields, so the Python
# backend can run the unchanged distribution without a translation layer.
# The needle search uses the full reference image plus the area rectangle
# because the Rust core scales the search window by the needle dimensions.
# The margin follows backend/baseclass.pm: a full-screen search at every fifth
# second and at the deadline, a small one for the intermediate checks. The
# result carries each match rectangle so testapi can click the matched target.

_CURRENT = None
FULL_SCREEN_SEARCH_FREQUENCY = int(os.environ.get("OS_AUTOINST_FULL_SCREEN_SEARCH_FREQUENCY", "5"))
FULL_SEARCH_RATIO = 1.0
PARTIAL_SEARCH_RATIO = 0.02
SEARCH_REFERENCE_WIDTH = 1024
DEFAULT_MATCH_LEVEL = 96


class Backend(SshConnectionMixin, AbstractBackend, CaptureBackend, ScreenshotBackend, SerialBackend, ConsoleBackend):
    """The backend process: command dispatch, capture loop and console access."""

    def __new__(
        cls,
        variables: dict[str, object] | None = None,
        *_args: object,
        **_kwargs: object,
    ) -> Self:
        """Create a backend instance, delegating to the module selected by BACKEND."""
        name = (variables or {}).get("BACKEND")
        if cls is Backend and name:
            module_name = f"os_autoinst.backend.{str(name).replace('-', '_')}"
            try:
                module = importlib.import_module(module_name)
            except ModuleNotFoundError as err:
                if err.name != module_name:
                    raise
                raise BackendError(ERR_UNKNOWN_BACKEND.format(name=name)) from err
            class_name = "".join(part.capitalize() for part in module_name.rsplit(".", 1)[-1].split("_")) + "Backend"
            try:
                backend_class = getattr(module, class_name)
            except AttributeError as err:
                raise BackendError(ERR_UNKNOWN_BACKEND.format(name=name)) from err
            return super().__new__(backend_class)
        return super().__new__(cls)

    def __init__(
        self,
        variables: dict[str, object] | None = None,
        *,
        registry: ConsoleRegistry | None = None,
    ) -> None:
        """Initialise the backend with variables and an optional console registry."""
        self.variables = variables or {}
        self.update_request_interval = 0.0
        self.last_update_request = float("-inf")
        self.screenshot_interval = _variable_number(self.variables, "SCREENSHOTINTERVAL", 0.5) or 0.5
        self.last_screenshot: float | None = None
        self.last_image: object = None
        self.last_image_data: bytes | None = None
        self.reference_screenshot: object = None
        self.assert_screen_check: object = None
        self.assert_screen_last_check: object = None
        self.assert_screen_needles: list[object] = []
        self.assert_screen_candidates: list[dict[str, object]] = []
        self.assert_screen_tags: list[str] = []
        self.assert_screen_deadline = 0.0
        self.stall_detected = 0
        self.started = False
        self.serialfile = "serial0"
        self.serial_offset = 0
        self.video_frame_data: list[bytes] = []
        self.video_frame_number = 0
        self.video_encoders: dict[int, dict[str, object]] = {}
        self.external_video_encoder_image_data: list[bytes] = []
        self.vtt_caption_file: object = None
        self.min_image_similarity = 10_000
        self.min_video_similarity = 10_000
        self.xres = int(_variable_number(self.variables, "XRES", 1024))
        self.yres = int(_variable_number(self.variables, "YRES", 768))
        self.stall_detect_factor = _variable_number(self.variables, "STALL_DETECT_FACTOR", 20)
        self.needle_check_factor = _variable_number(self.variables, "NEEDLE_CHECK_FACTOR", 1)
        self.wait_time_limit = _variable_number(self.variables, "_CHKSEL_RATE_WAIT_TIME", 30)
        self.hits_limit = int(_variable_number(self.variables, "_CHKSEL_RATE_HITS", 30_000))
        self.cmdpipe: int | None = None
        self.rsppipe: int | None = None
        self.select_read = NamedSelect()
        self.select_write = NamedSelect()
        self.interleaved_cmds: list[list[object]] = []
        self.current_console: object = None
        self.current_screen: object = None
        self.encoder_pipe: int | None = None
        self.external_video_encoder_cmd_pipe: int | None = None
        self._wait_screen_change: dict[str, object] | None = None
        self._wait_still_screen: dict[str, object] | None = None
        self._postponed_cmd_token: str | None = None
        self._encoder_write_offset: dict[int, int] = {}
        self.init_ssh_connections()
        self.console_registry = registry if registry is not None else ConsoleRegistry({}, variables=self.variables)

    def resume_vm(self, _args: dict[str, object] | None = None) -> object:
        """Resume the VM CPU; the test API keeps the legacy resume_vm command."""
        return self.cont_vm()

    def set_assert_screen_timeout(self, timeout: object) -> float:
        """Set the deadline for the current screen assertion."""
        self.assert_screen_deadline = time.time() + float(timeout or 0)
        return self.assert_screen_deadline

    def set_tags_to_assert(self, args: dict[str, object] | None = None) -> dict[str, object]:
        """Resolve the requested tags into needle candidates for the search loop."""
        arguments = args or {}
        mustmatch = arguments.get("mustmatch") or []
        if isinstance(mustmatch, str):
            mustmatch = [mustmatch]
        needles: list[object] = []
        tags: list[str] = []
        for item in mustmatch:
            if not isinstance(item, str):
                continue
            tags.extend(item.split())
            needles.extend(needle.tags_search(item))
        unique: list[object] = []
        for candidate in needles:
            if candidate not in unique:
                unique.append(candidate)
        self.assert_screen_needles = unique
        self.assert_screen_tags = sorted(set(tags))
        self.assert_screen_check = arguments.get("check")
        self.assert_screen_last_check = None
        self.set_assert_screen_timeout(arguments["timeout"] if arguments.get("timeout") is not None else 90)
        if not unique:
            log.fctinfo(f"NO matching needles for {','.join(self.assert_screen_tags)}")
        return {"tags": self.assert_screen_tags}

    @staticmethod
    def _matched_area(
        match: core.Match | None,
        area: dict[str, object],
    ) -> dict[str, object]:
        match_level = float(area.get("match") or DEFAULT_MATCH_LEVEL) / 100
        similarity = match.similarity if match is not None else 0.0
        matched_area: dict[str, object] = {
            "similarity": similarity,
            "x": match.x if match is not None else 0,
            "y": match.y if match is not None else 0,
            "w": int(area["width"]),
            "h": int(area["height"]),
            "result": "ok" if match is not None and similarity >= match_level else "fail",
        }
        if area.get("click_point"):
            matched_area["click_point"] = area["click_point"]
        return matched_area

    def _search_candidate(self, candidate: object, search_ratio: float) -> list[dict[str, object]]:
        reference = candidate.get_image()
        if reference is None:
            return []
        area_definitions = getattr(candidate, "area", [])
        excludes = [area for area in area_definitions if area.get("type") == "exclude"]
        scene = self.last_image
        if excludes:
            scene = scene.copy()
            for area in excludes:
                scene.replace_rect(
                    int(area["xpos"]),
                    int(area["ypos"]),
                    int(area["width"]),
                    int(area["height"]),
                )
        try:
            matched_areas: list[dict[str, object]] = []
            for area in area_definitions:
                if area.get("type") != "match":
                    continue
                margin = int(area["margin"] + search_ratio * (SEARCH_REFERENCE_WIDTH - area["margin"]))
                roi = core.Rect(int(area["xpos"]), int(area["ypos"]), int(area["width"]), int(area["height"]))
                matched_areas.append(self._matched_area(scene.search(reference, roi, margin), area))
            return matched_areas
        finally:
            if excludes:
                scene.close()

    @staticmethod
    def _candidate_error(matched_areas: list[dict[str, object]]) -> float:
        """Map the mean similarity to the score openQA decodes from a candidate error."""
        similarities = [float(area.get("similarity") or 0.0) for area in matched_areas]
        similarity = sum(similarities) / len(similarities) if similarities else 0.0
        return round((1.0 - similarity) ** 2, 6)

    @staticmethod
    def _candidate_needle(needle_object: object) -> dict[str, object]:
        """Serialize a needle for the result details without its decoded image."""
        data = needle_object.to_json()  # type: ignore[attr-defined]
        for area in data.get("area", []):  # type: ignore[union-attr]
            area.pop("img", None)
        return data

    def _search_assert_screen_needles(self, search_ratio: float = PARTIAL_SEARCH_RATIO) -> dict[str, object] | None:
        if self.last_image is None:
            return None
        candidates: list[dict[str, object]] = []
        for candidate in self.assert_screen_needles:
            if getattr(candidate, "unregistered", None):
                continue
            matched_areas = self._search_candidate(candidate, search_ratio)
            record: dict[str, object] = {
                "needle": self._candidate_needle(candidate),
                "area": matched_areas,
                "error": self._candidate_error(matched_areas),
            }
            candidates.append(record)
            if matched_areas and all(matched_area["result"] == "ok" for matched_area in matched_areas):
                self.assert_screen_candidates = candidates[:-1]
                return {
                    "found": {
                        "needle": record["needle"],
                        "area": matched_areas,
                        "error": record["error"],
                        "json": candidate.file,
                    },
                    "candidates": candidates[:-1],
                    "frame": self.video_frame_number,
                }
        self.assert_screen_candidates = candidates
        return None

    def reload_needles(self, args: dict[str, object] | None = None) -> None:
        """Reload needles and apply the test distribution's version cleanup."""
        arguments = args or {}
        variables = arguments.get("variables")
        if isinstance(variables, dict):
            self.variables.update(variables)
        needle.init()
        version = str(self.variables.get("VERSION") or "")
        unwanted = "ENV-VERSION-2" if version == "1" else "ENV-VERSION-1"
        for candidate in list(needle.tags_search(unwanted)):
            candidate.unregister("VERSION changed")

    def check_asserted_screen(self, _args: dict[str, object] | None = None) -> dict[str, object] | None:
        """Search the current screenshot and report a match or the timeout."""
        time_to_deadline = self.assert_screen_deadline - time.time()
        search_ratio = (
            FULL_SEARCH_RATIO
            if time_to_deadline < 0 or int(time_to_deadline) % FULL_SCREEN_SEARCH_FREQUENCY == 0
            else PARTIAL_SEARCH_RATIO
        )
        found = self._search_assert_screen_needles(search_ratio)
        if found is not None:
            self.assert_screen_last_check = None
            return found
        if time_to_deadline < 0:
            self.assert_screen_last_check = None
            return {"timeout": 1, "failed_screens": self._failed_screens()}
        return None

    def _failed_screens(self) -> list[dict[str, object]]:
        """Return the current screen and candidates for a timeout."""
        if self.last_image is None:
            return []
        candidates = self.assert_screen_candidates
        if not candidates:
            candidates = [
                {"needle": self._candidate_needle(candidate), "area": [], "error": 1.0}
                for candidate in self.assert_screen_needles
                if not getattr(candidate, "unregistered", None)
            ]
        return [
            {
                "candidates": candidates,
                "image": base64.b64encode(self.last_image.ppm_data()).decode(),
                "frame": self.video_frame_number,
            }
        ]

    def handle_command(self, cmd: dict[str, object]) -> object:
        """Dispatch one command mapping by method name."""
        name = cmd.get("cmd")
        func = getattr(self, name, None) if isinstance(name, str) else None
        if not callable(func):
            raise UnknownCommandError(ERR_UNKNOWN_COMMAND.format(name=name))
        return func(cmd.get("arguments"))

    def die_handler(self, msg: str) -> None:
        """Record a fatal backend error, stop the VM and close the pipes."""
        text = msg.removesuffix("\n")
        log.fctinfo(f"Backend process died, backend errors are reported below in the following lines:\n{text}")
        state.serialize_state("backend", text)
        self.stop_vm()
        self.close_pipes()

    def backend_signalhandler(self, sig: int, _frame: object = None) -> None:
        """Stop the VM when the backend receives a terminating signal."""
        log.diag(f"backend got {sig}")
        self.stop_vm()

    def run(self, cmdpipe: object, rsppipe: object) -> None:
        """Read the command pipe until it closes, answering on the response pipe."""
        global _CURRENT  # ruff: ignore[global-statement]
        if _CURRENT is not None:
            raise BackendError(ERR_ONLY_ONE)
        _CURRENT = self
        if self.variables.get("CASEDIR") or self.variables.get("PRODUCTDIR"):
            self.reload_needles({})
        signal.signal(signal.SIGTERM, self.backend_signalhandler)
        self.cmdpipe = os.dup(_fileno(cmdpipe))
        self.rsppipe = os.dup(_fileno(rsppipe))
        log.diag(f"{os.getpid()}: cmdpipe {self.cmdpipe}, rsppipe {self.rsppipe}")
        self.select_read.add(self.cmdpipe, "baseclass::cmdpipe")
        self.select_write.add(self.cmdpipe, "baseclass::cmdpipe")
        self.last_update_request = float("-inf")
        self.last_screenshot = None
        self.screenshot_interval = _variable_number(self.variables, "SCREENSHOTINTERVAL", 0.5) or 0.5
        self.update_request_interval = self.screenshot_interval / 2
        self.console_registry.attach(self)
        ipc.set_interleaved_command_handler(self.interleaved_cmds)
        self.run_capture_loop()
        log.diag(f"management process exit at {time.strftime('%F %T', time.gmtime())}")

    def start_vm(self, *_args: object) -> object:
        """Start video encoding and the backend-specific VM."""
        self.started = True
        self.start_encoder()
        return self.do_start_vm()

    def stop_vm(self, *_args: object) -> None:
        """Stop the VM and close every pipe, ending the backend process."""
        if self.started:
            with contextlib.suppress(FileNotFoundError):
                pathlib.Path("backend.run").unlink()
            self.do_stop_vm()
            self.started = False
        self._stop_video_encoder()
        self.close_ssh_connections()
        self.close_pipes(_closeall=True)

    def start_encoder(self) -> None:
        """Start the video encoders. Encoding itself is a QEMU-stage concern."""

    def _stop_video_encoder(self) -> None:
        """Give remaining frames to the encoders, then terminate them."""
        encoders = self.video_encoders
        if not encoders:
            return
        self.video_encoders = {}
        for info in encoders.values():
            if info.get("frames"):
                self._write_buffered_data_to_file_handle(info["name"], info["frames"], info["pipe"])
            with contextlib.suppress(OSError):
                os.close(info["pipe"])
        remaining = dict(encoders)
        deadline = time.time() + 30
        while remaining and time.time() < deadline:
            for pid in list(remaining):
                if self._reap_encoder(pid):
                    log.diag(f"The {remaining[pid]['name']} (pid {pid}) terminated")
                    del remaining[pid]
            if remaining:
                time.sleep(0.05)
        for pid, info in remaining.items():
            log.diag(f"Unable to terminate {info['name']}, sending SIGKILL")
            os.kill(pid, signal.SIGKILL)

    @staticmethod
    def _reap_encoder(pid: int) -> bool:
        try:
            waited, _status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            waited = pid
        return waited == pid

    def close_pipes(self, *, _closeall: bool = False) -> None:
        """Close the command pipe and send QUIT before exiting."""
        if self.cmdpipe is not None:
            try:
                os.close(self.cmdpipe)
            except OSError as err:
                raise BackendError(ERR_CLOSE.format(error=err)) from err
            self.cmdpipe = None
        if self.rsppipe is None:
            return
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        log.diag("sending magic and exit")
        ipc.send_json(self.rsppipe, {"QUIT": 1})
        try:
            os.close(self.rsppipe)
        except OSError as err:
            raise BackendError(ERR_CLOSE.format(error=err)) from err
        self.rsppipe = None
        os._exit(0)

    def _handle_cmd(self, cmd: dict[str, object]) -> None:
        """Run one command and send its response unless it was postponed."""
        if not cmd.get("cmd"):
            raise BackendError(ERR_NO_COMMAND.format(command=cmd))
        rsp = self.handle_command(cmd)
        if rsp is None:
            rsp = 0
        if isinstance(rsp, dict) and rsp.get("postponed"):
            self._postponed_cmd_token = cmd.get("json_cmd_token")
        elif self.rsppipe is not None:
            ipc.send_json(self.rsppipe, {"rsp": rsp, "json_cmd_token": cmd.get("json_cmd_token")})

    def check_socket(self, handle: object, *, write: bool = False) -> bool:
        """Handle the SSH serial socket first, then the command pipe."""
        if self.check_ssh_serial(handle, write=write):
            return True
        if self.cmdpipe is None or _fileno(handle) != self.cmdpipe:
            return False
        if write:
            return True
        for command in ipc.read_json(self.cmdpipe, multi=True):
            self._handle_cmd(command)
        return True
