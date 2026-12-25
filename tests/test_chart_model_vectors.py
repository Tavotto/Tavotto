"""Golden vectors 侧的 pytest 腿：与 vitest 共跑同一份 chart_model_vectors.json。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import chartmodel as cm

VECTORS = Path(__file__).resolve().parents[1] / "tests" / "golden" / "chart_model_vectors.json"
CASES = json.loads(VECTORS.read_text(encoding="utf-8"))["vectors"]


def test_chart_model_generated_files_are_current():
    script = VECTORS.parents[2] / "scripts" / "gen_chart_model_vectors.py"
    subprocess.run([sys.executable, "-I", str(script)], check=True)


@pytest.mark.parametrize("name", ["grouped-packed-matrix", "contour-grid-packed"])
def test_matrix_validation_decodes_each_row_once(monkeypatch, name):
    model = next(c["model"] for c in CASES if c["name"] == name)
    decode = cm.decode_float_row
    rows = []

    def observe(row, limit, encoding):
        rows.append(row)
        return decode(row, limit, encoding)

    monkeypatch.setattr(cm, "decode_float_row", observe)
    cm.validate_model(model)
    assert rows == model["dataset"]["grids"]["g1"]["values"]


def test_grid_edit_keeps_neighbouring_doubles_and_untouched_rows():
    from tavotto.engine import chartbind

    model = next(c["model"] for c in CASES if c["name"] == "contour-grid-packed")
    grid = model["dataset"]["grids"]["g1"]
    assert cm.grid_values(grid)[0] == [0.04, 0.3, 0.8]
    result = chartbind._edited_grid_rows(grid, [[0, 1, 1.0000000000000002]])
    assert result[1] == grid["values"][1]
    assert cm.grid_values(dict(grid, values=result))[0] == [0.04, 1.0000000000000002, 0.8]


@pytest.mark.parametrize("vector", CASES, ids=lambda v: v["name"])
def test_chart_model_vector(vector):
    model, binding, expect = vector["model"], vector["binding"], vector["expect"]

    def run_model():
        cm.validate_model(model)

    if expect.startswith("binding:"):
        # N4 legend 合同等向量：模型本身合法，判据落在 validate_binding。
        run_model()
        with pytest.raises(cm.ChartModelError) as ei:
            cm.validate_binding(binding, model)
        assert ei.value.code == expect.split(":", 1)[1], f"{vector['name']}: {ei.value.detail}"
        return
    if expect == "ok":
        run_model()
        cm.validate_binding(binding, model)
        return
    with pytest.raises(cm.ChartModelError) as ei:
        if expect == "chart_binding_stale" or expect == "chart_source_mismatch":
            # 这两条的模型本身合法；判据落在绑定代际 / 场景一致性上
            cm.validate_model(model)
            cm.validate_binding(binding, model)
        else:
            run_model()
    assert ei.value.code == expect, f"{vector['name']}: {ei.value.detail}"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_tick_label_shift_must_be_finite(bad):
    # JSON 向量装不下非有限数，两端各自单测。
    model = json.loads(
        json.dumps(next(c["model"] for c in CASES if c["name"] == "tick-label-shift-ok"))
    )
    model["axes"][0]["tick_label_shift"] = {"x": [bad, 0]}
    with pytest.raises(cm.ChartModelError):
        cm.validate_model(model)
