# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable, boolean-positional-value-in-call]

import base64
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, basetest, vars


@pytest.fixture(autouse=True)
def _reset_basetest_state(tmp_path: Path) -> None:
    basetest.reset_total_result_count()
    basetest.set_serial_file_pos(0)
    vars.clear_vars()
    vars.set_var("RESULT_DIR", str(tmp_path / "testresults"))


def test_basetest_counters_and_helpers(tmp_path: Path) -> None:
    assert basetest.get_total_result_count() == 0
    assert basetest.get_serial_file_pos() == 0
    basetest.set_serial_file_pos(42)
    assert basetest.get_serial_file_pos() == 42

    rdir = basetest.result_dir()
    assert rdir.is_dir()

    vars.clear_vars()
    rdir_default = basetest.result_dir()
    assert rdir_default == Path("testresults")

    assert basetest.framenumber_to_timerange(None) is None
    timerange = basetest.framenumber_to_timerange(24)
    assert timerange == ["1.00", "1.04"]


def test_serialize_match() -> None:
    cand: dict[str, object] = {
        "needle": {
            "name": "n1",
            "file": "n1.json",
            "unregistered": "disabled",
        },
        "error": None,
        "area": [
            {"x": 1, "y": 2, "w": 3, "h": 4, "result": "ok", "similarity": 0.95, "click_point": {"xpos": 1, "ypos": 1}},
            {"x": 5, "y": 6, "w": 7, "h": 8, "result": "ok", "similarity": 98},
        ],
    }
    s = basetest.serialize_match(cand)
    assert s["name"] == "n1"
    assert s["json"] == "n1.json"
    assert s["unregistered"] == "disabled"
    areas = s["area"]
    assert isinstance(areas, list) and len(areas) == 2
    assert areas[0]["similarity"] == 95
    assert areas[1]["similarity"] == 98


def test_basetest_lifecycle_and_results(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = basetest.BaseTest("inst")
    assert t.is_applicable()
    assert t.test_flags() == {}
    assert t.post_fail_hook() == 1
    t.pre_run_hook()
    t.run()
    t.post_run_hook()

    assert t.result() == "na"
    assert t.result("fail") == "fail"

    r_ok = t.record_testresult("ok")
    assert r_ok["result"] == "ok"
    r_soft = t.record_testresult("softfail")
    assert r_soft["result"] == "softfail"
    r_forced = t.record_testresult("softfail", force_status=True)
    assert r_forced["result"] == "softfail"
    r_unk = t.record_testresult("invalid_code")
    assert r_unk["result"] == "unk"

    t.record_soft_failure_result("bug 123", force_status=True)
    assert t.dents >= 1

    t.record_resultfile("Title", "Output content", result="ok", resultname="custom")
    assert len(t.details) > 0

    popped = t.remove_last_result()
    assert popped is not None
    t.test_count = 0
    assert t.remove_last_result() is not None

    vars.set_var("MAX_TEST_STEPS", 1)
    basetest.reset_total_result_count()
    t._increment_test_count()
    with pytest.raises(RuntimeError, match="Maximum allowed test steps"):
        t._increment_test_count()


def test_basetest_audio_and_screenshots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = basetest.BaseTest("audio")
    t.name = "audio"
    fn = t.capture_filename()
    assert "audio-001-captured.wav" in fn
    with pytest.raises(RuntimeError, match="audio capture already in progress"):
        t.capture_filename()

    def fake_query(cmd: str, *args: Any, **kwargs: Any) -> object:
        if cmd == "backend_stop_audiocapture":
            return {}
        if cmd == "backend_last_screenshot_data":
            return {"image": base64.b64encode(b"PNGFAKE").decode("ascii"), "frame": 12}
        return {}

    monkeypatch.setattr(autotest, "query_isotovideo", fake_query)
    aud_res = t.stop_audiocapture()
    assert aud_res["audio"] == fn
    assert t.wav_fn is None

    t.timeout_screenshot()
    assert any("timeout-01" in str(d.get("result", "")) or "screenshot" in d for d in t.details)

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: None)
    t.take_screenshot()


def test_basetest_record_screenmatch_and_fail(tmp_path: Path) -> None:
    t = basetest.BaseTest("screen")
    mock_needle = MagicMock()
    mock_needle.name = "needle1"
    mock_needle.file = "needle1.json"
    mock_needle.properties = ["workaround"]
    mock_needle.has_property.return_value = True
    mock_needle.get_property_value.return_value = "bsc#999"

    match = {
        "needle": mock_needle,
        "error": None,
        "area": [{"x": 10, "y": 20, "w": 30, "h": 40, "similarity": 0.99}],
    }

    mock_img = MagicMock()
    res = t.record_screenmatch(mock_img, match, tags=["tag1"], failed_needles=[match], frame=48)
    assert res["dent"] == 1
    assert res["result"] == "softfail"
    assert mock_img.write_with_thumbnail.called

    fail_res = t.record_screenfail(mock_img, needles=[match], tags=["tag1"], result="fail", overall="fail", frame=48)
    assert fail_res["result"] == "fail"
    assert t.result() == "fail"


def test_basetest_states_and_post_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    t = basetest.BaseTest("states")
    t.start()
    assert t.running == 1
    t.result_value = "ok"
    t.fail_if_running()
    assert t.result_value == "fail"
    t.result_value = None
    t.skip_if_not_running()
    assert t.result_value == "skip"
    t.done()
    assert t.running == 0

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})
    with pytest.raises(RuntimeError, match="test died"):
        t.run_post_fail("test died")

    vars.set_var("_SKIP_POST_FAIL_HOOKS", 1)
    with pytest.raises(RuntimeError, match="skipped hooks"):
        t.run_post_fail("skipped hooks")

    vars.set_var("_SKIP_POST_FAIL_HOOKS", 0)
    monkeypatch.setattr(t, "post_fail_hook", MagicMock(side_effect=RuntimeError("hook error")))
    with pytest.raises(RuntimeError, match="failing hook"):
        t.run_post_fail("failing hook")


def test_basetest_runtest_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    t = basetest.BaseTest("runflow")
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})
    t.runtest()
    assert t.result_value == "ok"

    t_fail = basetest.BaseTest("failflow")
    t_fail.name = "failflow"
    monkeypatch.setattr(t_fail, "run", MagicMock(side_effect=RuntimeError("run broke")))
    with pytest.raises(RuntimeError, match="test failflow died"):
        t_fail.runtest()

    t_ignore = basetest.BaseTest("ignoreflow")
    t_ignore.name = "ignoreflow"
    monkeypatch.setattr(t_ignore, "run", MagicMock(side_effect=RuntimeError("run broke")))
    monkeypatch.setattr(autotest, "pause_on_failure", lambda *args, **kwargs: {"ignore_failure": True})
    t_ignore.runtest()

    t_serial_fail = basetest.BaseTest("serialflow")
    t_serial_fail.name = "serialflow"
    monkeypatch.setattr(autotest, "pause_on_failure", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        t_serial_fail, "search_for_expected_serial_failures", MagicMock(side_effect=RuntimeError("serial broke"))
    )
    with pytest.raises(RuntimeError, match="test serialflow died"):
        t_serial_fail.runtest()


def test_basetest_save_result_and_serial_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = basetest.BaseTest("saved")
    t.extra_test_results = [{"script": "ext.py", "result": "ok"}]
    res = t.save_test_result()
    assert res["extra_test_results"] == t.extra_test_results
    assert (tmp_path / "testresults" / f"result-{t.name}.json").is_file()

    monkeypatch.setattr(
        autotest,
        "query_isotovideo",
        lambda cmd, args=None: {"serial": "kernel panic occurred\ninfo line\n", "position": 25},
    )
    assert t.get_new_serial_output() == "kernel panic occurred\ninfo line\n"


def test_basetest_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # serialize_match edge cases
    empty_cand: dict[str, object] = {"needle": None, "area": ["not_a_dict", {"x": 1, "similarity": 50}]}
    s_empty = basetest.serialize_match(empty_cand)
    assert not s_empty["name"]
    assert basetest.serialize_match({})["area"] == []

    # record_testresult fail and ok on clean test, and softfail on failed test
    t_clean = basetest.BaseTest("clean")
    t_clean.record_testresult("fail")
    assert t_clean.result_value == "fail"
    t_clean.result_value = None
    t_clean.record_testresult("ok")
    assert t_clean.result_value == "ok"
    t_clean.record_testresult("ok")
    t_clean.result_value = "fail"
    t_clean.record_testresult("softfail")
    assert t_clean.result_value == "fail"

    # serialize_match with and without click_point
    cand_mix: dict[str, object] = {
        "needle": None,
        "area": [
            {"x": 1, "similarity": 0.5, "click_point": {"xpos": 2, "ypos": 2}},
            {"x": 2, "similarity": 0.5},
        ],
    }
    s_mix = basetest.serialize_match(cand_mix)
    assert len(s_mix["area"]) == 2

    # record_screenmatch with None needle
    match_none = {"needle": None, "area": []}
    t_clean.record_screenmatch(None, match_none)
    match_dict = {
        "needle": {"name": "dict_n", "properties": ["workaround"]},
        "area": [],
    }
    res_dict = t_clean.record_screenmatch(None, match_dict, tags=None, failed_needles=None, frame=None)
    assert res_dict["result"] == "softfail"

    # record_screenfail with None args
    res_fail = t_clean.record_screenfail(img=None, needles=None, tags=None, overall=None)
    assert res_fail["result"] == "fail"

    # compute_test_execution_time when start_time is 0 and non-zero
    t_clean.test_start_time = 0
    t_clean.compute_test_execution_time()
    assert t_clean.execution_time == 0
    t_clean.test_start_time = 1.0
    t_clean.compute_test_execution_time()
    assert t_clean.execution_time > 0

    # save_test_result without extra_test_results
    t_clean.extra_test_results = None
    t_clean.save_test_result()


def test_basetest_extra_results_and_sound_image(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = basetest.BaseTest("extra")
    t.script = "tests/extra.pm"
    t.register_extra_test_results([{"name": "kept"}, {"name": "defaulted", "script": "unk"}])
    t.register_extra_test_results([{"name": "explicit", "script": "given.pm"}])
    assert t.extra_test_results == [
        {"name": "kept", "script": "tests/extra.pm"},
        {"name": "defaulted", "script": "tests/extra.pm"},
        {"name": "explicit", "script": "given.pm"},
    ]

    monkeypatch.setattr(autotest, "get_current_test", lambda: t)
    assert basetest.details() is t.details
    assert basetest.total_result_count() == basetest.get_total_result_count()
    assert basetest.execution_time(1.0) > 0

    img = MagicMock()
    monkeypatch.setattr(basetest.core.Image, "read", lambda _path: img)
    found = {
        "needle": {"name": "sound", "file": "sound.json"},
        "area": [{"x": 1, "y": 2, "w": 3, "h": 4, "result": "ok", "similarity": 0.9}],
        "error": None,
    }
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {"found": found, "candidates": []})
    matched = t.verify_sound_image("audio.wav", "sound")
    assert matched["needle"].name == "sound"
    assert matched["area"] == found["area"]
    assert t.details[-1]["needle"] == "sound"

    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {"candidates": [found]})
    assert t.verify_sound_image("audio.wav", "sound", check=True) is None
    assert t.verify_sound_image("audio.wav", "sound") is None


def test_basetest_serial_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    t_clean = basetest.BaseTest("clean_serial")
    vars.set_var("BACKEND", "qemu")
    t_clean.serial_failures = [
        {"pattern": "kernel panic", "message": "Kernel Panic", "type": "hard"},
        {"pattern": "info line", "message": "Info message", "type": "info"},
    ]
    monkeypatch.setattr(t_clean, "get_new_serial_output", lambda: "kernel panic occurred\n")
    with pytest.raises(RuntimeError, match="Got serial hard failure"):
        t_clean.search_for_expected_serial_failures()

    # get_new_serial_output when rsp is not a dict
    t2 = basetest.BaseTest("t2")
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: None)
    assert not t2.get_new_serial_output()

    # parse_serial_output_qemu with non-matching pattern and soft error
    t2.serial_failures = [
        {"pattern": "", "message": "empty", "type": "soft"},
        {"pattern": "soft match", "message": "Soft error", "type": "soft"},
        {"pattern": "never matches", "message": "None", "type": "soft"},
    ]
    monkeypatch.setattr(t2, "get_new_serial_output", lambda: "unrelated line\nsoft match line\n")
    t2.parse_serial_output_qemu()
    assert t2.result_value == "softfail"

    # skip_if_not_running when result_value already set
    t_skip = basetest.BaseTest("skip")
    t_skip.result_value = "fail"
    t_skip.skip_if_not_running()
    assert t_skip.result_value == "fail"

    # parse_serial_output_qemu does not downgrade severity
    t_sev = basetest.BaseTest("sev")
    t_sev.result_value = "fail"
    t_sev.serial_failures = [{"pattern": "info_msg", "message": "info", "type": "info"}]
    monkeypatch.setattr(t_sev, "get_new_serial_output", lambda: "info_msg\n")
    t_sev.parse_serial_output_qemu()
    assert t_sev.result_value == "fail"

    # runtest when test fails without dying
    t_failed_not_died = basetest.BaseTest("failednotdied")
    t_failed_not_died.name = "failednotdied"
    monkeypatch.setattr(t_failed_not_died, "run", lambda *args: setattr(t_failed_not_died, "result_value", "fail"))
    with pytest.raises(RuntimeError, match="test failednotdied failed"):
        t_failed_not_died.runtest()
