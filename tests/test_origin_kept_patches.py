"""A kept edit follows its object when an unwritable setting is restored."""

import copy

import pytest

from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto.engine import originowners
from test_chart_native_api import project as _native_project
from test_origin_soft_save import FIXTURES, _render

project = _native_project

INK = "#123456"


def _field(manifest, gid, prop):
    element = next(e for e in manifest["elements"] if e["gid"] == gid)
    return next(f["value"] for f in element["editable"] if f["prop"] == prop)


def _saved(client, name, fixture, change, patch):
    """Import ``fixture``, apply ``change`` to the chart, add ``patch`` and save."""
    file, page = import_origin_page(client, name, (FIXTURES / fixture).read_bytes())
    chart = change(client, file, copy.deepcopy(page["chart"]))
    edits = [*page["overrides"], patch]
    hot = _render(client, chart, edits, file=file)
    response = post_origin_copy(client, file, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    copied, cold = import_origin_page(client, "copy.opju", read_origin_copy(result))
    before = _render(client, page["chart"], page["overrides"], file=file)
    after = _render(client, cold["chart"], cold["overrides"], file=copied)
    return before["manifest"], hot["manifest"], after["manifest"], result


def _data(manifest, gid):
    return next(e for e in manifest["elements"] if e["gid"] == gid)["data_fingerprint"]


def _reorder(*order):
    def change(client, file, chart):
        series = chart["model"]["series"]
        series[: len(order)] = [series[i] for i in order]
        return chart

    return change


@pytest.mark.parametrize("order", [(1, 0), (2, 0, 1)], ids=["swap", "rotate"])
def test_a_recoloured_curve_keeps_its_colour_after_the_order_is_restored(project, order):
    client, _ = project
    before, shown, after, result = _saved(
        client,
        "iris.opju",
        "iris.opju",
        _reorder(*order),
        dict(gid="axes_0.lines_0", prop="color", value=INK),
    )
    chosen = _data(shown, "axes_0.lines_0")
    for n in range(3):
        gid = f"axes_0.lines_{n}"
        expected = INK if _data(after, gid) == chosen else _field(before, gid, "color")
        assert _field(after, gid, "color") == expected, (gid, result["not_saved"])
    assert ("series") in {e["prop"] for e in result["not_saved"]}
    assert not [
        e for e in result["not_saved"] if e["prop"] == "color" and e["reason"] != "follows"
    ], result["not_saved"]


def _drop_row(client, file, chart):
    columns = {k: v[1:] for k, v in chart["model"]["dataset"]["columns"].items()}
    bound = post_origin_binding(client, file, chart, dataset_text=worksheet_tsv(columns, pad=True))
    assert bound.status_code == 200, bound.get_json()
    return bound.get_json()


def _add_row(client, file, chart):
    columns = {k: list(v) for k, v in chart["model"]["dataset"]["columns"].items()}
    for name, values in columns.items():
        values.insert(0, "Extra" if name == "Book1_A" else 5)
    bound = post_origin_binding(client, file, chart, dataset_text=worksheet_tsv(columns, pad=True))
    assert bound.status_code == 200, bound.get_json()
    return bound.get_json()


@pytest.mark.parametrize(
    "change,shown_bar,row",
    [(_drop_row, 1, 2), (_add_row, 2, 1)],
    ids=["row-removed", "row-added"],
)
def test_a_recoloured_bar_keeps_its_row_after_the_data_is_restored(project, change, shown_bar, row):
    client, _ = project
    before, _, after, result = _saved(
        client,
        "bars.opju",
        "originlab/BarStyle.opju",
        change,
        dict(gid=f"axes_0.barseries_0.bar_{shown_bar}", prop="facecolor", value=INK),
    )
    listed = {(e["gid"], e["prop"]) for e in result["not_saved"] if e["reason"] != "follows"}
    coloured = [
        n for n in range(4) if _field(after, f"axes_0.barseries_0.bar_{n}", "facecolor") == INK
    ]
    assert coloured == [row] or (
        not coloured and (f"axes_0.barseries_0.bar_{shown_bar}", "facecolor") in listed
    ), (coloured, result["not_saved"])


def _new_group(client, file, chart):
    columns = {k: list(v) for k, v in chart["model"]["dataset"]["columns"].items()}
    for values in columns.values():
        values.insert(0, "G0" if isinstance(values[0], str) else 2.0)
    bound = post_origin_binding(client, file, chart, dataset_text=worksheet_tsv(columns, pad=True))
    assert bound.status_code == 200, bound.get_json()
    return bound.get_json()


def _ink(manifest, gid):
    element = next(e for e in manifest["elements"] if e["gid"] == gid)
    values = {f["prop"]: f["value"] for f in element["editable"]}
    return values.get("color", values.get("facecolor"))


def test_a_recoloured_slice_keeps_its_group_after_the_data_is_restored(project):
    client, _ = project
    prefix, prop = "patches", "facecolor"
    # The second slice shown is the first group's: a group was added above it.
    before, _, after, result = _saved(
        client,
        "pie.opju",
        "originlab/PieCat.opju",
        _new_group,
        dict(gid=f"axes_0.{prefix}_1", prop=prop, value=INK),
    )
    inked = [n for n in range(6) if _ink(after, f"axes_0.{prefix}_{n}") == INK]
    listed = {(e["gid"], e["prop"]) for e in result["not_saved"] if e["reason"] != "follows"}
    assert inked == [0] or (not inked and (f"axes_0.{prefix}_1", prop) in listed), (
        inked,
        result["not_saved"],
    )


def test_a_recoloured_slice_label_follows_its_group_to_another_number(project):
    client, _ = project
    # One row less in the first group renumbers every later label.
    _, _, after, result = _saved(
        client,
        "pie.opju",
        "originlab/PieCat.opju",
        _drop_row,
        dict(gid="axes_0.sector_label_6", prop="color", value=INK),
    )
    inked = [n for n in (0, 7, 12, 15) if _ink(after, f"axes_0.sector_label_{n}") == INK]
    listed = {(e["gid"], e["prop"]) for e in result["not_saved"] if e["reason"] != "follows"}
    assert inked == [7] or (not inked and ("axes_0.sector_label_6", "color") in listed), (
        inked,
        result["not_saved"],
    )


def test_a_bar_is_known_by_its_worksheet_row_not_by_its_number():
    def panel(rows):
        series = {"id": "p", "kind": "bar", "node": "p", "x": "X", "y": "Y"}
        chart = {"model": {"series": [series], "dataset": {"columns": {"X": rows, "Y": rows}}}}
        gids = [f"axes_0.barseries_0.bar_{n}" for n in range(len(rows))]
        manifest = {"elements": [{"gid": gid} for gid in gids]}
        return originowners.owners(manifest, dict.fromkeys(gids, "series:p"), chart)

    mapping = originowners.rehome(panel(["b", "c"]), panel(["a", "b", "c"]))
    assert mapping == {
        "axes_0.barseries_0.bar_0": "axes_0.barseries_0.bar_1",
        "axes_0.barseries_0.bar_1": "axes_0.barseries_0.bar_2",
    }


def _swap_entries(client, file, chart):
    entries = chart["binding"]["legend"][0]["entries"]
    first, second = entries[0], entries[1]
    entries[0], entries[1] = {**second, "index": 0}, {**first, "index": 1}
    return chart


def test_a_renamed_legend_entry_stays_with_its_curve(project):
    client, _ = project
    before, shown, after, result = _saved(
        client,
        "iris.opju",
        "iris.opju",
        _swap_entries,
        dict(gid="axes_0.legend.texts_0", prop="text", value="Renamed"),
    )
    texts = [_field(after, f"axes_0.legend.texts_{n}", "text") for n in range(2)]
    original = [_field(before, f"axes_0.legend.texts_{n}", "text") for n in range(2)]
    # The first entry shown was the second curve's.
    listed = {(e["gid"], e["prop"]) for e in result["not_saved"] if e["reason"] != "follows"}
    assert texts == [original[0], "Renamed"] or (
        texts == original and ("axes_0.legend.texts_0", "text") in listed
    ), (texts, result["not_saved"])


def test_a_stale_identity_is_listed_rather_than_moved():
    patch = {"gid": "a", "prop": "color", "value": INK, "identity": "l1:one"}
    asked, mapping = {("a", "color")}, {"a": "b"}
    moved, lost = originowners.moved_patches([patch], asked, mapping, {}, {"b": "l1:one"})
    assert moved == [{**patch, "gid": "b"}] and not lost
    moved, lost = originowners.moved_patches([patch], asked, mapping, {}, {"b": "l1:two"})
    assert lost == [("a", "color")] and not moved


def test_a_value_on_another_object_is_seen_in_the_written_copy():
    def manifest(**colors):
        return {
            "elements": [
                {"gid": gid, "editable": [{"prop": "color", "value": value}]}
                for gid, value in colors.items()
            ]
        }

    shown = {"a": ("series", "B"), "b": ("series", "A")}
    restored = {"a": ("series", "A"), "b": ("series", "B")}
    seen, source = manifest(a="new", b="old"), manifest(a="old", b="old")
    asked = [("a", "color")]
    right, wrong = manifest(a="old", b="new"), manifest(a="new", b="old")
    assert originowners.misplaced(seen, shown, right, source, restored, asked) == []
    assert originowners.misplaced(seen, shown, wrong, source, restored, asked) == [("a", "color")]
