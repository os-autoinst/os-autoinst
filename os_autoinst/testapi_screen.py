# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Screen assertion, needle matching and screenshot helpers matching testapi.pm."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst.needle import wrap_match
from os_autoinst.testapi_input import send_key
from os_autoinst.testapi_vars import (
    DEFAULT_ASSERT_TIMEOUT,
    DEFAULT_SCREEN_CHANGE_SIMILARITY,
    DEFAULT_SCREEN_CHANGE_TIMEOUT,
    DEFAULT_STILL_SIMILARITY,
    _scale_timeout,
)

if TYPE_CHECKING:
    from collections.abc import Callable

last_matched_needle: dict[str, object] | None = None


def _calculate_clickpoint(
    matched_needle: dict[str, object],
    point_id: str | None = None,
) -> tuple[int, int]:
    """Calculate absolute screen coordinates for needle click point."""
    areas = matched_needle.get("area") or []
    area_to_use: dict[str, object] | None = None
    if isinstance(areas, list):
        for a in reversed(areas):
            if isinstance(a, dict):
                cp = a.get("click_point")
                if point_id and isinstance(cp, dict) and cp.get("id") == point_id:
                    area_to_use = a
                    break
                if not point_id and cp:
                    area_to_use = a
                    break
        if not area_to_use and areas:
            last_a = areas[-1]
            if isinstance(last_a, dict):
                area_to_use = last_a

    if not area_to_use:
        return 0, 0

    x = int(area_to_use.get("x", 0))  # type: ignore[arg-type]
    y = int(area_to_use.get("y", 0))  # type: ignore[arg-type]
    w = int(area_to_use.get("w", 0))  # type: ignore[arg-type]
    h = int(area_to_use.get("h", 0))  # type: ignore[arg-type]
    cp = area_to_use.get("click_point")
    if isinstance(cp, dict) and cp.get("xpos") and cp.get("ypos"):
        return x + int(cp["xpos"]), y + int(cp["ypos"])  # type: ignore[arg-type]
    return x + w // 2, y + h // 2


def _tags_text(mustmatch: object) -> str:
    """Join needle tags for a log or error message."""
    if isinstance(mustmatch, list):
        return ", ".join(map(str, mustmatch))
    return str(mustmatch)


def _handle_timeout_pause(cur: object, mustmatch: object, check: int, timeout: float, rsp: dict[str, object]) -> bool:
    """Record the final mismatch, report the timeout and return whether to retry."""
    _prepare_timeout_pause(cur, mustmatch, check, rsp)
    return _report_timeout(mustmatch, check, timeout, rsp)


def _prepare_timeout_pause(cur: object, mustmatch: object, check: int, rsp: dict[str, object]) -> None:
    """Record the final mismatch before pausing so the needle editor has its screen."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    if not autotest.query_isotovideo("is_configured_to_pause_on_timeout", {"check": check}):
        return
    failed = rsp.get("failed_screens") or []
    final = failed[-1] if failed else None
    if cur and isinstance(final, dict):
        tags = rsp.get("tags") or ([mustmatch] if isinstance(mustmatch, str) else mustmatch)
        detail = cur.record_screenfail(  # type: ignore[attr-defined]
            needles=final.get("candidates"), tags=tags, result="unk", frame=final.get("frame")
        )
        _write_screenshot(detail, final.get("image"))
        save = getattr(cur, "save_test_result", None)
        if callable(save):
            save()


def _report_timeout(mustmatch: object, check: int, timeout: float, rsp: dict[str, object]) -> bool:
    """Report a screen timeout and return whether execution resumed and should retry."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    method = "check_screen" if check else "assert_screen"
    tags = rsp.get("tags") or ([mustmatch] if isinstance(mustmatch, str) else mustmatch)
    status_message = f"match={_tags_text(mustmatch)} timed out after {timeout} ({method})"
    log.fctres(status_message)
    return bool(autotest.query_isotovideo("report_timeout", {"tags": tags, "msg": status_message, "check": check}))


def _write_screenshot(detail: object, image: object = None) -> None:
    """Write a recorded screen's image, or the backend's last one, under its result name."""
    from os_autoinst import autotest, core  # ruff: ignore[import-outside-top-level]
    from os_autoinst.basetest import result_dir  # ruff: ignore[import-outside-top-level]

    if not isinstance(detail, dict) or not detail.get("screenshot"):
        return
    path = result_dir() / str(detail["screenshot"])
    if path.exists():
        return
    data = image
    if not data:
        rsp = autotest.query_isotovideo("backend_last_screenshot_data")
        data = rsp.get("image") if isinstance(rsp, dict) else None
    if data and not core.Image.write_encoded_with_thumbnail(path, base64.b64decode(str(data))):
        log.fctwarn(f"Could not decode screenshot {path.name}, kept the raw bytes")


def _check_or_assert(mustmatch: object, check: int, timeout: float, no_wait: int) -> dict[str, object] | None:
    """Send the check_screen command and turn the backend answer into results."""
    global last_matched_needle  # ruff: ignore[global-statement]
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    if not mustmatch or (isinstance(mustmatch, list) and not mustmatch):
        msg = "no tags specified"
        raise RuntimeError(msg)
    cur = autotest.get_current_test()
    scaled = _scale_timeout(timeout)
    log.log_call("mustmatch", mustmatch, "timeout", scaled, "check", check, "no_wait", no_wait)
    rsp = autotest.query_isotovideo(
        "check_screen",
        {"mustmatch": mustmatch, "check": check, "timeout": scaled, "no_wait": no_wait},
    )
    if not isinstance(rsp, dict):
        msg = f"unexpected response {rsp}"
        raise RuntimeError(msg)  # ruff: ignore[type-check-without-type-error]

    found = rsp.get("found")
    if found:
        found = wrap_match(found) if isinstance(found, dict) else found
        tags = rsp.get("tags") or ([mustmatch] if isinstance(mustmatch, str) else mustmatch)
        if cur:
            detail = cur.record_screenmatch(None, found, tags, rsp.get("candidates"))  # type: ignore[arg-type]
            _write_screenshot(detail)
        last_matched_needle = found  # type: ignore[assignment]
        return found  # type: ignore[return-value]

    if rsp.get("timeout") and _handle_timeout_pause(cur, mustmatch, check, scaled, rsp):
        autotest.query_isotovideo("backend_reload_needles", {})
        return _check_or_assert(mustmatch, check, timeout, no_wait)

    tags = rsp.get("tags") or []
    failed = rsp.get("failed_screens") or []
    if cur:
        for screen in failed:
            failure = screen if isinstance(screen, dict) else {}
            detail = cur.record_screenfail(
                needles=failure.get("candidates"),  # type: ignore[arg-type]
                tags=tags,  # type: ignore[arg-type]
                result="unk" if check or screen is not failed[-1] else "fail",
                overall=None if check else "fail",
                frame=failure.get("frame"),  # type: ignore[arg-type]
            )
            _write_screenshot(detail, failure.get("image"))
    if check:
        return None
    if not failed and cur:
        _write_screenshot(cur.record_screenfail(tags=tags, result="fail", overall="fail"))
    msg = f"no candidate needle with tag(s) '{_tags_text(mustmatch)}' matched"
    raise RuntimeError(msg)


def assert_screen(
    mustmatch: object,
    timeout: float | None = None,
    no_wait: int = 0,
) -> dict[str, object]:
    """Assert needle with specified tag matches before timeout."""
    result = _check_or_assert(mustmatch, 0, timeout if timeout is not None else DEFAULT_ASSERT_TIMEOUT, no_wait)
    return result or {}


def check_screen(
    mustmatch: object = None,
    timeout: float | None = None,
    no_wait: int = 0,
) -> dict[str, object] | None:
    """Check screen for a needle match without raising on timeout."""
    return _check_or_assert(mustmatch, 1, timeout if timeout is not None else 0, no_wait)


def match_has_tag(tag: str) -> bool:
    """Return True if last matched needle contains specified tag."""
    if not last_matched_needle:
        return False
    needle_val = last_matched_needle.get("needle")
    if hasattr(needle_val, "has_tag"):
        return bool(needle_val.has_tag(tag))  # type: ignore[union-attr]
    if isinstance(needle_val, dict):
        return tag in (needle_val.get("tags") or [])
    return False


def save_screenshot() -> None:
    """Capture and record screenshot in active test module."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    cur = autotest.get_current_test()
    if cur:
        cur.take_screenshot()


def wait_still_screen(
    stilltime: float | None = None,
    timeout: float | None = None,
    similarity_level: float | None = None,
    no_wait: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument,boolean-default-value-positional-argument]
) -> dict[str, object]:
    """Wait until screen contents stop changing."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    payload: dict[str, object] = {
        "stilltime": stilltime or 7,
        "timeout": timeout if timeout is not None else DEFAULT_ASSERT_TIMEOUT,
        "similarity_level": similarity_level if similarity_level is not None else DEFAULT_STILL_SIMILARITY,
        "no_wait": int(no_wait),
    }
    rsp = autotest.query_isotovideo("backend_wait_still_screen", payload)
    result = rsp if isinstance(rsp, dict) else {}
    stilltime_value = payload["stilltime"]
    if result.get("timed_out"):
        log.fctres(
            f"wait_still_screen timed out after {result.get('elapsed')} seconds, "
            f"last detected similarity is {result.get('sim')}"
        )
    else:
        log.fctres(
            f"detected same image for {float(stilltime_value):g} seconds ({result.get('elapsed')} s elapsed), "
            f"last detected similarity is {result.get('sim')}"
        )
    return result


def assert_still_screen(
    stilltime: float | None = None,
    timeout: float | None = None,
    similarity_level: float | None = None,
) -> None:
    """Assert that screen stops changing before timeout."""
    res = wait_still_screen(stilltime, timeout, similarity_level)
    if res.get("timed_out"):
        msg = "Screen did not become still before timeout"
        raise RuntimeError(msg)


def wait_screen_change(
    callback: Callable[[], None] | None = None,
    timeout: float | None = None,
    similarity_level: float | None = None,
) -> dict[str, object]:
    """Wait until screen contents change."""
    from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

    autotest.query_isotovideo("backend_set_reference_screenshot", {})
    if callback:
        callback()
    payload: dict[str, object] = {
        "timeout": timeout if timeout is not None else DEFAULT_SCREEN_CHANGE_TIMEOUT,
        "similarity_level": similarity_level if similarity_level is not None else DEFAULT_SCREEN_CHANGE_SIMILARITY,
    }
    rsp = autotest.query_isotovideo("backend_wait_screen_change", payload)
    result = rsp if isinstance(rsp, dict) else {}
    if result.get("timed_out"):
        log.fctres(f"timed out after {result.get('elapsed')} seconds (similarity: {result.get('sim')})")
    elif result:
        log.fctres(f"screen change seen after {result.get('elapsed')} seconds (similarity: {result.get('sim')})")
    return result


def assert_screen_change(
    callback: Callable[[], None] | None = None,
    timeout: float | None = None,
    similarity_level: float | None = None,
) -> None:
    """Assert that screen contents change before timeout."""
    res = wait_screen_change(callback, timeout, similarity_level)
    if res.get("timed_out"):
        msg = f"Screen did not change before timeout (similarity {res.get('sim')} after {res.get('elapsed')} s)"
        raise RuntimeError(msg)


def send_key_until_needlematch(
    tag: str,
    key: str,
    counter: int | None = None,
    timeout: float | None = None,
) -> dict[str, object]:
    """Repeatedly send key until target needle matches."""
    remaining = 20 if counter is None else counter
    check_timeout = 0.0
    wait_timeout = 1.0 if timeout is None else timeout
    while (matched := check_screen(tag, timeout=check_timeout)) is None:
        wait_screen_change(lambda key=key: send_key(key))
        remaining -= 1
        if remaining <= 0:
            return assert_screen(tag, 1)
        check_timeout = wait_timeout
    return matched
