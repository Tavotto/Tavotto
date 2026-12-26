"""公开数据考卷（`public_cases.json`，论文随图发布的原始数据，CC0 / CC BY）：形状合法、出处齐全，且**每条此刻的判定与归因等于记下的 `status` / `cause`**（双向棘轮）。

判据的主语：用户把真实文件拖进来、点了那张表、什么都没答时，数据页给的第一张图——懒模式、只跑规则、不调模型、不联网；第一张还要真画一次。
变好了（某条由 `unreadable` 变 `ok`）也会让这里红：说明那个 PR 改变了读表或推荐，跑
`.venv/bin/python scripts/dev/data_figure_bench.py --suite public --write-back` 把新判定记进用例并在 PR 里写明前后（留出集只量、不据它改规则）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "support"))

import data_figure_layout as LAY  # noqa: E402
import data_figure_public as PUB  # noqa: E402

CASES = PUB.load_public_cases()


def test_every_file_is_attributed_and_nothing_else_is_in_the_folder():
    sources = (LAY.PUBLIC_DIR / "SOURCES.md").read_text(encoding="utf-8")
    files = {c["file"] for c in CASES}
    on_disk = {p.name for p in LAY.PUBLIC_DIR.iterdir() if p.name != "SOURCES.md"}
    assert files == on_disk
    for c in CASES:
        assert f"| {c['id']} | `{c['file']}` |" in sources, c["id"]


def test_every_split_is_known():
    """现有各题都是开发题：PX-86～PX-114 于 2026-12-26 打开（ADR 0247 修订 2026-12-26）。"""
    assert {c["split"] for c in CASES} <= set(PUB.SPLITS)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_each_case_is_well_formed(case):
    PUB.check_case_shape(case)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_each_case_still_gets_the_recorded_verdict(case, tmp_path):
    m = PUB.judge(case, tmp_path)
    assert (m["verdict"], m["cause"]) == (case["status"], case["cause"]), (m["misses"], m["got"])


def test_a_wrong_first_figure_is_reported_as_wrong(tmp_path):
    """反证：读得成、判对的那条把期望换成别的画法，就判 `wrong_method`。"""
    case = next(c for c in CASES if c["status"] == "ok")
    bad = {**case, "expect": {"acceptable_top": ["hist"]}}
    m = PUB.judge(bad, tmp_path)
    assert (m["verdict"], m["cause"]) == ("wrong", "wrong_method")


@pytest.mark.parametrize(
    ("groups", "got", "ok"),
    [
        ("ROI", {"top": "points_mean", "x": "ROI"}, True),
        ("ROI", {"top": "points_mean", "x": "subject"}, False),  # 分组画错了
        ("ROI", {"top": "scatter", "x": "ROI"}, False),  # 没有按组画出重复
        (None, {"top": "points_mean", "x": "ROI"}, False),  # 答案没写分组
        (["WT", "KO"], {"top": "box_points", "stack": ["WT", "KO"]}, True),
        (["WT", "KO"], {"top": "points_mean", "x": "WT", "stack": []}, False),
        (["WT", "KO"], {"top": "points_mean", "stack": ["WT", "KO", "SEM"]}, False),
    ],
)
def test_repeats_drawn_by_the_recorded_groups_count_as_handled(groups, got, ok):
    case = {"expect": {"replicates": True}, "structure": {"groups": groups}}
    got = {"kind": "candidates", "y": [], "replicates": False, **got}
    assert (PUB.all_misses(case, got) == []) is ok


@pytest.mark.parametrize(
    ("drawn", "answer", "same"),
    [
        ("E (keV)", "A:# E (keV)", True),
        ("col1", "A:", True),
        ("col28", "AB:", True),
        ("col2", "A:", False),
        ("dose", "A:", False),
        ("col1", "A:dose", False),
        ("No. 1", "A:#", False),
    ],
)
def test_column_names_differ_only_in_a_leading_hash_or_a_missing_name(drawn, answer, same):
    """只统一列名写法：开头的「#」不算差别，没有名字的列按位置对应；别的列仍是别的列。"""
    assert PUB._same(drawn, answer) is same
