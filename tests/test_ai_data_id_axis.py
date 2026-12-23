"""名叫 `Sample` 的文字列被点名当横轴（维护者 2026-12-23 定放宽）：只有几个取值、每个至少 3 行时当类别横轴；其余照旧当编号。
量的对象是 `propose` 的响应（出没出备选、用了哪几列），不是内部函数。"""

from __future__ import annotations

import csv

import pytest

from tavotto.engine import ai_data_propose as P


@pytest.fixture(autouse=True)
def _dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")


def _run(tmp_path, samples, per, answers, column="Sample"):
    d = tmp_path / "proj" / "g"
    d.mkdir(parents=True)
    rows = [
        [s, g, round(1 + i + 0.31 * j + (g == "TAC"), 2)]
        for i, s in enumerate(samples)
        for g in ("Sham", "TAC")
        for j in range(per)
    ]
    with open(d / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([[column, "Group", "Value"], *rows])
    return P.propose(
        d.parent, project="p", folder="g", render="lazy", understand=False, answers=answers
    )


def _top(out):
    return next(i for i in out["items"] if i["recommended"])


def _notes(out):
    return [d["reason_code"] for d in out.get("dropped") or []]


PICK = {"x": "Sample", "y": "Value", "group": "Group"}


@pytest.mark.parametrize("column", ["Sample", "样本", "sample_id"])
def test_a_repeated_sample_name_can_be_the_axis_and_keeps_the_colour_group(tmp_path, column):
    out = _run(tmp_path, ["WT-2d", "WT-14d"], 5, {**PICK, "x": column}, column)
    assert out["kind"] == "candidates", out
    assert (_top(out)["values"]["x"], _top(out)["values"]["group"]) == (column, "Group")
    assert "x_not_usable" not in _notes(out)


def test_a_paired_subject_measured_once_per_condition_stays_an_id(tmp_path):
    out = _run(tmp_path, [f"S{i}" for i in range(6)], 1, PICK)
    assert "x_not_usable" in _notes(out)


def test_without_naming_it_the_rules_never_use_it(tmp_path):
    out = _run(tmp_path, ["WT-2d", "WT-14d"], 5, {})
    for item in out.get("items") or []:
        assert "Sample" not in (item["values"].get("x"), item["values"].get("group"))
