"""本侧不画刻度文字的轴：标签的样式要写到对侧那条记录（Origin 的 layer.x2 / y2）。"""

from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import chartfields, opju, originchart
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures" / "origin"


def _x_label_records(monkeypatch, data, page):
    """底部与顶部两条横轴刻度文字记录。"""
    frames = []
    read = originchart._axis_format

    def spy(b, *args, **kwargs):
        result = read(b, *args, **kwargs)
        frames[:] = args[6]
        return result

    with monkeypatch.context() as patched:
        patched.setattr(originchart, "_axis_format", spy)
        originchart.import_page(data, dict.fromkeys(chartfields.ENGINE_KEYS, "1"), page=page)
    return [
        bytes(opju.sparse(memoryview(data)[a:z], 0, 366, minimum=80))
        for _, a, z in (frames[2], frames[4])
    ]


@pytest.mark.parametrize(
    "sample, page",
    [
        ("originlab/MatrixBubble", "Graph2"),
        ("resaved/MatrixBubble", "Graph2"),
        ("originlab/HeatmapGroup_Preview", "Graph1"),
    ],
)
@pytest.mark.parametrize(
    "prop, value",
    [
        ("fontsize", 21),
        ("color", "#c0392b"),
        ("weight", "bold"),
        ("style", "italic"),
        ("rotation", 45),
        ("visible", False),
    ],
)
def test_bottom_labels_of_a_reversed_matrix_are_written_to_the_top_axis_record(
    project, monkeypatch, sample, page, prop, value
):
    if "Heatmap" in sample and prop in ("color", "visible"):
        pytest.skip("分组热图这排标签预览里本就隐藏；自动颜色按未写入列出")
    client, _ = project
    source = (FIXTURES / (sample + ".opju")).read_bytes()
    asset, opened = import_origin_page(client, f"a.opju&page={page}", source)
    chart = opened["chart"]
    patch = dict(gid="axes_0.xticks", prop=prop, value=value)
    patches = [*opened["overrides"], patch]
    hot = _render(client, chart, patches, file=asset)
    saved = post_origin_copy(client, asset, opened, chart=chart, patches=patches, render=hot)
    if saved.status_code == 409:
        patches = [*patches, *saved.json["params"]["patches"]]
        hot = _render(client, chart, patches, file=asset)
        saved = post_origin_copy(client, asset, opened, chart=chart, patches=patches, render=hot)
    assert saved.status_code == 201, saved.get_json()
    assert not saved.get_json().get("not_saved"), saved.get_json()
    near, far = _x_label_records(monkeypatch, source, page)
    new_near, new_far = _x_label_records(monkeypatch, read_origin_copy(saved.get_json()), page)
    assert new_near == near and new_far != far
