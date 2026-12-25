"""默认字体、负号这些后来才记进模型的字段，不能让旧图写不回去。"""

from pathlib import Path

from support.origin_http import post_origin_copy, read_origin_copy
from tavotto.engine import chartmodel, originchart, originreplay
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def test_an_older_panel_still_reopens_edits_and_saves(project, monkeypatch):
    client, root = project
    raw = (FIXTURES / "Climate.opju").read_bytes()
    read = originchart.import_view

    def archived(*args, **kwargs):
        source, chart, edits, omissions = read(*args, **kwargs)
        for key in originreplay.DRAWING_KEYS:
            chart["model"].pop(key, None)
        return source, chart, edits, omissions

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_view", archived)
        opened = client.post(
            "/api/assets/import",
            query_string={"name": "old.opju", "page": "Graph4"},
            data=raw,
        ).get_json()
    panel = opened["imported_chart"]
    edits = [*panel["overrides"], dict(gid="axes_0.xticks", prop="fontsize", value=14)]
    hot = _render(client, panel["chart"], edits, file=opened["id"])
    saved = post_origin_copy(
        client, opened["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    reopened = client.post(
        "/api/assets/import",
        query_string={"name": "again.opju", "page": "Graph4"},
        data=read_origin_copy(saved.get_json()),
    )
    assert reopened.status_code == 201, reopened.get_json()


def test_an_older_surface_colorbar_keeps_its_minus_sign_and_still_saves(project, monkeypatch):
    client, root = project
    raw = (FIXTURES / "RaisedReliefMap.opju").read_bytes()
    read = originchart.import_view

    def archived(*args, **kwargs):
        source, chart, edits, omissions = read(*args, **kwargs)
        for key in originreplay.DRAWING_KEYS:
            chart["model"].pop(key, None)
        for series in chart["model"]["series"]:
            chartmodel.series_color_scale(series).get("colorbar_style", {}).pop("minus_sign", None)
        return source, chart, edits, omissions

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_view", archived)
        opened = client.post("/api/assets/import?name=old.opju", data=raw).get_json()
    panel = opened["imported_chart"]
    hot = _render(client, panel["chart"], panel["overrides"], file=opened["id"])
    saved = post_origin_copy(
        client,
        opened["id"],
        panel,
        chart=panel["chart"],
        patches=panel["overrides"],
        render=hot,
    )
    assert saved.status_code == 201, saved.get_json()
