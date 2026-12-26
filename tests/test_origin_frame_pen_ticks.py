"""没有轴对象的图层，刻度线和轴线用同一支边框笔。"""

from pathlib import Path

from support.origin_http import post_origin_copy
from tavotto.engine import originchart
from test_chart_native_api import _render, project as _native_project

project = _native_project
SAMPLE = Path(__file__).parent / "fixtures/origin/originlab/2Ys_StackColLine.opju"
RIGHT = ("y_major", "y_minor")


def _open(client):
    response = client.post("/api/assets/import?name=double-y.opju", data=SAMPLE.read_bytes())
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def test_the_right_axis_ticks_are_as_thick_as_its_line(project):
    panel = _open(project[0])["imported_chart"]
    left, right = panel["chart"]["model"]["axes"]
    assert [right["tick_marks"][key]["width"] for key in RIGHT] == [1.5, 1.5]
    assert [left["tick_marks"][key]["width"] for key in RIGHT] == [1.5, 1.5]


def test_a_panel_opened_with_thin_right_ticks_still_saves(project, monkeypatch):
    client = project[0]
    read = originchart.import_view

    def archived(*args, **kwargs):
        source, chart, edits, omissions = read(*args, **kwargs)
        for key in RIGHT:
            del chart["model"]["axes"][1]["tick_marks"][key]["width"]
        return source, chart, edits, omissions

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_view", archived)
        opened = _open(client)
    panel = opened["imported_chart"]
    chart, edits = panel["chart"], panel["overrides"]
    hot = _render(client, chart, edits, file=opened["id"])
    saved = post_origin_copy(client, opened["id"], panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()


def test_an_upright_right_title_keeps_its_distance_from_the_numbers(project):
    client = project[0]
    opened = _open(client)
    panel = opened["imported_chart"]
    hot = _render(client, panel["chart"], panel["overrides"], file=opened["id"])
    title = next(e for e in hot["manifest"]["elements"] if e["gid"] == "axes_1.ylabel")
    # 参照图宽 1600 像素时，标题墨迹左缘在 1466 像素处；旧画法在 1457。
    assert abs(title["bbox"][0] * 1600 - 1466) < 3
