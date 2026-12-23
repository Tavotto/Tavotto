"""Save a solid text colour only after previewing the loss of glyph opacity."""

from tavotto.engine import originwrite
from test_chart_native_api import _element, _values, project as _native_project
from test_origin_plot_visibility import IRIS, _open, _save, _view

project = _native_project


def test_white_matte_is_optional_and_reopens_as_real_text(project):
    client, folder = project
    raw = IRIS.read_bytes()
    panel = _open(client, raw, "iris")
    label, note, line = "axes_0.xlabel", "fig.texts_0", "axes_0.lines_5"
    transparent = {
        **panel,
        "patches": [
            *panel["patches"],
            dict(gid=label, prop="alpha", value=0.6),
            dict(gid=note, prop="alpha", value=0.5),
            dict(gid=note, prop="color", value="#2266cc"),
            dict(gid=line, prop="alpha", value=0.4),
        ],
    }
    hot = _view(client, transparent)
    assert _values(_element(hot, label))["alpha"] == 0.6
    exports = {p: p.read_bytes() for p in folder.rglob("*.opju")}
    res = client.post(
        "/api/assets/origin-copy", json={**transparent, "chart_revision": hot["chart_revision"]}
    )
    assert res.status_code == 409 and res.json["code"] == "origin_copy_text_opacity", res.json
    assert exports == {p: p.read_bytes() for p in folder.rglob("*.opju")}
    assert _view(client, transparent)["svg"] == hot["svg"]
    edits = res.json["params"]["patches"]
    assert len(edits) == 4
    assert {(e["gid"], e["prop"]): e["value"] for e in edits} == {
        (label, "alpha"): 1,
        (label, "color"): "#666666",
        (note, "alpha"): 1,
        (note, "color"): "#91b3e6",
    }
    accepted = {**panel, "patches": [*transparent["patches"], *edits]}
    view = _view(client, accepted)
    assert view["svg"] != hot["svg"]
    saved = _save(client, accepted, view)
    restored = _open(client, saved, "solid")
    cold = _view(client, restored)

    # The note's colour is part of the source scene, so changing it also
    # changes the SVG namespace. Compare the actual page and its live fields.
    def pixels(data):
        image = client.post("/api/engine/preview_png", json={**data, "w": 1800})
        assert image.status_code == 200 and image.mimetype == "image/png"
        return image.data

    assert pixels(restored) == pixels(accepted)
    assert cold["manifest"]["size_mm"] == view["manifest"]["size_mm"]
    assert restored["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    for gid, ink in ((label, "#666666"), (note, "#91b3e6")):
        values = _values(_element(cold, gid))
        assert values["text"] == _values(_element(hot, gid))["text"]
        assert values["alpha"] == 1
        assert values["color"] == ink
    assert _values(_element(cold, line))["alpha"] == 0.4
    assert IRIS.read_bytes() == raw


def test_text_preview_never_uses_frame_opacity_or_replaces_a_native_opacity_field():
    gid = "axes_0.ylabel"
    fields = {
        (gid, "color"): ((1, 10), 2, "text_color"),
        (gid, "fontsize"): ((11, 20), None, "text_format"),
    }
    manifest = {
        "elements": [
            dict(
                gid=gid,
                editable=[dict(prop="alpha", value=0.5), dict(prop="color", value="#000000")],
            )
        ]
    }
    assert not originwrite.opaque_text_preview(fields, {}, {(gid, "bbox_alpha"): 0.5}, manifest)
    assert not originwrite.opaque_text_preview(fields, {}, {(gid, "alpha"): 1}, manifest)
    fields[gid, "alpha"] = ((1, 10), 6, "opacity")
    assert not originwrite.opaque_text_preview(fields, {}, {(gid, "alpha"): 0.5}, manifest)
