"""An archived composite page is reread with the switches its own layers need."""

from dataclasses import fields
from pathlib import Path

from support.origin_http import import_origin_page, post_origin_copy
from tavotto.engine import originchart, originreplay
from test_chart_native_api import _render, project  # noqa: F401

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
ENGINE = {"tavotto": "t", "matplotlib": "t", "numpy": "t"}
# Introduced together with the importer: a composite layer never had an older reading of these.
# saved_note_positions reaches the layer under its own ids (see test_origin_line_box).
NEVER_IN_A_LAYER = {
    "hidden_grids",
    "decimal_axes",
    "log_tick_axes",
    "native_frame",
    "native_tick_marks",
    "native_tick_styles",
    "native_plot_order",
    "native_band_opacity",
    "native_symbols",
    "saved_note_positions",
}


def _layer_reader(monkeypatch, page_reader, layer):
    seen = []
    monkeypatch.setattr(originchart, "_read_layer", lambda *a, reader, **k: seen.append(reader))
    originchart._read_composite_layer(
        b"", None, ENGINE, page_reader=page_reader, caption_layer=layer
    )
    return seen[0]


def test_every_archived_switch_reaches_the_layers_of_a_composite_page(monkeypatch):
    raw = (FIXTURES / "2Ys_StackColLine.opju").read_bytes()
    chart = originchart.import_page(raw, ENGINE)[1]
    options = originreplay.archive_options(chart, chart["model"])
    defaults = {f.name: f.default for f in fields(originreplay.ReadOptions)}
    switches = {k for k in options if isinstance(defaults.get(k), bool)}
    # Every switch turned away from today's reading, on the page and on layer 1.
    off = {k: not defaults[k] for k in switches}
    per_layer = originreplay._layer_switches([], [], []).keys()
    assert options["layer_standalone"].keys() == {1, 2}
    page_reader = originreplay.ReadOptions(
        **(options | off | {"layer_standalone": {1: {k: off[k] for k in per_layer}}})
    )
    reader = _layer_reader(monkeypatch, page_reader, 1)
    lost = {k for k in switches if getattr(reader, k) != off[k]} - NEVER_IN_A_LAYER
    assert not lost, f"composite layers read today's way despite the archive: {sorted(lost)}"


def test_a_stacked_key_on_one_layer_and_a_side_key_on_another_are_read_apart(monkeypatch):
    def legend(layer, **extra):
        return {"id": f"layer{layer}_legend", "entries": [], **extra}

    embedded = {
        "model": {
            "axes": [{"id": "layer1_axes_0"}, {"id": "layer2_axes_0"}],
            "series": [{"id": f"layer{n}_plot1", "kind": "image", "style": {}} for n in (1, 2)],
        },
        "binding": {
            "legend": [
                legend(1, column_layout="stacked"),
                legend(2, sample_box=list(originreplay.REDUCED_KEY_SAMPLE_BOX)),
            ]
        },
    }
    options = originreplay.archive_options(embedded, embedded["model"])
    page_reader = originreplay.ReadOptions(**options)
    first, second = (_layer_reader(monkeypatch, page_reader, n) for n in (1, 2))
    assert first.native_key_overflow and not second.native_key_overflow
    assert second.native_reduced_keys and not first.native_reduced_keys


def test_an_older_resaved_solid_column_panel_stays_without_rims():
    path = FIXTURES.parent / "resaved/3DConLine.opju"
    raw = path.read_bytes()
    former = originchart.import_page(raw, ENGINE, native_column_rims=False, column_key_edges=True)
    bars = [s for s in former[1]["model"]["series"] if s["kind"] == "bar"]
    assert bars[0]["style"]["edgecolor"] == "none"
    assert all(s["bar_plane"]["key_edge"] for s in bars)


def test_every_reading_switch_is_used_to_verify_a_written_copy(project, monkeypatch):  # noqa: F811
    """A switch left out of the reread of the copy makes an old panel unsaveable."""
    client, _ = project
    raw = (FIXTURES / "Tripartite.opju").read_bytes()
    asset, page = import_origin_page(client, "Tripartite.opju&page=Graph1", raw)
    hot = _render(client, page["chart"], page["overrides"], file=asset)
    offered, rereads = [], []
    build, read = originreplay.archive_options, originchart.import_view

    def spy_options(*args):
        offered.append(build(*args))
        return offered[-1]

    def spy_read(data, *args, **kwargs):
        if data != raw and "layer_standalone" in kwargs:
            rereads.append(set(kwargs))
        return read(data, *args, **kwargs)

    monkeypatch.setattr(originreplay, "archive_options", spy_options)
    monkeypatch.setattr(originchart, "import_view", spy_read)
    edits = [*page["overrides"], {"gid": "axes_0.lines_2", "prop": "color", "value": "#FF0000"}]
    hot = _render(client, page["chart"], edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    switches = set(offered[-1]) - {"saved_sample_notes", "saved_note_positions"}
    assert rereads and all(switches <= seen for seen in rereads)
