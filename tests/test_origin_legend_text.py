"""Origin legends keep the common editor's entry identities through native saves."""

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from support.originbins import manual_bins
from tavotto.engine import originchart, originlegend
from test_chart_native_api import _element, _values, project as _native_project
from test_origin_chart import ENGINE
from test_origin_plot_visibility import IRIS, _open, _save, _view

project = _native_project
LEGEND = "axes_0.legend"


def _change(client, panel, *edits):
    patched = {
        **panel,
        "patches": [
            *panel["patches"],
            *(
                dict(
                    gid=LEGEND + (f".texts_{index}" if index is not None else ""),
                    prop=prop,
                    value=value,
                )
                for index, prop, value in edits
            ),
        ],
    }
    view = _view(client, patched)
    assert not view.get("warnings")
    saved = _save(client, patched, view)
    restored = _open(client, saved, "copy")
    cold = _view(client, restored)
    assert cold["svg"] == view["svg"]
    assert cold["manifest"]["size_mm"] == view["manifest"]["size_mm"]
    assert restored["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    return restored, cold, saved


def test_archive_upgrades_literal_samples_without_retargeting_other_notes(project, monkeypatch):
    client, _ = project
    raw = (IRIS.parent / "originlab" / "Tripartite.opju").read_bytes().replace(b"Legend", b"Text23")

    def literal_notes(texts, count, *, paired):
        assert not paired
        return None

    with monkeypatch.context() as legacy:
        legacy.setattr(originlegend, "find_key", literal_notes)
        old = _open(client, raw, "legacy", "Graph1")
    assert not old["chart"]["binding"].get("legend")
    # The legend was stored as a free note between other labels.
    notes = old["chart"]["model"]["texts"]
    sample = next(i for i, t in enumerate(notes) if t["text"].startswith(r"\l("))
    label = next(i for i, t in enumerate(notes) if t["text"] == "1 g")
    assert label < sample < len(notes) - 1
    old["patches"].extend(
        [
            dict(gid="axes_0.lines_0", prop="color", value="#72718A"),
            dict(gid=f"fig.texts_{label}", prop="color", value="#ad005f"),
        ]
    )

    def save(panel):
        return post_origin_copy(
            client,
            panel["id"],
            panel,
            chart=panel["chart"],
            patches=panel["patches"],
            render=_view(client, panel),
        )

    # A user position on the old note cannot silently attach to another note.
    moved = dict(gid=f"fig.texts_{sample}", prop="pos_frac", value=[0.25, 0.65])
    noted = save({**old, "patches": [*old["patches"], moved]})
    assert noted.status_code == 201, noted.get_json()
    assert (moved["gid"], "pos_frac") in {
        (e["gid"], e["prop"]) for e in noted.get_json()["not_saved"]
    }
    reply = save(old)
    assert reply.status_code == 409 and reply.get_json()["code"] == "origin_copy_annotation_layout"
    upgrade = reply.get_json()["params"]
    assert upgrade["chart"]["binding"]["legend"]
    released = {
        (p["gid"], p["prop"]) for p in old["patches"] if p["gid"] in upgrade["reset_annotations"]
    }
    assert released <= {(p["gid"], p["prop"]) for p in upgrade["original"]}
    preview = {
        **old,
        "chart": upgrade["chart"],
        "chart_source": upgrade["source"],
        "patches": [p for p in old["patches"] if p["gid"] not in upgrade["reset_annotations"]]
        + upgrade["patches"],
    }
    hot = client.post("/api/engine/render", json={**preview, "inline_svg": True})
    assert hot.status_code == 200, hot.get_json()
    assert _values(_element(hot.get_json(), "axes_0.lines_0"))["color"].lower() == "#72718a"
    saved = client.post(
        "/api/assets/origin-copy",
        json={**preview, "chart_revision": hot.get_json()["chart_revision"]},
    )
    assert saved.status_code == 201, saved.get_json()
    fresh = _open(client, read_origin_copy(saved.get_json()), "copy", "Graph1")
    cold = _view(client, fresh)
    for view in (hot.get_json(), cold):
        assert _values(_element(view, f"fig.texts_{label}"))["color"].lower() == "#ad005f"

    def pixels(body):
        image = client.post("/api/engine/preview_png", json={**body, "w": 1200})
        assert image.status_code == 200 and image.mimetype == "image/png"
        return image.data

    assert pixels(fresh) == pixels(preview)


def test_decode_legend_caption_refreshes_only_the_inherited_gap():
    old = dict(gid=LEGEND, prop="handletextpad", value=0.0)
    measured = {**old, "value": 0.038}
    text = dict(gid=LEGEND + ".texts_0", prop="text", value=" 90°")
    other = {**old, "gid": "axes_1.legend"}
    fresh = [text, measured, {**other, "value": 0.2}]
    update = originchart.legend_layout_upgrade
    assert update([old, other], [text, old, other], fresh) == [measured]
    for value in (0.038, 0.5):
        assert update([old, other], [text, {**old, "value": value}, other], fresh) == []


def test_unframed_legend_resizes_on_the_same_lower_edge_each_time(project):
    client, _ = project
    panel = _open(client, IRIS.read_bytes(), "iris")

    def lower_edge(view):
        x, top, _, height = _element(view, LEGEND)["bbox"]
        return x, top + height

    anchor = lower_edge(_view(client, panel))
    for size in (16, 27, 24):
        panel, cold, _ = _change(client, panel, (None, "fontsize", size))
        assert lower_edge(cold) == pytest.approx(anchor, abs=1e-10)
        assert _values(_element(cold, LEGEND))["fontsize"] == size


@pytest.mark.parametrize("file", ["iris", "originlab/ScaSmoLines"])
def test_caption_styles_wrap_one_entry_and_keep_the_inner_worksheet_link(project, file):
    client, _ = project
    raw = (IRIS.parent / (file + ".opju")).read_bytes()
    panel = _open(client, raw, "original")
    initial = _view(client, panel)

    def values(view, index):
        return _values(_element(view, f"{LEGEND}.texts_{index}"))

    def binding(data):
        fields = {}
        originchart.import_page(data, ENGINE, fields=fields)
        return fields[f"{LEGEND}.texts_0", "text"][2]

    link = binding(raw)
    assert link == ("text" if file == "iris" else "linked_text")
    panel, cold, saved = _change(
        client, panel, (0, "weight", "bold"), (0, "color", "#17466C"), (0, "style", "italic")
    )
    assert binding(saved) == link
    assert values(cold, 0)["text"] == values(initial, 0)["text"]
    assert values(cold, 0)["weight"] == "bold" and values(cold, 0)["style"] == "italic"
    assert values(cold, 0)["color"].lower() == "#17466c"
    assert values(cold, 1) == values(initial, 1)
    panel, edited, saved = _change(
        client,
        panel,
        (0, "style", "normal"),
        (0, "text", "Café (A)"),
        (0, "color", "#0044FF"),
        (1, "weight", "bold"),
    )
    assert binding(saved) == "text"
    assert values(edited, 0)["text"] == "Café (A)"
    assert values(edited, 0)["color"].lower() == "#0044ff"
    assert values(edited, 0)["weight"] == "bold" and values(edited, 0)["style"] == "normal"
    assert values(edited, 1)["text"] == values(initial, 1)["text"]
    assert values(edited, 1)["weight"] == "bold"
    assert values(edited, 2) == values(initial, 2)


@pytest.mark.parametrize("name", ["iris", "fmri", "penguins_density"])
def test_free_legend_can_be_framed_recoloured_and_cleared(project, name):
    client, _ = project
    source = IRIS.with_name(name + ".opju")
    raw = source.read_bytes()
    panel = _open(client, raw, name)
    before = _view(client, panel)
    panel, on, saved = _change(client, panel, (None, "frameon", True))
    assert on["svg"] != before["svg"]
    assert _values(_element(on, LEGEND))["frameon"]
    assert _element(on, LEGEND)["bbox"][2] > _element(before, LEGEND)["bbox"][2]
    panel, colour, saved = _change(
        client,
        panel,
        (None, "facecolor", "#FCEAD3"),
        (None, "frame_linewidth", 3),
        (None, "edgecolor", "#BD3800"),
    )
    fields = {}
    originchart.import_page(saved, ENGINE, fields=fields)
    span = fields[LEGEND, "frameon"][0]
    brush = originchart._title_style(saved, span)
    assert brush[26:30].hex() == "fcead301"
    assert brush[40:46].hex() == "dc05bd380001"
    assert colour["svg"] not in (on["svg"], before["svg"])
    # Hiding customised paints must never silently discard them. The
    # normal preview action can commit just the three reversible edits.
    hidden = {
        **panel,
        "patches": [*panel["patches"], dict(gid=LEGEND, prop="frameon", value=False)],
    }
    view = _view(client, hidden)
    exports = {p: p.read_bytes() for p in project[1].rglob("*.opju")}
    response = client.post(
        "/api/assets/origin-copy", json={**hidden, "chart_revision": view["chart_revision"]}
    )
    assert response.status_code == 409 and response.json["code"] == "origin_copy_legend_frame"
    assert exports == {p: p.read_bytes() for p in project[1].rglob("*.opju")}
    reset = response.json["params"]["patches"]
    assert {p["prop"]: p["value"] for p in reset} == {
        "frame_linewidth": 1,
        "facecolor": "#FFFFFF",
        "edgecolor": "#333333",
    }
    assert {p["gid"] for p in reset} == {LEGEND}
    panel, off, saved = _change(client, hidden, *((None, p["prop"], p["value"]) for p in reset))
    assert off["svg"] == before["svg"]
    assert not _values(_element(off, LEGEND))["frameon"]
    assert source.read_bytes() == raw


@pytest.mark.parametrize("name", ["ColumnLine", "gStackedCol"])
def test_named_legend_corner_is_saved_where_it_is_drawn(project, name):
    client, _ = project
    panel = _open(client, (IRIS.parent / "originlab" / f"{name}.opju").read_bytes(), name)
    before = _view(client, panel)
    # The inspector drops the dragged point when a named corner is chosen.
    panel = {
        **panel,
        "patches": [p for p in panel["patches"] if (p["gid"], p["prop"]) != (LEGEND, "loc_frac")],
    }
    patched = {
        **panel,
        "patches": [*panel["patches"], dict(gid=LEGEND, prop="loc", value="lower left")],
    }
    view = _view(client, patched)
    moved = _element(view, LEGEND)["bbox"]
    assert moved != pytest.approx(_element(before, LEGEND)["bbox"], abs=1e-3)
    restored = _open(client, _save(client, patched, view), "copy")
    assert _element(_view(client, restored), LEGEND)["bbox"] == pytest.approx(moved, abs=1e-9)


def _sample(name):
    if name == "CornerHist":  # Its automatic bins are refused; these are set by hand.
        return manual_bins(name)
    return (IRIS.parent / "originlab" / f"{name}.opju").read_bytes()


@pytest.mark.parametrize("name", ["gStackedCol", "gLineSymbol", "gradbars", "CornerHist"])
def test_legend_frame_without_a_column_table_can_be_hidden(project, name):
    client, _ = project
    panel = _open(client, _sample(name), name)
    assert _values(_element(_view(client, panel), LEGEND))["frameon"]
    hidden = {
        **panel,
        "patches": [*panel["patches"], dict(gid=LEGEND, prop="frameon", value=False)],
    }
    view = _view(client, hidden)
    response = client.post(
        "/api/assets/origin-copy", json={**hidden, "chart_revision": view["chart_revision"]}
    )
    if response.status_code == 409:
        # Paints of a hidden frame are reset through the ordinary proposal.
        assert response.json["code"] == "origin_copy_legend_frame"
        hidden = {**hidden, "patches": [*hidden["patches"], *response.json["params"]["patches"]]}
    _, cold, _ = _change(client, {**hidden, "patches": hidden["patches"]})
    assert not _values(_element(cold, LEGEND))["frameon"]


@pytest.mark.parametrize("hide_first", [False, True])
def test_scaled_legend_keeps_the_frame_width_chosen_on_the_page(project, hide_first):
    # This legend is drawn at 0.83 of its nominal size, its pen included.
    client, _ = project
    panel = _open(client, (IRIS.parent / "originlab" / "gStackedCol.opju").read_bytes(), "stacked")

    def change(panel, **edits):
        patches = [dict(gid=LEGEND, prop=prop, value=value) for prop, value in edits.items()]
        panel = {**panel, "patches": [*panel["patches"], *patches]}
        for _ in range(3):
            view = _view(client, panel)
            response = client.post(
                "/api/assets/origin-copy", json={**panel, "chart_revision": view["chart_revision"]}
            )
            if response.status_code != 409:
                break
            offered = response.json["params"]["patches"]
            assert {p["prop"] for p in offered} <= {"frame_linewidth", "facecolor", "edgecolor"}
            panel = {**panel, "patches": [*panel["patches"], *offered]}
        assert response.status_code == 201, response.get_json()
        restored = _open(client, read_origin_copy(response.get_json()), "copy")
        cold = _view(client, restored)
        assert cold["svg"] == view["svg"]
        return restored, _values(_element(cold, LEGEND))

    if hide_first:
        panel, values = change(panel, frameon=False)
        assert not values["frameon"]
        # The default pen shown with a reopened frame goes through the scale too.
        _, values = change(panel, frameon=True)
        assert values["frame_linewidth"] == pytest.approx(1, abs=2e-3)
    _, values = change(panel, frameon=True, edgecolor="#336699", frame_linewidth=2)
    assert values["frameon"] and values["frame_linewidth"] == pytest.approx(2, abs=2e-3)


@pytest.mark.parametrize("name", ["gStackedCol", "gLineSymbol", "gradbars", "CornerHist"])
def test_one_paint_of_a_visible_frame_can_be_changed_alone(project, name):
    client, _ = project
    panel = _open(client, _sample(name), name)
    before = _values(_element(_view(client, panel), LEGEND))
    assert before["frameon"]
    # gStackedCol stores its pen at 0.83 of the page size, so only near 1.66.
    width = 1.66 if name == "gStackedCol" else 2
    for prop, value in dict(
        facecolor="#ffeecc", edgecolor="#336699", frame_linewidth=width
    ).items():
        _, cold, _ = _change(client, panel, (None, prop, value))
        after = _values(_element(cold, LEGEND))
        assert after["frameon"]
        for other in ("facecolor", "edgecolor", "frame_linewidth"):
            wanted = value if other == prop else before[other]
            if isinstance(wanted, str):
                assert after[other].lower() == wanted.lower(), (prop, other)
            else:
                assert after[other] == pytest.approx(wanted, abs=2e-3), (prop, other)


def _save_everything(client, panel, view):
    """存回且没有一项被列入未写入清单。只查 201 会放过“什么都没写进去”。"""
    response = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": view["chart_revision"]}
    )
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    assert not result.get("not_saved") and not result.get("nothing_written"), result
    return read_origin_copy(result)


@pytest.mark.parametrize(
    ("name", "page"),
    [
        ("BarStyle", "Graph1"),
        ("PStackedBarMap", "Graph1"),
        ("StackedBarMap", "Graph1"),
        ("Tripartite", "Graph1"),
        ("RadialBub", "Graph1"),
        ("ColumnLine", "Graph1"),
    ],
)
def test_a_row_box_legend_still_saves_after_its_font_size_changes(project, name, page):
    client, _ = project
    raw = (IRIS.parent / "originlab" / f"{name}.opju").read_bytes()
    panel = _open(client, raw, name, page)
    size = _values(_element(_view(client, panel), LEGEND))["fontsize"]
    patched = {
        **panel,
        "patches": [*panel["patches"], dict(gid=LEGEND, prop="fontsize", value=size + 3)],
    }
    view = _view(client, patched)
    restored = _open(client, _save_everything(client, patched, view), "copy", page)
    reopened = _element(_view(client, restored), LEGEND)
    assert _values(reopened)["fontsize"] == pytest.approx(size + 3, abs=0.06)
    assert reopened["bbox"] == pytest.approx(_element(view, LEGEND)["bbox"], abs=2e-3)


def test_a_moved_bubble_colour_key_is_written(project):
    client, _ = project
    raw = (IRIS.parent / "originlab" / "RadialBub.opju").read_bytes()
    panel = _open(client, raw, "RadialBub", "Graph1")
    values = _values(_element(_view(client, panel), LEGEND))
    x, y = values["loc_anchor"]
    moved = [
        dict(gid=LEGEND, prop="loc_anchor", value=[x - 0.05, y + 0.04]),
        dict(gid=LEGEND, prop="fontsize", value=values["fontsize"] + 3),
    ]
    patched = {**panel, "patches": [*panel["patches"], *moved]}
    view = _view(client, patched)
    restored = _open(client, _save_everything(client, patched, view), "copy", "Graph1")
    reopened = _element(_view(client, restored), LEGEND)
    assert reopened["bbox"] == pytest.approx(_element(view, LEGEND)["bbox"], abs=2e-3)
    assert _values(reopened)["fontsize"] == pytest.approx(values["fontsize"] + 3, abs=0.06)


def test_a_hidden_bubble_plot_is_written_and_reads_back_hidden(project):
    client, _ = project
    raw = (IRIS.parent / "originlab" / "MatrixBubble.opju").read_bytes()
    panel = _open(client, raw, "MatrixBubble", "Graph2")
    hidden = dict(gid="axes_0.scatter_0", prop="visible", value=False)
    patched = {**panel, "patches": [*panel["patches"], hidden]}
    view = _view(client, patched)
    restored = _open(client, _save_everything(client, patched, view), "copy", "Graph2")
    reopened = _element(_view(client, restored), "axes_0.scatter_0")
    assert _values(reopened)["visible"] is False


# A key hung from the upper right keeps hanging from it, so its samples and
# gaps read back as before.
@pytest.mark.parametrize(
    "name", ["2Ys_StackedCol", "gradbars", "arrow", "StackedColMultiP", "DistributionArea"]
)
def test_a_dragged_legend_is_written_where_it_was_left(project, name):
    client, _ = project
    folder = "resaved" if name in ("gradbars", "arrow") else "originlab"
    raw = (IRIS.parent / folder / f"{name}.opju").read_bytes()
    page = {"arrow": "Graph1", "DistributionArea": "Graph2", "StackedColMultiP": "Graph1"}.get(name)
    panel = _open(client, raw, name, page)
    # loc_frac is the key's lower left corner, measured from the top of the page.
    left, top, _, height = _element(_view(client, panel), LEGEND)["bbox"]
    move = dict(gid=LEGEND, prop="loc_frac", value=[left - 0.05, top + height + 0.08])
    patched = {**panel, "patches": [*panel["patches"], move]}
    view = _view(client, patched)
    restored = _open(client, _save_everything(client, patched, view), "copy", page)
    reopened = _element(_view(client, restored), LEGEND)
    assert reopened["bbox"] == pytest.approx(_element(view, LEGEND)["bbox"], abs=2e-3)
