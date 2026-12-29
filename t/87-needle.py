# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

import json
from pathlib import Path

import pytest

from os_autoinst import core, needle, needle_git, needle_image, vars


@pytest.fixture(autouse=True)
def _reset_needle_state() -> None:
    needle.set_needles_dir(None)
    needle.reset_image_cache()
    needle.cleanuphandler = None
    needle.needles.clear()
    needle.tags.clear()


def test_is_click_point_valid() -> None:
    assert needle.is_click_point_valid("center")
    assert needle.is_click_point_valid({"xpos": 10, "ypos": 20})
    assert not needle.is_click_point_valid({"xpos": 0, "ypos": 20})
    assert not needle.is_click_point_valid("invalid")
    assert not needle.is_click_point_valid(123)


def test_needle_uninitialized() -> None:
    with pytest.raises(RuntimeError, match="needles not initialized"):
        needle.Needle("foo.json")


def test_needle_init_and_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    abs_nonexistent = tmp_path / "nonexistent_abs"
    with pytest.raises(RuntimeError, match="Can't init needles from"):
        needle.init(str(abs_nonexistent))

    vars.set_var("CASEDIR", str(tmp_path))
    with pytest.raises(RuntimeError, match="the needles will be loaded from"):
        needle.init("relative_nonexistent")

    rel_needles = tmp_path / "rel_needles"
    rel_needles.mkdir()
    res_rel = needle.init("rel_needles")
    assert res_rel == str(rel_needles)

    needles_folder = tmp_path / "needles"
    needles_folder.mkdir()
    (needles_folder / "test_init.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (needles_folder / "test_init.json").write_text(
        json.dumps({"tags": ["init_tag"], "area": [{"type": "match"}]}),
        encoding="utf-8",
    )
    (needles_folder / "broken_init.json").write_text("{ broken", encoding="utf-8")

    vars.set_var("PRODUCTDIR", str(tmp_path))
    vars.set_var("NEEDLES_DIR", None)

    cleaned = False

    def on_clean() -> None:
        nonlocal cleaned
        cleaned = True

    needle.cleanuphandler = on_clean
    res_dir = needle.init()
    assert res_dir == str(needles_folder)
    assert cleaned
    assert needle.needles_dir() == str(needles_folder)
    assert "test_init" in needle.needles
    assert vars.get_var("NEEDLES_GIT_URL") == "UNKNOWN (no .git found)"
    assert vars.get_var("NEEDLES_GIT_HASH") == "UNKNOWN"

    needle.cleanuphandler = None
    vars.set_var("NEEDLES_DIR", str(needles_folder))
    needle.init()

    needle.set_needles_dir(tmp_path)
    assert needle.needles_dir() == str(tmp_path)


def test_checkout_git_refspec_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    needles_folder = tmp_path / "needles"
    needles_folder.mkdir()
    assert needle.checkout_git_refspec(tmp_path / "absent") == (None, None)

    vars.set_var("NEEDLES_GIT_REFSPEC", "bad_ref")
    with pytest.raises(RuntimeError, match="Failed to check out 'bad_ref'"):
        needle.checkout_git_refspec(needles_folder)

    vars.set_var("NEEDLES_GIT_REFSPEC", "good_ref")
    monkeypatch.setattr(needle_git.osutils, "run", lambda *args: (0, "output\n"))
    needle.checkout_git_refspec(needles_folder)
    vars.set_var("NEEDLES_GIT_REFSPEC", None)

    def fake_git_run(*args: object) -> tuple[int, str]:
        if "remote" in args and "get-url" in args:
            return 0, "https://example.com/needles.git\n"
        if "remote" in args:
            return 0, "origin\n"
        if "rev-parse" in args:
            return 0, "deadbeef1234\n"
        return 0, ""

    monkeypatch.setattr(needle_git.osutils, "run", fake_git_run)
    url, ghash = needle.checkout_git_refspec(Path(".git").resolve().parent)
    assert url == "https://example.com/needles.git"
    assert ghash == "deadbeef1234"

    def fake_git_run_no_origin(*args: object) -> tuple[int, str]:
        if "remote" in args:
            return 0, "other_remote\n"
        return 0, "abc\n"

    monkeypatch.setattr(needle_git.osutils, "run", fake_git_run_no_origin)
    url_no_orig, _ = needle.checkout_git_refspec(Path(".git").resolve().parent)
    assert "origin remote not found" in str(url_no_orig)


def test_needle_construction_errors(tmp_path: Path) -> None:
    needle.set_needles_dir(tmp_path)
    with pytest.raises(RuntimeError, match="is not under needle directory"):
        needle.Needle("/some/other/path/needle.json")

    broken_json = tmp_path / "broken.json"
    broken_json.write_text("{ broken", encoding="utf-8")
    assert needle.Needle(str(broken_json)) is None

    not_dict = tmp_path / "not_dict.json"
    not_dict.write_text("[1, 2, 3]", encoding="utf-8")
    assert needle.Needle(str(not_dict)) is None

    no_match = tmp_path / "no_match.json"
    no_match.write_text(json.dumps({"area": [{"type": "exclude"}]}), encoding="utf-8")
    assert needle.Needle(str(no_match)) is None

    no_png = tmp_path / "no_png.json"
    no_png.write_text(json.dumps({"area": [{"type": "match"}]}), encoding="utf-8")
    assert needle.Needle(str(no_png)) is None

    inv_click = tmp_path / "inv_click.json"
    inv_click.write_text(json.dumps({"area": [{"type": "match", "click_point": "bad"}]}), encoding="utf-8")
    assert needle.Needle(str(inv_click)) is None

    dup_click = tmp_path / "dup_click.json"
    dup_click.write_text(
        json.dumps({
            "area": [
                {"type": "match", "click_point": "center"},
                {"type": "match", "click_point": "center"},
            ]
        }),
        encoding="utf-8",
    )
    assert needle.Needle(str(dup_click)) is None

    mixed_click = tmp_path / "mixed_click.json"
    mixed_click.write_text(
        json.dumps({
            "area": [
                {"type": "match", "click_point": {"xpos": 1, "ypos": 1, "id": "p1"}},
                {"type": "match", "click_point": "center"},
            ]
        }),
        encoding="utf-8",
    )
    assert needle.Needle(str(mixed_click)) is None

    (tmp_path / "test_needle.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    valid_click_id = tmp_path / "valid_click_id.json"
    valid_click_id.write_text(
        json.dumps({
            "area": [
                "not_a_dict",
                {"type": "match", "click_point": {"xpos": 1, "ypos": 1, "id": "p1"}},
            ],
            "png": "test_needle.png",
        }),
        encoding="utf-8",
    )
    assert needle.Needle(str(valid_click_id)) is not None

    dup_click_id = tmp_path / "dup_click_id.json"
    dup_click_id.write_text(
        json.dumps({
            "area": [
                {"type": "match", "click_point": {"xpos": 1, "ypos": 1}},
                {"type": "match", "click_point": {"xpos": 2, "ypos": 2}},
            ]
        }),
        encoding="utf-8",
    )
    assert needle.Needle(str(dup_click_id)) is None


def test_needle_lifecycle_and_methods(tmp_path: Path) -> None:
    needle.set_needles_dir(tmp_path)
    png_file = tmp_path / "test_needle.png"
    png_file.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    json_file = tmp_path / "test_needle.json"
    data = {
        "tags": ["tag1", "tag1", "tag2"],
        "properties": ["prop1", {"name": "prop2", "value": "val2"}],
        "area": [
            {
                "xpos": 10,
                "ypos": 10,
                "width": 100,
                "height": 50,
                "type": "match",
                "margin": 20,
                "match": 95,
                "processing_flags": ["flag1"],
                "max_offset": 5,
                "click_point": {"xpos": 5, "ypos": 5, "id": "p1"},
            },
            {
                "xpos": 0,
                "ypos": 0,
                "width": 10,
                "height": 10,
                "type": "exclude",
            },
        ],
    }
    json_file.write_text(json.dumps(data), encoding="utf-8")

    n = needle.Needle(str(json_file))
    assert n is not None
    assert n.name == "test_needle"
    assert n.has_tag("tag1")
    assert not n.has_tag("tag_unknown")
    assert n.has_property("prop1")
    assert n.has_property("prop2")
    assert not n.has_property("prop_unknown")
    assert n.get_property_value("prop2") == "val2"
    assert n.get_property_value("unknown") is None

    # Workaround needle: verify file basename wins over json name
    poo_json = tmp_path / "distri-poo12345-test.json"
    poo_png = tmp_path / "distri-poo12345-test.png"
    poo_png.write_bytes(b"\x89PNG\r\n\x1a\n")
    poo_json.write_text(
        json.dumps({"name": "ignored_json_name", "area": [{"type": "match"}]}),
        encoding="utf-8",
    )
    n_workaround = needle.Needle(str(poo_json))
    assert n_workaround is not None
    assert n_workaround.name == "distri-poo12345-test"
    assert n_workaround.get_property_value("workaround") == "poo#12345"

    n_dict = needle.Needle({
        "name": "ignored_in_dict",
        "file": "distri-poo12345-test.json",
        "area": [{"type": "match"}],
        "png": "distri-poo12345-test.png",
    })
    assert n_dict is not None
    assert n_dict.name == "distri-poo12345-test"

    n_noworkaround = needle.Needle(str(json_file))
    assert n_noworkaround is not None
    assert n_noworkaround.get_property_value("workaround") is None

    j = n.to_json()
    assert j["name"] == "test_needle"
    assert j["unregistered"] is None

    n.unregister()
    assert n.unregistered == "unknown reason"
    n.unregister("custom reason")
    assert n.unregistered == "unknown reason"

    # Test unregister when multiple needles share a tag
    n_share1 = needle.Needle({
        "name": "share1",
        "file": "test_needle.json",
        "tags": ["shared_tag"],
        "area": [{"type": "match"}],
        "png": "test_needle.png",
    })
    n_share2 = needle.Needle({
        "name": "share2",
        "file": "test_needle.json",
        "tags": ["shared_tag"],
        "area": [{"type": "match"}],
        "png": "test_needle.png",
    })
    assert n_share1 and n_share2
    n_share1.unregister("reason1")
    assert "shared_tag" in needle.tags
    n_share2.unregister("reason2")
    assert "shared_tag" not in needle.tags
    # unregister again when tag already removed from tags dict
    n_share2.unregister("reason3")


def test_wrap_match_preserves_non_mapping_needle_values() -> None:
    match = {"needle": "already-wrapped", "ok": True}
    assert needle.wrap_match(match) == match


def test_tags_search_and_all(tmp_path: Path) -> None:
    needle.set_needles_dir(tmp_path)
    (tmp_path / "n1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (tmp_path / "n2.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    (tmp_path / "n1.json").write_text(
        json.dumps({"tags": ["inst", "boot"], "area": [{"type": "match"}]}),
        encoding="utf-8",
    )
    (tmp_path / "n2.json").write_text(
        json.dumps({"tags": ["inst"], "area": [{"type": "match"}]}),
        encoding="utf-8",
    )

    n1 = needle.Needle("n1.json")
    n2 = needle.Needle("n2.json")
    assert n1 is not None and n2 is not None
    needle.needles[n1.name] = n1
    needle.needles[n2.name] = n2

    assert needle.tags_search("") == []
    assert len(needle.tags_search("unknown")) == 0
    assert len(needle.tags_search("inst")) == 2
    assert len(needle.needle_tags("inst boot")) == 1
    assert needle.needle_tags("inst boot")[0].name == "n1"
    assert len(needle.all_needles()) == 2


def test_image_loading_and_caching(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = Path("t/data")
    bootmenu_png = data_dir / "bootmenu.test.png"
    bootmenu_ref = data_dir / "bootmenu.ref.json"
    needle.set_needles_dir(data_dir)

    replaced: list[tuple[int, int, int, int]] = []
    real_replace = needle_image.replace_image_rect

    def fake_replace(image: core.Image, x: int, y: int, width: int, height: int) -> None:
        replaced.append((x, y, width, height))
        real_replace(image, x, y, width, height)

    monkeypatch.setattr(needle_image, "replace_image_rect", fake_replace)
    n = needle.Needle(str(bootmenu_ref))
    assert n is not None
    img = n.get_image()
    assert img is not None
    assert img.width > 0
    assert replaced == [(100, 60, 195, 100), (75, 115, 100, 100)]
    assert n._load_image_with_caching() is img

    n_fail = needle.Needle(str(data_dir / "bootmenu-fail.ref.json"))
    assert n_fail is not None
    assert n_fail.get_image() is not None

    area = n.area[0]
    cropped = n.get_image(area)
    assert cropped is not None
    assert cropped.width == area["width"]
    cropped_cached = n.get_image(area)
    assert cropped_cached is cropped

    assert needle.image_cache_size() >= 2
    needle.clean_image_cache(limit=100)
    needle.clean_image_cache(limit=-1)
    needle.clean_image_cache(limit=1)
    assert needle.image_cache_size() == 1
    needle.clean_image_cache(limit=0)
    assert needle.image_cache_size() == 0

    assert needle.copy_image_rect(img, -100, -100, 50, 50) is None

    monkeypatch.setattr(n, "png", str(tmp_path / "nonexistent.png"))
    assert n._load_image(n.png) is None
    assert n.get_image() is None
