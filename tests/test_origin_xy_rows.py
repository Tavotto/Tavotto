"""Growing and clearing a native scatter range through the shared data editor."""

from pathlib import Path

from tavotto.engine import chartbind
from test_chart_native_api import project as _native_project

project = _native_project
IRIS = Path(__file__).parent / "fixtures/origin/iris.opju"
ENGINE = dict(tavotto="t", matplotlib="m", numpy="n")


def test_sparse_coordinate_padding_preserves_partial_points_and_original_empty_tail():
    series = [dict(id="s", kind="scatter", x="x", y="y", missing_rows="break")]
    model = dict(dataset=dict(columns={"x": [1, 2], "y": [2, 3]}), series=series)
    edited = {"x": [1, 2, 4], "y": [2, 3]}
    chartbind._trim_curve_padding(model, edited)
    assert edited == {"x": [1, 2, 4], "y": [2, 3, ""]}
    model["dataset"]["columns"] = {"x": [1, 2, ""], "y": [2, 3, ""]}
    edited = {"x": [1, 4, ""], "y": [2, 3, ""]}
    chartbind._trim_curve_padding(model, edited)
    assert edited == {"x": [1, 4, ""], "y": [2, 3, ""]}
