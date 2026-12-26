"""色彩模式要求的归类（ADR 0218 第 4 期 `color_mode`）：`journalfacts_fold.color_modes`。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tavotto.engine import journalfacts_fold, submissioncheck

VECTORS = json.loads(
    (Path(__file__).parent / "golden" / "journal_color_mode_vectors.json").read_text("utf-8")
)["cases"]


def fact(fid, value, *, quote="", strength="required", artifact=None, **extra):
    out = {
        "id": fid,
        "subject": "color_mode",
        "relation": "in",
        "value": value,
        "strength": strength,
        "origin": "journal",
        "quote": quote,
        **extra,
    }
    if artifact:
        out["conditions"] = {"artifact_type": artifact}
    return out


def verdicts(*facts):
    return journalfacts_fold.color_modes(list(facts))


@pytest.mark.parametrize("case", VECTORS, ids=[c["journal"] for c in VECTORS])
def test_rev36_print_and_online_texts(case):
    got = set(journalfacts_fold.color_modes(case["facts"]).values())
    assert got == ({case["verdict"]} if case["verdict"] else set())


@pytest.mark.parametrize("value", [["RGB"], ["RBG"], ["RGB color"], ["RGB", "CMYK"]])
def test_rgb_accepted(value):
    assert verdicts(fact("a", value)) == {"a": "rgb"}


@pytest.mark.parametrize("value", [["CMYK"], ["CYMK"], ["grayscale", "CMYK"]])
def test_cmyk_only(value):
    assert verdicts(fact("a", value, strength="recommended")) == {"a": "cmyk"}


def test_permitted_cmyk_is_not_cmyk_only():
    facts = fact("a", ["CMYK"], strength="permitted"), fact("b", ["RGB"])
    assert verdicts(*facts) == {"b": "rgb"}


def test_print_reason_is_not_print_only():
    text = "Images saved as RGB are not acceptable for printing."
    assert verdicts(fact("a", ["CMYK"], quote=text)) == {"a": "cmyk"}


def test_print_and_online_split_marks_the_cmyk_fact():
    facts = (
        fact("a", ["CMYK"], quote="CMYK (if print colour required)"),
        fact("b", ["RGB"], quote="RGB (for online only colour)"),
    )
    assert verdicts(*facts) == {"a": "print_cmyk"}


@pytest.mark.parametrize(
    "facts",
    [
        # 互相矛盾
        [fact("a", ["RGB"]), fact("b", ["CMYK"])],
        # 整刊只要灰度，与收 RGB 矛盾
        [fact("a", ["RGB"]), fact("b", ["grayscale"])],
        # 限定图类
        [fact("a", ["CMYK"], artifact="colour halftone")],
        [fact("a", ["RGB"], artifact="line art")],
        [fact("a", ["CMYK"], artifact="color figures", condition_text="Halftone images")],
        [fact("a", ["RGB"], conditions={"image_kind": "photo"})],
        # 限定图类的 CMYK 要求也挡住「符合」
        [fact("a", ["RGB"]), fact("b", ["CMYK"], artifact="color photographs")],
        # CMYK 只是退路
        [fact("a", ["CMYK"], quote="We will accept CMYK color files if RGB cannot be provided.")],
        # 灰度、黑白、纯文字
        [fact("a", ["grayscale"])],
        [fact("a", ["Colour", "black and white"], strength="permitted")],
        [fact("a", "不得用 CMYK", relation="text")],
        # 举例 / 通常、非插图对象、外来来源
        [fact("a", ["CMYK"], strength="example")],
        [fact("a", ["CMYK"], strength="typical")],
        [fact("a", ["CMYK"], artifact="graphical abstract")],
        [fact("a", ["CMYK"], artifact="supplementary cover image")],
        [fact("a", ["CMYK"], origin="third_party")],
    ],
)
def test_not_judged(facts):
    assert journalfacts_fold.color_modes(facts) == {}


def test_colour_and_black_and_white_is_not_gray_only():
    facts = (
        fact("a", ["Colour", "black and white"], strength="permitted"),
        fact("b", ["RGB"]),
    )
    assert verdicts(*facts) == {"b": "rgb"}


def _v1(value, **extra):
    return {
        "value": value,
        "strength": "unspecified",
        "origin": {"catalog": "v1", "path": "info.color_mode", "quote": ""},
        **extra,
    }


def _v2(fid):
    return {"value": None, "strength": "required", "origin": {"catalog": "v2", "fact_id": fid}}


@pytest.mark.parametrize(
    ("value", "mark"),
    [
        ("RGB", "rgb"),
        (["RGB", "CMYK"], "rgb"),
        ("RGB recommended, CMYK accepted", "rgb"),
        ("RGB（彩色摄影图像）", None),
        ("online color free; print black-and-white; print color for half-tones", None),
    ],
)
def test_old_catalog_row(value, mark):
    rows = [_v1(value)]
    submissioncheck._mark_color_modes(rows, None)
    assert rows[0]["color_mode"] == mark


def test_old_and_new_catalog_disagreeing_judges_neither():
    rows = [_v1("RGB"), _v2("a")]
    submissioncheck._mark_color_modes(rows, {"facts": [fact("a", ["CMYK"])]})
    assert [r["color_mode"] for r in rows] == [None, None]


def test_the_mark_is_not_sent_to_the_component():
    assert "color_mode" not in submissioncheck.SIDECAR_FIELDS
