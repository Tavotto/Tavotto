# ruff: noqa: F811 - project 是测试夹具
"""带指标尾注的短表，保留不等长的参考组和观测组。"""

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def panel():
    return [
        [None, "Fig. S2", None],
        ["B", "REF", "ALT"],
        [None, 1, 0.6],
        [None, 1, 0.4],
        [None, None, 0.9],
        [None, None, 0.3],
        [None, None, "Marker4"],
    ]


def test_caption_is_not_a_seventh_observation(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    path = book(folder, panel())
    s = read(path, region="A1:C7")
    assert s.columns == ["REF", "ALT"] and s.section_details == ("Marker4",)
    assert s.header_line == 2 and len(s.rows) == 4
    assert s.rows == read(path, header_row=2, region="A1:C7").rows
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(path, "Raw", "captioned", ("Marker4",), "A1:C7") == (
        s.columns,
        s.rows,
    )
    req = dict(table=path.name, sheet="Raw", region="A1:C7", render="lazy", understand=False)
    out = propose(client, **req, hint="Marker4 in REF and ALT").get_json()
    top = out["items"][0]
    assert top["title_code"] == "points_mean" and top["values"]["stack"] == s.columns
    assert commit(client, out["session"], top["id"]).get_json()["data_check"] == "verified"
    chosen = propose(client, **req, answers={"x": "ALT", "y": "REF"}).get_json()
    assert not chosen["items"][0]["values"].get("stack")
    assert chosen["items"][0]["values"]["x"] == "ALT"


@pytest.mark.parametrize(
    "i,j,v",
    [
        (2, 1, 2),
        (3, 1, None),
        (6, 1, 1),
        (6, 2, "Check row"),
        (4, 2, "NA"),
        (3, 0, "group"),
        (1, 1, "ALT"),
    ],
)
def test_text_and_incomplete_groups_are_not_silently_declared_a_reference(i, j, v):
    data = panel()
    data[i][j] = v
    rows = [["" if c is None else str(c) for c in r] for r in data]
    assert adf.captioned_groups(rows, list(range(1, 8))) is None
