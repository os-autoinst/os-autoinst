# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Select loop and screenshot bucket for the backend process."""

from __future__ import annotations

import math
import os
import select as select_module
import time

from os_autoinst import ipc, log
from os_autoinst.backend.errors import (
    ERR_ENCODER_WRITE,
    ERR_INVALID_NUMERIC_VARIABLE,
    ERR_READ_ATTEMPTS,
    ERR_READ_SOCKET,
    ERR_WRITE_SOCKET,
    BackendError,
    ConsoleReadError,
)

_MAGIC_MIN_IMAGE_SIMILARITY = 54
_MAGIC_MIN_VIDEO_SIMILARITY = 50


def _fileno(handle: object) -> int:
    return handle if isinstance(handle, int) else int(handle.fileno())


def _variable_number(variables: dict[str, object], name: str, default: float) -> float:
    """Return a numeric job variable, using the default when it is unset or empty."""
    value = variables.get(name)
    if value is None or not str(value):
        return default
    try:
        return float(str(value))
    except (TypeError, ValueError) as err:
        raise BackendError(ERR_INVALID_NUMERIC_VARIABLE.format(name=name, value=value)) from err


class NamedSelect:
    """Small IO select set that keeps the Perl-side names for diagnostics."""

    def __init__(self) -> None:
        """Create an empty select set."""
        self._handles: dict[int, object] = {}
        self._names: dict[int, str] = {}

    def add(self, handle: object, name: str) -> None:
        """Add a handle under a diagnostic name."""
        fd = _fileno(handle)
        self._handles[fd] = handle
        self._names[fd] = name

    def remove(self, handle: object) -> None:
        """Remove a handle by identity or current file descriptor."""
        for fd, registered in list(self._handles.items()):
            if registered is handle:
                self._handles.pop(fd, None)
                self._names.pop(fd, None)
                return
        try:
            fd = _fileno(handle)
        except (OSError, ValueError):
            return
        self._handles.pop(fd, None)
        self._names.pop(fd, None)

    def select(self) -> list[object]:
        """Return the registered handles."""
        return list(self._handles.values())

    def get_name(self, handle: object) -> str | None:
        """Return the diagnostic name of a handle."""
        return self._names.get(_fileno(handle))


class CaptureBackend:
    """Run the select loop, capture frames and police console read rates."""

    def _write_buffered_data_to_file_handle(
        self,
        program_name: str,
        buffers: list[bytes],
        handle: int,
    ) -> None:
        """Write as much buffered data as the encoder accepts."""
        data = buffers[0]
        offset = self._encoder_write_offset.get(handle, 0)
        try:
            written = os.write(handle, data[offset:])
        except OSError as err:
            raise BackendError(ERR_ENCODER_WRITE.format(program=program_name, error=err)) from err
        offset += written
        if offset == len(data):
            buffers.pop(0)
            self._encoder_write_offset[handle] = 0
        else:
            self._encoder_write_offset[handle] = offset
        if not buffers:
            self.select_read.remove(handle)
            self.select_write.remove(handle)

    def _check_for_screen_change(self, now: float) -> bool | None:
        """Answer a postponed wait_screen_change command once it can be decided."""
        wait = self._wait_screen_change
        if wait is None:
            return None
        similarity = self.similiarity_to_reference(None)
        similarity["elapsed"] = now - wait["starttime"]
        screen_changed = similarity["sim"] < wait["similarity_level"]
        similarity["timed_out"] = similarity["elapsed"] > wait["timeout"]
        if not screen_changed and not similarity["timed_out"]:
            return None
        self._wait_screen_change = None
        if self.rsppipe is None:
            return None
        ipc.send_json(self.rsppipe, {"rsp": similarity, "json_cmd_token": self._postponed_cmd_token})
        return True

    def _check_for_still_screen(self, now: float) -> bool | None:
        """Answer a postponed wait_still_screen command once it can be decided."""
        wait = self._wait_still_screen
        if wait is None:
            return None
        similarity = self.similiarity_to_reference(None)
        similarity["elapsed"] = now - wait["starttime"]
        screen_changed = similarity["sim"] < wait["similarity_level"]
        timed_out = similarity["elapsed"] > wait["timeout"]
        if screen_changed:
            wait["lastchangetime"] = now
            self.set_reference_screenshot({})
        is_still = now - wait["lastchangetime"] >= wait["stilltime"]
        if not is_still and not timed_out:
            return None
        similarity["timed_out"] = False if is_still else timed_out
        self._wait_still_screen = None
        ipc.send_json(self.rsppipe, {"rsp": similarity, "json_cmd_token": self._postponed_cmd_token})
        return True

    @staticmethod
    def check_select_rate(
        buckets: dict[str, object],
        wait_time_limit: float,
        hits_limit: int,
        bucket_id: int,
        now: float,
    ) -> bool:
        """Return True when every file descriptor exhausted its read budget."""
        lower_limit = buckets.setdefault("TIME", now)
        upper_limit = lower_limit + wait_time_limit
        if now > upper_limit:
            buckets["TIME"] = now
            counts = buckets.get("BUCKET", {})
            for count in counts.values():
                if count < hits_limit:
                    buckets["BUCKET"] = {bucket_id: 1}
                    return False
            return True
        buckets.setdefault("BUCKET", {})[bucket_id] = buckets.setdefault("BUCKET", {}).get(bucket_id, 0) + 1
        return False

    def _additional_intervals(self) -> list[float]:
        pending = self._wait_screen_change or self._wait_still_screen
        return [0.1] if pending and pending.get("no_wait") else []

    def _maybe_request_update(
        self,
        now: float,
        additional_intervals: list[float],
        time_to_timeout: float,
    ) -> float:
        time_to_update = min([self.update_request_interval, *additional_intervals])
        time_to_update -= now - self.last_update_request
        if time_to_update <= 0:
            self.request_screen_update()
            self.last_update_request = now
            return time_to_timeout
        return time_to_update

    def _maybe_detect_stall(self, now: float) -> None:
        if (
            self.assert_screen_last_check
            and self.last_screenshot is not None
            and now - self.last_screenshot > self.screenshot_interval * self.stall_detect_factor
        ):
            self.stall_detected = 1
            diff = now - self.last_screenshot
            log.fctwarn(f"There is some problem with your environment, we detected a stall for {diff} seconds")

    def _maybe_capture_screenshot(self, now: float, additional_intervals: list[float]) -> float:
        screenshot_interval = min([self.screenshot_interval, *additional_intervals])
        if self.last_screenshot is None:
            self.last_screenshot = now
        time_to_screenshot = screenshot_interval - (now - self.last_screenshot)
        if time_to_screenshot <= 0:
            self.capture_screenshot()
            self.last_screenshot = now
            return screenshot_interval
        return time_to_screenshot

    def _write_video_encoder(self, label: str, buffers: list[bytes], handle: int) -> None:
        """Drain one encoder buffer while the pipe accepts data, limiting stalls."""
        while buffers:
            self._write_buffered_data_to_file_handle(label, buffers, handle)
            if not buffers:
                return
            _, writable, _ = select_module.select([], [handle], [], 0.005)
            if not writable:
                return

    def _handle_write_set(self, write_set: list[object]) -> None:
        video_encoder = external_encoder = other = False
        for handle in write_set:
            if self.encoder_pipe is not None and _fileno(handle) == self.encoder_pipe:
                self._write_video_encoder("Encoder", self.video_frame_data, self.encoder_pipe)
                video_encoder = True
            elif (
                self.external_video_encoder_cmd_pipe is not None
                and _fileno(handle) == self.external_video_encoder_cmd_pipe
            ):
                self._write_video_encoder(
                    "External encoder", self.external_video_encoder_image_data, self.external_video_encoder_cmd_pipe
                )
                external_encoder = True
            elif not other:
                other = True
                if not self.check_socket(handle, write=True):
                    raise BackendError(ERR_WRITE_SOCKET.format(fh=handle))
            if video_encoder and external_encoder and other:
                break

    def _handle_read_set(self, read_set: list[object], buckets: dict[str, object]) -> None:
        for handle in read_set:
            fd = _fileno(handle)
            if (
                fd
                and fd != -1
                and self.check_select_rate(buckets, self.wait_time_limit, self.hits_limit, fd, time.time())
            ):
                console = self.current_console
                console_name = getattr(console, "testapi_console", None)
                count = buckets["BUCKET"][fd]
                name = self.select_read.get_name(handle)
                raise ConsoleReadError(
                    ERR_READ_ATTEMPTS.format(
                        fd=fd,
                        name=name,
                        count=count,
                        hits_limit=self.hits_limit,
                        wait_time_limit=self.wait_time_limit,
                        console=console_name,
                    )
                )
            if not self.check_socket(handle, write=False):
                raise BackendError(ERR_READ_SOCKET.format(fh=handle))
            break

    def do_capture(
        self,
        buckets: dict[str, object],
        timeout: float | None = None,
        starttime: float | None = None,
    ) -> bool:
        """Run one iteration of the capture loop and report whether to continue."""
        if self.cmdpipe is None:
            return False
        now = time.time()
        time_to_timeout = math.inf
        if timeout is not None and starttime is not None:
            time_to_timeout = timeout - (now - starttime)
            if time_to_timeout <= 0:
                return False
        additional_intervals = self._additional_intervals()
        time_to_update = self._maybe_request_update(now, additional_intervals, time_to_timeout)
        self._maybe_detect_stall(now)
        time_to_screenshot = self._maybe_capture_screenshot(now, additional_intervals)
        if not self._check_for_screen_change(now):
            self._check_for_still_screen(now)
        time_to_next = min(time_to_screenshot, time_to_update, time_to_timeout)
        self.drain_buffered_ssh_serial()
        read_set, write_set, _errors = select_module.select(
            self.select_read.select(),
            self.select_write.select(),
            [],
            max(0.0, time_to_next),
        )
        self._handle_write_set(write_set)
        self._handle_read_set(read_set, buckets)
        for command, _socket in self.interleaved_cmds:
            self._handle_cmd(command)
        self.interleaved_cmds.clear()
        return True

    def run_capture_loop(self, timeout: float | None = None) -> None:
        """Run the capture loop for a timeout or until the command pipe closes."""
        starttime = time.time()
        if self.last_screenshot is None:
            self.last_screenshot = starttime
        try:
            buckets: dict[str, object] = {}
            while self.do_capture(buckets, timeout, starttime):
                pass
        except Exception as err:  # ruff: ignore[blind-except]
            log.fctwarn(f"capture loop failed {err}")
            self.close_pipes()
