"""Origin HTTP tests for project imports, page selection and source preservation."""

from __future__ import annotations

from pathlib import Path

import pytest

from support.origin_http import (
    import_origin_page,
)
from tavotto import app as m, chartbundle
from tavotto.engine import (
    chartprofile,
    opju,
)
from test_chart_native_api import (
    _element,
    _png,
    _render,
    _values,
    project as _native_project,
)

project = _native_project


def test_origin_iris_upload_edit_and_reopen(project):
    client, root = project
    origin = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    uploaded = client.post(
        "/api/assets/import?name=iris.opju", data=origin, content_type="application/octet-stream"
    )
    assert uploaded.status_code == 201, uploaded.get_json()
    asset = uploaded.get_json()
    assert asset["id"] == "iris.svg"
    chart = asset["imported_chart"]["chart"]
    edits = asset["imported_chart"]["overrides"]
    model = chart["model"]
    (ax,) = model["axes"]
    assert ax["rect"] == pytest.approx([1149 * 0.12, 570 * 0.12, 4389 * 0.12, 3533 * 0.12])
    assert ax["xlim"] == [4.2, 8.05] and ax["ylim"] == [0.6, 8.1]
    assert [s["kind"] for s in model["series"]] == [
        "scatter",
        "scatter",
        "scatter",
        "band",
        "line",
        "line",
        "line",
    ]
    columns = model["dataset"]["columns"]
    assert [len(columns[s["x"]]) for s in model["series"]] == [50, 50, 50, 100, 100, 100, 100]
    assert [i["series"] for i in chart["binding"]["legend"][0]["entries"]] == [
        "plot1",
        "plot2",
        "plot3",
        "plot6",
    ]
    bundle = chartbundle.extract_chart((root / asset["id"]).read_bytes())
    assert bundle.chart == chart and bundle.overrides == edits
    initial = _render(client, chart, edits, file=asset["id"])
    band = "axes_0.fill_0"
    changed = [
        *edits,
        {"gid": band, "prop": "facecolor", "value": "#007788"},
        {"gid": "axes_0", "prop": "xlim", "value": [4, 9]},
        {"gid": "axes_0.lines_5", "prop": "linewidth", "value": 5.6},
        {"gid": "fig.texts_0", "prop": "text", "value": "Pearson r (edited)"},
        {"gid": "axes_0.legend.texts_3", "prop": "text", "value": "Edited fit"},
    ]
    rendered = _render(client, chart, changed, file=asset["id"])
    assert _element(rendered, band)["geometry"] != _element(initial, band)["geometry"]
    assert "#007788" in rendered["svg"] and "stroke-width: 5.6" in rendered["svg"]
    assert _values(_element(rendered, "fig.texts_0"))["text"] == "Pearson r (edited)"
    assert "Edited fit" in rendered["svg"]
    exported = client.post(
        "/api/export",
        json={
            "scope": "original",
            "filename": "Edited Iris",
            "formats": ["svg"],
            "original": {
                "figure_id": asset["id"],
                "source_kind": "vector",
                "w_mm": 6432 * 25.4 / 600,
                "h_mm": 4923 * 25.4 / 600,
                "chart": chart,
                "chart_render_profile": chartprofile.NATIVE_PROFILE,
                "overrides": changed,
            },
        },
    )
    result = exported.get_json()
    assert exported.status_code == 200 and result["outputs"][0]["status"] == "done", result
    data = (Path(result["export_dir"]) / result["outputs"][0]["name"]).read_bytes()
    reopened = client.post(
        "/api/assets/import?name=edited.svg", data=data, content_type="application/octet-stream"
    )
    assert reopened.status_code == 201, reopened.get_json()
    restored_panel = reopened.get_json()["imported_chart"]
    assert restored_panel["chart"] == chart and restored_panel["overrides"] == changed
    path = root / reopened.get_json()["id"]
    restored = chartbundle.extract_chart(path.read_bytes())
    assert restored.chart == chart and restored.overrides == changed
    after = _render(client, restored.chart, restored.overrides, file=path.name)
    assert after["svg"] == rendered["svg"] and after["manifest"] == rendered["manifest"]


@pytest.mark.parametrize(
    ("fixture", "legend_count", "passes"), [("originlab/XXXYPlanels", 3, 1), ("iris", 1, 2)]
)
def test_only_legends_needing_text_metrics_trigger_a_measurement_render(
    project, monkeypatch, fixture, legend_count, passes
):
    client, _ = project
    render = m._chart_scaffold_via_worker
    requests = []

    def track(*args, **kwargs):
        requests.append(kwargs.get("legend"))
        output = render(*args, **kwargs)
        assert "series_points" not in output["facts"]
        return output

    monkeypatch.setattr(m, "_chart_scaffold_via_worker", track)
    raw = (Path(__file__).parent / "fixtures/origin" / f"{fixture}.opju").read_bytes()
    _, page = import_origin_page(client, "Legends.opju", raw)
    legends = page["chart"]["binding"]["legend"]
    assert len(legends) == legend_count
    assert requests[-1] == legends
    assert len(requests) == passes
    if passes == 2:
        assert requests[0] == [dict(legend, follow_visibility=False) for legend in legends]


def test_native_iris_candidate_replays_the_hot_axis_edit(project):
    """A fresh OPJU import must draw the same pixels and objects as the hot edit."""
    from tests.support.origin_axis_reference import iris_axis_copy

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    candidate = iris_axis_copy(raw)
    assert raw != candidate

    def draw(name, project_bytes, patches):
        upload = client.post(
            "/api/assets/import",
            query_string={"name": name},
            data=project_bytes,
            content_type="application/octet-stream",
        )
        assert upload.status_code == 201, upload.get_json()
        asset = upload.get_json()
        panel = asset["imported_chart"]
        edits = panel["overrides"] + patches
        frame = _render(client, panel["chart"], edits, file=asset["id"])
        _, pixels = _png(client, panel["chart"], edits, file=asset["id"], expected_size=None)
        return frame, pixels

    hot, a = draw("original.opju", raw, [{"gid": "axes_0", "prop": "xlim", "value": [4, 9]}])
    cold, b = draw("copy.opju", candidate, [])

    def geometry(frame):
        return [(e["gid"], e.get("bbox"), e.get("geometry")) for e in frame["manifest"]["elements"]]

    assert geometry(hot) == geometry(cold)
    assert _values(_element(cold, "axes_0"))["xlim"] == [4, 9]

    assert a.size == b.size and a.tobytes() == b.tobytes()


def test_origin_page_picker_can_run_before_the_chart_interpreter_starts(project, monkeypatch):

    client, root = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    at, _, _ = next(w for w in opju._windows(raw) if w[2] == "Graph1")
    two_pages = raw + raw[at:].replace(b"Graph1", b"Graph2", 1)
    monkeypatch.setattr(
        m, "_chart_engine_identity", lambda: pytest.fail("worker started during page choice")
    )
    resp = client.post("/api/assets/import?name=Two.opju", data=two_pages)
    assert resp.status_code == 422
    assert resp.get_json()["code"] == "origin_page_required"
    assert resp.get_json()["params"] == {"pages": ["Graph1", "Graph2"]}
    assert not (root / "Two.svg").exists()
