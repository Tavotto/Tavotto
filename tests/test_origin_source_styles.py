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


def _refused_save(client, asset: dict, patches: list) -> dict:
    from test_chart_native_api import _render
    from test_origin_project_http import post_origin_copy

    panel = asset["imported_chart"]
    hot = _render(client, panel["chart"], patches, file=asset["id"])
    reply = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert reply.status_code == 409, reply.get_json()
    return reply.get_json()


def test_a_value_derived_from_an_edit_is_not_listed_as_the_projects_own(project):  # noqa: F811
    client, _root = project
    asset = _import(client, "iris.opju", (ORIGIN / "iris.opju").read_bytes())
    edit = dict(gid="axes_0.legend", prop="fontsize", value=13.7)
    refused = _refused_save(client, asset, [*asset["imported_chart"]["overrides"], edit])
    assert refused["code"] == "origin_copy_legend_size"
    assert refused["params"]["patches"] and "original" not in refused["params"]


def test_values_an_older_panel_lacks_are_listed_as_the_projects_own(project, monkeypatch):  # noqa: F811
    from tavotto import app as m
    from tavotto.engine import originchart, origintext, originwrite
    from test_origin_curves_http import _line_drawing, _with_drawings

    client, _root = project
    raw = _with_drawings(_line_drawing(2, [7, 5], [0, 215], tip=(2500, 5000)))
    (_, _, (layer,), end), *_ = originchart.select_page(raw, None)
    locations: dict = {}
    label = originchart._texts(raw, layer, end, locations, {})["Legend"][0].encode()
    a, z = locations["Legend"][0]
    caption = label.replace(rb"\l(1) %(1)", rb"\l(1)  \g(\(a176))")
    body = originwrite._rewrite_text(raw[a:z], {(0, len(label)): caption})
    raw = originwrite._assemble(raw, {(a, z): body})
    with monkeypatch.context() as old:
        read = m._origin_render
        old.setattr(
            m, "_origin_render", lambda *a, **kw: read(*a, **kw, saved_segments={"axis": 0})
        )
        old.setattr(origintext, "inline_caption", lambda *_: None)
        asset = _import(client, "archive.opju", raw)
    color = dict(gid="axes_0.lines_0", prop="color", value="#7D29AB")
    refused = _refused_save(client, asset, [*asset["imported_chart"]["overrides"], color])
    params = refused["params"]
    listed = {(p["gid"], p["prop"]) for p in params["original"]}
    assert ("axes_0.legend", "handletextpad") in listed
    assert (color["gid"], color["prop"]) not in listed
