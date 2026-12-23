"""The same canvas commands must work for Origin, native R captures and Matplotlib."""

import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest

from support.origin_http import read_origin_copy
from tavotto import app, security
from tavotto.engine import nativesession, pool, preflight
from test_chart_native_api import project as _native_project
from test_native_ggplot_capture import _rscript_with_capture_packages

project = _native_project


@contextmanager
def _sources(project, monkeypatch, name):
    rscript = _rscript_with_capture_packages()
    client, root = project
    monkeypatch.setitem(app.app.config, "TAVOTTO_DESKTOP_MODE", True)
    auth = security.SessionState("shared-source-test")
    monkeypatch.setitem(app.app.config, security.STATE_KEY, auth)
    client.set_cookie(security.COOKIE_NAME, auth.redeem("shared-source-test"))

    def post(route, **body):
        response = client.post(route, json=body)
        assert 200 <= response.status_code < 300, response.get_json()
        return response.get_json()

    def import_origin(raw):
        response = client.post(
            "/api/assets/import", query_string={"name": name + ".opju"}, data=raw
        )
        assert response.status_code == 201, response.get_json()
        result = response.get_json()
        return result["id"], result["imported_chart"]

    nativesession.REGISTRY.reopen()
    sessions = []

    def capture(script):
        launch = post(
            "/api/native/ggplot2", script=script, object="p", frame_pt=[680, 476], rscript=rscript
        )
        sid = launch["session"]["session_id"]
        session = nativesession.REGISTRY.get(sid)
        sessions.append(session)
        assert session.wait_for_state({nativesession.BARRIER}, timeout=120) == nativesession.BARRIER
        return post(f"/api/native/sessions/{sid}/build")["descriptors"][0]["asset_id"]

    try:
        yield root, post, import_origin, capture
    finally:
        for session in sessions:
            session.cancel_owned()


def test_iris_origin_and_ggplot_share_canvas_edits_and_legend_sources(project, monkeypatch):
    with _sources(project, monkeypatch, "iris") as (root, post, import_origin, capture):

        def shown(element, prop):
            field = next(f for f in element["editable"] if f["prop"] == prop)
            if prop == "marker":
                return field["marker_current"]["name"]
            if prop in ("color", "facecolor"):
                return field["value"].lower()
            return field["value"]

        source = Path(__file__).parent / "fixtures/origin/iris.opju"
        file, origin = import_origin(source.read_bytes())
        model = origin["chart"]["model"]
        # Use the exact observations and stored SciPy samples from the source file in
        # the R reference. Each adapter assigns its own IDs to these semantic objects.
        (root / "worksheet.json").write_text(
            json.dumps(model["dataset"]["columns"]), encoding="utf-8"
        )
        (root / "iris.R").write_text(
            """library(ggplot2)
w <- jsonlite::read_json("worksheet.json", simplifyVector = TRUE)
observations <- data.frame(x=c(w$Book2_A, w$Book2_C, w$Book2_E),
                           y=c(w$Book2_B, w$Book2_D, w$Book2_F),
                           species=rep(c("Setosa", "Versicolor", "Virginica"), each=50))
fit <- data.frame(x=w$Book2_G, y=w$Book2_H, low=w$Book2_I, high=w$Book2_J)
p <- ggplot(observations, aes(x, y)) +
  geom_ribbon(aes(x=x, ymin=low, ymax=high), data=fit, inherit.aes=FALSE,
              fill="#BBBB99", alpha=.4) +
  geom_point(aes(colour=species)) + geom_line(data=fit, colour="#3F3F3F") +
  labs(x="Sepal length (cm)", y="Petal length (cm)") + theme_classic() +
  guides(x=guide_axis(minor.ticks=TRUE), y=guide_axis(minor.ticks=TRUE))
""",
            encoding="utf-8",
        )
        r_file = capture("iris.R")
        baseline = post("/api/engine/render", id=r_file, patches=[])
        r_elements = {e["gid"]: e for e in baseline["manifest"]["elements"]}
        origin_base = post(
            "/api/engine/render", id=file, chart=origin["chart"], patches=origin["overrides"]
        )

        def species(scene):
            elements = {e["gid"]: e for e in scene["manifest"]["elements"]}
            groups = {}
            for entry in elements.values():
                key = entry.get("legend_entry")
                caption = preflight.legend_entry_text(entry)
                if not key or caption not in {"Setosa", "Versicolor", "Virginica"}:
                    continue
                assert elements[entry["parent_gid"]]["role"] == "legend"
                assert key["binding_default"] == "follow_source"
                groups[caption] = (entry, elements[key["source_gid"]])
            assert len(groups) == 3
            assert len({series["gid"] for entry, series in groups.values()}) == 3
            return groups

        origin_groups, r_groups = species(origin_base), species(baseline)
        origin_key, origin_points = origin_groups["Setosa"]
        r_key, r_points = r_groups["Setosa"]
        edits = [
            ("axes_0.lines_5", "layer.3.line", "color", "#a82354"),
            ("axes_0.lines_5", "layer.3.line", "linewidth", 4),
            ("axes_0.lines_5", "layer.3.line", "alpha", 0.4),
            ("axes_0.fill_0", "layer.1.ribbon", "facecolor", "#007788"),
            ("axes_0.fill_0", "layer.1.ribbon", "alpha", 0.6),
            ("axes_0.xlabel", "axis.x.bottom.title", "text", "Sepal length (edited)"),
            ("axes_0.xticks", "axis.x.bottom.ticks", "rotation", 45),
            ("axes_0.xticks", "axis.x.bottom.ticks", "weight", "bold"),
            ("axes_0.xticks", "axis.x.bottom.ticks", "format", "%.2f"),
            ("axes_0.xticks", "axis.x.bottom.ticks", "major_mode", "step"),
            ("axes_0.xticks", "axis.x.bottom.ticks", "major_step", 1),
            ("axes_0.xticks", "axis.x.bottom.ticks", "minor_visible", True),
            ("axes_0.xticks", "axis.x.bottom.ticks", "minor_mode", "step"),
            ("axes_0.xticks", "axis.x.bottom.ticks", "minor_step", 0.2),
            ("axes_0.xticks", "axis.x.bottom.ticks", "fontsize", 18),
            ("axes_0.xticks", "axis.x.bottom.ticks", "length", 8.1),
            ("axes_0.xticks", "axis.x.bottom.ticks", "width", 1.8),
            ("axes_0.xticks", "axis.x.bottom.ticks", "minor_length", 3.2),
            ("axes_0.xticks", "axis.x.bottom.ticks", "minor_width", 1.2),
            ("axes_0.xticks", "axis.x.bottom.ticks", "direction", "in"),
            ("axes_0.yticks", "axis.y.left.ticks", "length", 7.7),
            ("axes_0.yticks", "axis.y.left.ticks", "width", 2.4),
            (origin_key["gid"], r_key["gid"], "color", "#184864"),
            (origin_points["gid"], r_points["gid"], "marker", "D"),
            (origin_points["gid"], r_points["gid"], "alpha", 0.8),
        ]
        r_patches = [
            dict(gid=gid, prop=prop, value=value, identity=r_elements[gid]["identity"])
            for _, gid, prop, value in edits
        ]
        origin_edits = [dict(gid=gid, prop=prop, value=value) for gid, _, prop, value in edits]
        origin_patches = [*origin["overrides"], *origin_edits]
        r_hot = post("/api/engine/render", id=r_file, patches=r_patches)
        hot = post("/api/engine/render", id=file, chart=origin["chart"], patches=origin_patches)
        saved = post(
            "/api/assets/origin-copy",
            id=file,
            chart=origin["chart"],
            origin_source=origin["origin_source"],
            patches=origin_patches,
            chart_revision=hot["chart_revision"],
        )
        reopened_file, cold = import_origin(read_origin_copy(saved))
        origin_cold = post(
            "/api/engine/render", id=reopened_file, chart=cold["chart"], patches=cold["overrides"]
        )
        export = post(
            "/api/export",
            filename="Iris-shared",
            scope="original",
            formats=[],
            include_edited_script=True,
            original=dict(figure_id=r_file, overrides=r_patches),
        )
        output = export["outputs"][0]
        assert output["script_report"] == {"written": len(edits), "skipped": []}
        (root / "edited.R").write_bytes((Path(export["export_dir"]) / output["name"]).read_bytes())
        r_cold = post("/api/engine/render", id=capture("edited.R"), patches=[])
        for scene, commands, original_groups in (
            (r_hot, r_patches, r_groups),
            (r_cold, r_patches, r_groups),
            (hot, origin_edits, origin_groups),
            (origin_cold, origin_edits, origin_groups),
        ):
            assert not scene.get("warnings")
            for name, (key, series) in species(scene).items():
                original_key, original_series = original_groups[name]
                assert (key["gid"], series["gid"]) == (original_key["gid"], original_series["gid"])
                if name != "Setosa":
                    assert shown(key, "color") == shown(original_key, "color")
                    assert shown(series, "marker") == shown(original_series, "marker")
            elements = {e["gid"]: e for e in scene["manifest"]["elements"]}
            # R retains the resolved minor marks. Origin automatically
            # subdivides the 77 native steps of the edited major arm.
            if original_groups is r_groups:
                gid = "axis.y.left.ticks"
                for prop in ("minor_length", "minor_width"):
                    assert shown(elements[gid], prop) == shown(r_elements[gid], prop)
            else:
                assert shown(elements["axes_0.yticks"], "minor_length") == 3.8
            for cmd in commands:
                assert shown(elements[cmd["gid"]], cmd["prop"]) == cmd["value"], cmd


def test_grouped_lines_share_visibility_and_width_across_native_sources(project, monkeypatch):
    with _sources(project, monkeypatch, "fmri") as (root, post, import_origin, capture):
        source = Path(__file__).parent / "fixtures/origin/fmri.opju"
        file, origin = import_origin(source.read_bytes())
        columns = origin["chart"]["model"]["dataset"]["columns"]
        (root / "values.json").write_text(json.dumps(columns), encoding="utf-8")
        (root / "fmri.R").write_text(
            """library(ggplot2)
w <- jsonlite::read_json("values.json", simplifyVector = TRUE)
d <- data.frame(x=rep(w$Book2_A,2), y=c(w$Book2_B,w$Book2_F),
                condition=rep(c("Stimulus", "Cue"), each=length(w$Book2_A)))
p <- ggplot(d, aes(x,y,colour=condition)) + geom_line() + theme_classic()
""",
            encoding="utf-8",
        )
        _matplotlib_reference(root)
        app.open_project(str(root))

        def render(asset, changes=(), chart=None):
            options = {"chart": chart["chart"]} if chart else {}
            patches = [*chart["overrides"], *changes] if chart else changes
            view = post("/api/engine/render", id=asset, patches=patches, **options)
            assert not view.get("warnings")
            return view

        def lines(view):
            return {e["gid"]: e for e in view["manifest"]["elements"] if e["role"] == "line"}

        def style(view, gid):
            return {
                f["prop"]: f["value"]
                for f in lines(view)[gid]["editable"]
                if f["prop"] in ("visible", "linewidth")
            }

        def export(asset, patches, output):
            result = post(
                "/api/export",
                filename=Path(output).stem,
                scope="original",
                formats=[],
                include_edited_script=True,
                original=dict(figure_id=asset, overrides=patches),
            )
            (report,) = result["outputs"]
            assert report["script_report"] == {"written": len(patches), "skipped": []}
            (root / output).write_bytes((Path(result["export_dir"]) / report["name"]).read_bytes())

        edits = {"visible": False, "linewidth": 3.6}
        r = capture("fmri.R")
        for asset, gid, peer in (
            (file, "axes_0.lines_2", "axes_0.lines_5"),
            (r, "layer.1.line.group.2", "layer.1.line.group.1"),
            ("Fmri.pdf", "axes_0.lines_0", "axes_0.lines_1"),
        ):
            panel = origin if asset == file else None
            initial = render(asset, chart=panel)
            target = lines(initial)[gid]
            assert "Stimulus" in target["label"] and "Cue" in lines(initial)[peer]["label"]
            assert (
                style(initial, gid)["visible"]
                and style(initial, gid)["linewidth"] != edits["linewidth"]
            )
            identity = {"identity": target["identity"]} if asset == r else {}
            patches = [dict(gid=gid, prop=k, value=v, **identity) for k, v in edits.items()]
            hot = render(asset, patches, panel)
            assert style(hot, gid) == edits and style(hot, peer) == style(initial, peer)
            if panel:
                saved = post(
                    "/api/assets/origin-copy",
                    id=file,
                    chart=origin["chart"],
                    origin_source=origin["origin_source"],
                    patches=[*origin["overrides"], *patches],
                    chart_revision=hot["chart_revision"],
                )
                copied, chart = import_origin(read_origin_copy(saved))
                assert chart["chart"]["model"]["dataset"]["columns"] == columns
                cold = render(copied, chart=chart)
            elif asset == r:
                export(asset, patches, "edited.R")
                copied = capture("edited.R")
                chart = None
                cold = render(copied)
                assert "layer.1.line" in lines(cold)
                identity = {"identity": lines(cold)[gid]["identity"]}
            else:
                export(asset, patches, "edited.py")
                assert _run_matplotlib(root, "edited.py") == [
                    [False, 3.6],
                    [True, style(initial, peer)["linewidth"]],
                ]
                continue
            assert lines(cold).keys() == lines(initial).keys()
            assert style(cold, gid) == edits and style(cold, peer) == style(initial, peer)
            again = [dict(gid=gid, prop="visible", value=True, **identity)]
            shown = render(copied, again, chart)
            assert style(shown, gid) == {**edits, "visible": True}
            assert style(shown, peer) == style(initial, peer)
            if asset == r:
                # The single-panel layer's default pen remains editable after
                # saving a narrower category edit. Its guide must replay too.
                parent = "layer.1.line"
                change = [
                    dict(
                        gid=parent,
                        prop="linewidth",
                        value=2.7,
                        identity=lines(cold)[parent]["identity"],
                    )
                ]
                preview = render(copied, change)
                export(copied, change, "layer.R")
                replay = render(capture("layer.R"))
                for view in (preview, replay):
                    assert style(view, gid) == edits
                    assert style(view, peer)["linewidth"] == pytest.approx(2.7)
                    assert style(view, parent)["linewidth"] == pytest.approx(2.7)


def _run_matplotlib(root, script):
    result = subprocess.run(
        [pool.find_worker_python(), script],
        cwd=root,
        check=True,
        capture_output=True,
        env={**os.environ, "MPLBACKEND": "Agg"},
        timeout=60,
    )
    return json.loads(result.stdout)


def _matplotlib_reference(root):
    (root / "fmri.py").write_text(
        """import matplotlib.pyplot as plt
import json
from pathlib import Path

def main():
    w = json.loads(Path(__file__).with_name("values.json").read_text())
    fig, ax = plt.subplots()
    ax.plot(w["Book2_A"], w["Book2_B"], label="Stimulus")
    ax.plot(w["Book2_A"], w["Book2_F"], label="Cue")
    ax.legend()
    fig.savefig("Fmri.pdf")
    return ax

if __name__ == "__main__":
    print(json.dumps([[a.get_visible(), a.get_linewidth()] for a in main().lines]))
""",
        encoding="utf-8",
    )
    registry = dict(
        version=1, scripts={"fmri.py": dict(entry="main", cost="light", notes="", stems=["Fmri"])}
    )
    (root / "tavotto_registry.json").write_text(json.dumps(registry), encoding="utf-8")
    _run_matplotlib(root, "fmri.py")
