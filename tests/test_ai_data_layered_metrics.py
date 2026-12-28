# ruff: noqa: F811 - project 是测试夹具
"""一个类别下有不同量纲的测量和各自的误差。"""

import pytest

from tavotto.engine import ai_data_recipe as recipe
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_xlsx_layers import book, read


def measurements():
    return [
        ["Material", "Flow", None, "Removal", None],
        [None, "Flux (L/h)", "error bar", "Fraction", "SD"],
        ["Glass", 4.2, 0.2, 0.73, 0.01],
        ["Steel", 32.5, 3.1, 0.1, 0.015],
        ["Quartz", 14, 1.2, 0.6, 0.09],
    ]


def test_distinct_quantities_use_their_own_axes_and_error_columns(project):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    path = book(folder, measurements())
    request = dict(table=path.name, sheet="Raw", render="lazy", understand=False)
    out = propose(client, **request).get_json()
    y = ["Flow · Flux (L/h)", "Removal · Fraction"]
    assert [i["quantity"] for i in out["items"]] == y
    assert [i["error"] for i in out["items"]] == ["unknown", "sd"]
    assert [i["error_column"] for i in out["items"]] == ["Flow · error bar", "Removal · SD"]
    for item in out["items"]:
        assert item["values"]["x"] == "Material" and item["values"]["y"] == [item["quantity"]]
        assert item["facts"]["drawn"] == 3
    assert out["roles"]["options"]["y"] == y
    assert (
        commit(client, out["session"], out["items"][0]["id"]).get_json()["data_check"] == "verified"
    )
    manual = propose(client, **request, answers={"y": y[1]}).get_json()
    assert manual["items"][0]["values"]["y"] == y[1:]


@pytest.mark.parametrize(
    "row,col,value",
    [(1, 3, "Flux (L/h)"), (1, 4, "Other"), (3, 0, "Glass"), (2, 2, -0.5), (4, 4, "bad")],
)
def test_shared_or_ambiguous_axes_do_not_split(tmp_path, row, col, value):
    raw = measurements()
    raw[row][col] = value
    assert not recipe._layered_summary_pairs(read(book(tmp_path, raw)))
