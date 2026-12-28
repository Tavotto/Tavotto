"""样本矩阵里的第一列、最后一列没有天然的回归方向。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_conventions as conventions, ai_data_figure as adf
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_row_groups import genes
from tests.test_ai_data_xlsx_layers import book


def _replicates(tmp_path, kind):
    if kind == "numbered":
        rows, merges = genes(17, hole=True)
    else:
        visits = ["D0"] * 3 + ["D5"] * 3
        rows = [
            ["Group", *(["Reference"] * 6), *(["Sample"] * 6)],
            ["Visit", *visits, *visits],
            ["Label", *(f"{key}_R{i}" for key in ("C0", "C5", "S0", "S5") for i in (1, 2, 4))],
            *[[f"item-{i}", *range(12)] for i in range(17)],
        ]
        merges = []
        if kind == "flat":
            rows = rows[2:]
    for i, row in enumerate(rows[3 if kind == "layers" else 1 :]):
        for j in range(1, len(row)):
            if row[j] is not None:
                row[j] = 8.3 + ((i * (3 + j % 5) + j) % 17) / 13
    path = book(tmp_path, rows, merges)
    return adf.inspect_data_source(path, v2=True)


@pytest.mark.parametrize("kind", ["numbered", "layers", "flat"])
def test_only_draw_relationships_between_samples_when_asked(tmp_path, kind):
    s = _replicates(tmp_path, kind)
    if kind == "layers":
        assert s.header_layers[0] == 3
    items = _proposed_items(tmp_path)
    assert items[0]["title_code"] == "heatmap"
    assert items[0]["values"]["y"] == s.columns[1:]
    assert not any(i["values"]["x"] in s.columns[1:] for i in items)

    x, y = s.columns[1], s.columns[-1]
    selected = _proposed_items(tmp_path, answers={"x": x, "y": y})
    assert (selected[0]["values"]["x"], selected[0]["values"]["y"]) == (x, [y])


def test_moving_the_heatmap_to_the_front_does_not_hide_unrelated_measures(tmp_path):
    rows, _ = genes(12, numbered=False)
    for i, row in enumerate(rows[1:]):
        row[1] = 21 + (i * 5) % 13
    book(tmp_path, rows)
    items = _proposed_items(tmp_path, hint="请画热图")
    assert items[0]["title_code"] == "heatmap"
    assert any(i["values"]["x"] == rows[0][1] for i in items[1:])


SAMPLES = ["Ref · a_R1", "Ref · a_R3", "Test · b_R1", "Test · b_R2"]


def test_sample_suffixes_need_identity_but_can_have_gaps():
    assert conventions.replicate_blocks(SAMPLES)


@pytest.mark.parametrize(
    "last",
    [
        "Other · b_R2",  # 每组至少两次
        "Test · b_R1",  # 同一编号重复出现
        "Test · b_R01",
        "Test · c_R2",  # 同组应有同一个前缀
        "Test · b_D2",  # 日期而非重复
        "Test · b_R0",
        "Test · b_R" + "9" * 5000,
        "Test · R2",
        "b_R2",
    ],
)
def test_mixed_measurements_and_ambiguous_labels_are_not_replicate_blocks(last):
    assert not conventions.replicate_blocks([*SAMPLES[:-1], last])


def test_one_prefix_cannot_identify_different_groups():
    assert not conventions.replicate_blocks([c.replace("b_R", "a_R") for c in SAMPLES])
