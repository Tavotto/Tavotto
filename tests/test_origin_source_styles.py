"""旧排版里的 Origin 面板补来源样式：只认面板引用的冻结输入。"""

from __future__ import annotations

from pathlib import Path

from test_chart_native_api import project  # noqa: F401

ORIGIN = Path(__file__).parent / "fixtures" / "origin"


def _import(client, name: str, data: bytes) -> dict:
    response = client.post(
        f"/api/assets/import?name={name}", data=data, content_type="application/octet-stream"
    )
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def _styles(client, asset: dict, **changes) -> list | None:
    panel = asset["imported_chart"]
    body = {
        "id": asset["id"],
        "chart": panel["chart"],
        "chart_source": panel["chart_source"],
        **changes,
    }
    response = client.post("/api/svg/chart/source-styles", json=body)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["overrides"]


def test_the_styles_come_from_the_frozen_input_of_the_panel(project):  # noqa: F811
    client, root = project
    asset = _import(client, "iris.opju", (ORIGIN / "iris.opju").read_bytes())
    panel = asset["imported_chart"]
    assert panel["from_origin"] is True and panel["overrides"]
    assert _styles(client, asset) == panel["overrides"]

    # 同一路径换成另一张图的内容：旧面板拿到的仍是自己导入时那一份
    other = _import(client, "fmri.opju", (ORIGIN / "fmri.opju").read_bytes())
    assert other["imported_chart"]["overrides"] != panel["overrides"]
    (root / asset["id"]).write_bytes((root / other["id"]).read_bytes())
    assert _styles(client, asset) == panel["overrides"]
    # 面板自己指向别人的数据（model 对不上）：不给
    assert _styles(client, asset, chart=other["imported_chart"]["chart"]) is None
    assert _styles(client, asset, chart={**panel["chart"], "binding": {}}) is None
    assert _styles(client, asset, chart_source=None) is None


def test_a_package_written_by_export_is_not_a_source(project):  # noqa: F811
    """带画布呈现的导出包里含用户的修改，不能当来源样式。"""
    from tavotto import app as m, chartbundle
    from tavotto.engine import documentassets

    client, _root = project
    asset = _import(client, "iris.opju", (ORIGIN / "iris.opju").read_bytes())
    panel = asset["imported_chart"]
    with m.app.test_request_context():
        storage = m.project_layout_dir()
    saved = documentassets.load_source(storage, panel["chart_source"])
    bundle = chartbundle.extract_chart(saved.input_svg)
    exported = chartbundle.embed_chart(
        saved.input_svg,
        bundle.source_svg,
        bundle.chart,
        render_profile=bundle.render_profile,
        overrides=bundle.overrides,
        artwork_svg=bundle.source_svg,
        presentation={"frame_mm": [100, 100], "rotation": 90},
    )
    ref = documentassets.freeze_source(
        storage,
        asset["id"],
        exported,
        scene_digest=panel["chart"]["model"]["scene_digest"],
    )
    assert _styles(client, asset, chart_source=ref) is None
