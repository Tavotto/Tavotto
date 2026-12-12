"""真实版式用例集（`layout_cases.json`，外部评审 2026-12-11 的 19 份表 + 8 句话）：形状合法，且**每条此刻的判定等于记下的 `status`**（双向棘轮）。

判据的主语：用户什么都没答（只带那句话）时，数据页给的第一张图——懒模式、只跑规则、不调模型、不联网。
变好了（某条由 `wrong` 变 `ok`）也会让这里红：说明那个 PR 改变了推荐结果，跑
`.venv/bin/python scripts/dev/data_figure_bench.py --suite layout --write-back` 把新判定记进用例并在 PR 里写明前后。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "support"))

import data_figure_layout as L  # noqa: E402

CASES = L.load_layout_cases()


def test_the_set_covers_the_review():
    ids = [c["id"] for c in CASES]
    assert (
        sum(i.startswith("LC-") for i in ids) == 19 and sum(i.startswith("LH-") for i in ids) == 8
    )
    assert all(c.get("hint") for c in CASES if c["id"].startswith("LH-"))
    assert any(name.endswith(".xlsx") for c in CASES for name in c["tables"])


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_each_case_is_well_formed(case):
    L.check_case_shape(case)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_each_case_still_gets_the_recorded_verdict(case, tmp_path):
    m = L.judge(case, tmp_path)
    assert m["verdict"] == case["status"], (m["misses"], m["got"])


def test_a_wrong_first_figure_is_reported_as_wrong(tmp_path):
    """反证：期望换成别的画法，同一张表就判 `wrong`；去掉「不许」也不会把有害的图放过。"""
    case = next(c for c in CASES if c["id"] == "LC-01")
    bad = {**case, "expect": {**case["expect"], "acceptable_top": ["hist"]}}
    assert L.judge(bad, tmp_path / "a")["verdict"] == "wrong"
    harm = next(c for c in CASES if c["id"] == "LC-09")
    assert L.judge(harm, tmp_path / "b")["verdict"] == "wrong"
    assert L.judge({**harm, "expect": {}}, tmp_path / "c")["verdict"] == "needs"


def test_the_columns_are_read_from_the_first_figure_not_from_the_roles(tmp_path, monkeypatch):
    """反证（Codex #2811）：`roles` 报了 4 列纵轴、推荐的那张图只画了 1 列 → 判 `wrong`。"""
    case = next(c for c in CASES if c["id"] == "LH-00")
    real = L.P.propose

    def drops_columns(*a, **kw):
        out = real(*a, **kw)
        top = out["items"][0]
        top["values"] = {**top["values"], "y": top["values"]["y"][:1]}
        return out

    monkeypatch.setattr(L.P, "propose", drops_columns)
    got = L.judge(case, tmp_path)
    assert got["verdict"] == "wrong" and any("y=" in m for m in got["misses"]), got
