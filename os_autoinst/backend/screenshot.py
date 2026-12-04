# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Screenshot bucketing and still/change detection."""

from __future__ import annotations

import base64
import time

from os_autoinst import log

_MAGIC_MIN_IMAGE_SIMILARITY = 54
_MAGIC_MIN_VIDEO_SIMILARITY = 50


class ScreenshotBackend:
    """Record frames, encode video data and answer screen-wait commands."""

    def format_vtt_timestamp(self, walltime: float) -> str:
        """Format one WebVTT caption for the current video frame."""
        frametime_ms = 1000 * self.video_frame_number / 24
        caption = f"\n{self.video_frame_number}\n"
        caption += time.strftime("%H:%M:%S", time.gmtime(frametime_ms / 1000)) + f".{int(frametime_ms % 1000):03d}"
        frametime_ms += 1000 / 24
        caption += " --> "
        caption += time.strftime("%H:%M:%S", time.gmtime(frametime_ms / 1000)) + f".{int(frametime_ms % 1000):03d}\n"
        caption += time.strftime("[%Y-%m-%dT%H:%M:%S", time.localtime(walltime))
        caption += f".{int(1000 * (walltime - int(walltime))):03d}]\n"
        return caption

    def enqueue_screenshot(self, image: object) -> None:
        """Record one frame in the screenshot and video buckets."""
        start = time.time()
        scaled = image.scale(self.xres, self.yres)
        similarity = 0
        if self.last_image is not None:
            similarity = self.last_image.similarity(scaled)
        self.min_image_similarity -= 1
        self.min_image_similarity = min(self.min_image_similarity, similarity)
        self.min_video_similarity -= 1
        self.min_video_similarity = min(self.min_video_similarity, similarity)
        if self.vtt_caption_file is not None:
            self.vtt_caption_file.write(self.format_vtt_timestamp(time.time()))
        if self.min_image_similarity <= _MAGIC_MIN_IMAGE_SIMILARITY:
            self.last_image = scaled
            self.min_image_similarity = 10_000
        if self.min_video_similarity > _MAGIC_MIN_VIDEO_SIMILARITY:
            self.video_frame_data.append(b"R\n")
            if self.external_video_encoder_cmd_pipe is not None and self.last_image_data is not None:
                self.external_video_encoder_image_data.append(self.last_image_data)
        else:
            image_data = scaled.ppm_data()
            self.last_image_data = image_data
            self.video_frame_data.append(f"E {len(image_data)}\n".encode())
            self.video_frame_data.append(image_data)
            self.min_video_similarity = 10_000
            if self.external_video_encoder_cmd_pipe is not None:
                self.external_video_encoder_image_data.append(image_data)
        if self.encoder_pipe is not None:
            self.select_read.add(self.encoder_pipe, "baseclass::encoder_pipe")
            self.select_write.add(self.encoder_pipe, "baseclass::encoder_pipe")
        if self.external_video_encoder_cmd_pipe is not None:
            self.select_read.add(self.external_video_encoder_cmd_pipe, "baseclass::external_video_encoder_cmd_pipe")
            self.select_write.add(self.external_video_encoder_cmd_pipe, "baseclass::external_video_encoder_cmd_pipe")
        self.video_frame_number += 1
        elapsed = time.time() - start
        if elapsed > self.screenshot_interval and not self.variables.get("NO_DEBUG_IO"):
            log.fctwarn(f"enqueue_screenshot took {elapsed:.2f} seconds")

    def wait_screen_change(self, args: dict[str, object]) -> dict[str, int]:
        """Queue a postponed wait for the screen to change."""
        args["starttime"] = time.time()
        self._wait_screen_change = args
        return {"postponed": 1}

    def wait_still_screen(self, args: dict[str, object]) -> dict[str, int]:
        """Queue a postponed wait for the screen to become still."""
        args["starttime"] = time.time()
        args["lastchangetime"] = args["starttime"]
        self.set_reference_screenshot({})
        self._wait_still_screen = args
        return {"postponed": 1}

    def set_reference_screenshot(self, _args: dict[str, object] | None = None) -> None:
        """Use the last image as the reference for still/change detection."""
        self.reference_screenshot = self.last_image

    def similiarity_to_reference(self, _args: dict[str, object] | None = None) -> dict[str, int]:
        """Return the similarity between the reference and last image."""
        if self.reference_screenshot is None or self.last_image is None:
            return {"sim": 10_000}
        return {"sim": self.reference_screenshot.similarity(self.last_image)}

    def last_screenshot_data(self, _args: dict[str, object] | None = None) -> dict[str, object]:
        """Return the last screenshot as base64 data."""
        if self.last_image is None:
            return {}
        return {"image": base64.b64encode(self.last_image.ppm_data()).decode(), "frame": self.video_frame_number}

    def capture_screenshot(self) -> None:
        """Capture the current screen if a console is selected."""
        if self.current_screen is None:
            return
        screen = self.current_screen.current_screen()
        if screen is not None:
            self.enqueue_screenshot(screen)
