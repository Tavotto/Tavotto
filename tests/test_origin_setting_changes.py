"""Chart settings (the model itself) are changes too: written, or listed."""

import copy
import os
import struct
import sys
import time

import pytest

import test_origin_chart
from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
)
from tavotto import app as m, chartbundle
from tavotto.engine import originchart, origingroupstyle, originsave, originsoftsave, originwrite
from test_chart_native_api import project as _native_project
from test_origin_pie import FIXTURES as LAB, _import, _plot_edits
from test_origin_soft_save import (
    FIXTURES,
    _missed,
    _page,
    _patch,
    _render,
    _reopen,
    _save,
    _shown,
    _values,
)

project = _native_project
grouped_worksheet_scatter = test_origin_chart.grouped_worksheet_scatter

SUNBURST = ("originlab/gradSunburst.opju", "Graph1")
IRIS = ("iris.opju", None)
LABEL = _patch("axes_0.ring_3_label_1", "color", "#985691")
LINE = _patch("axes_0.lines_1", "color", "#985691")


def _panel(client, source):
    name, page = source
    query = {"page": page} if page else {}
    return _page(client, (FIXTURES / name).read_bytes(), name.split("/")[-1], **query)


def _pie(key, value):
    def change(chart):
        next(s for s in chart["model"]["series"] if "pie" in s)["pie"][key] = value

    return change


def _axis(chart):
    chart["model"]["axes"][0]["xlim"] = [0.0, 20.0]


def _series(chart):
    chart["model"]["series"][0]["style"]["linewidth"] = 4.5


def _legend(chart):
    chart["binding"]["legend"][0]["entries"][0]["label"] = "Renamed"


def _edited(client, source, change, patches=()):
    panel = _panel(client, source)
    chart = copy.deepcopy(panel["chart"])
    change(chart)
    return _shown(client, {**panel, "chart": chart}, patches)


# source, the setting, its name in the list, a writable edit beside it
UNWRITABLE = {
    "sector-threshold": (SUNBURST, _pie("min_label_percent", 1.1), "min_label_percent", LABEL),
    "axes-setting": (IRIS, _axis, "xlim", LINE),
    "series-setting": (IRIS, _series, "style", LINE),
    "legend-binding": (IRIS, _legend, "0", LINE),
}


@pytest.mark.parametrize("case", UNWRITABLE)
def test_a_setting_that_cannot_be_written_is_listed(project, case):
    client, _ = project
    source, change, prop, _ = UNWRITABLE[case]
    body, _hot = _edited(client, source, change)
    result = _save(client, body)
    listed = {e["prop"] for e in result.get("not_saved", ()) if e["reason"] != "follows"}
    assert result.get("nothing_written") and listed, result
    if case != "legend-binding":
        assert prop in listed, result


@pytest.mark.parametrize("case", UNWRITABLE)
def test_an_unwritable_setting_does_not_hold_back_another_change(project, case):
    client, _ = project
    source, change, prop, beside = UNWRITABLE[case]
    body, _hot = _edited(client, source, change, [beside])
    result = _save(client, body)
    assert not result.get("nothing_written") and result["not_saved"], result
    assert (beside["gid"], beside["prop"]) not in _missed(result)
    name, page = source
    cold = _reopen(client, read_origin_copy(result), **({"page": page} if page else {}))[1]
    assert _values(cold["manifest"])[beside["gid"], beside["prop"]] == beside["value"]


def test_a_writable_setting_is_not_listed(project):
    client, _ = project
    body, _hot = _edited(client, SUNBURST, _pie("min_label_percent", 2.0))
    result = _save(client, body)
    assert "not_saved" not in result and not result.get("nothing_written"), result
    name, page = SUNBURST
    cold = _reopen(client, read_origin_copy(result), page=page)[0]
    pie = next(s["pie"] for s in cold["chart"]["model"]["series"] if "pie" in s)
    assert pie["min_label_percent"] == 2.0


def _pages():
    for path in sorted(FIXTURES.rglob("*.opj*")):
        try:
            names = list(originchart._project_pages(path.read_bytes())) or [None]
        except Exception:  # noqa: BLE001 - refused samples have no importable page
            continue
        for name in names:
            yield str(path.relative_to(FIXTURES)), name


# Every sample page is drawn twice (about 11 minutes) to compare two dicts, which no
# operating system changes. CI does it on Linux; the Windows shards have no room for it.
@pytest.mark.skipif(
    bool(os.environ.get("CI")) and sys.platform != "linux",
    reason="the sweep over all samples runs on Linux in CI",
)
@pytest.mark.parametrize("name,page", list(_pages()), ids=lambda v: str(v))
def test_an_untouched_panel_has_no_setting_changes(project, name, page):
    client, _ = project
    query = {"page": page} if page else {}
    response = client.post(
        "/api/assets/import",
        query_string={"name": name.split("/")[-1], **query},
        data=(FIXTURES / name).read_bytes(),
    )
    if response.status_code not in (200, 201):
        pytest.skip("this page is not imported")
    if "origin_source" not in response.get_json()["imported_chart"]:
        pytest.skip("not an Origin page")
    panel = _panel(client, (name, page))
    body, hot = _shown(client, panel)
    drawn = m._render_chart_snapshot(
        body["id"], body["chart"], overrides=body["patches"], render_profile="native-manifest/2"
    )
    embedded = chartbundle.extract_chart(drawn.input_svg)
    assert originsoftsave.setting_changes(body, embedded) == []


def test_settings_are_restored_one_at_a_time():
    class Embedded:
        model = {
            "dataset": {"columns": {}},
            "data_digest": "a",
            "axes": [{"id": "ax1", "xlim": [0, 1]}],
            "series": [{"id": "s", "pie": {"radius": 0.9, "start_angle": 90}}],
        }
        binding = {"legend": [{"id": "l", "rect": [0, 0, 1, 1]}]}
        overrides = ()

    model = copy.deepcopy(Embedded.model)
    model["series"][0]["pie"] = {"radius": 0.5, "start_angle": 90, "sweep_angle": 180}
    model["axes"][0]["xlim"] = [0, 2]
    body = {"chart": {"model": model, "binding": Embedded.binding}, "patches": []}
    items = originsoftsave.changes(body, Embedded)
    assert {path for _, path in items} == {
        ("axes", "ax1", "xlim"),
        ("series", "s", "pie", "radius"),
        ("series", "s", "pie", "sweep_angle"),
    }
    radius = ("setting", ("series", "s", "pie", "radius"))
    reduced = originsoftsave.without(body, Embedded, [radius])["chart"]["model"]
    assert reduced["series"][0]["pie"] == {"radius": 0.9, "start_angle": 90, "sweep_angle": 180}
    assert reduced["axes"][0]["xlim"] == [0, 2]
    everything = originsoftsave.without(body, Embedded, items)["chart"]["model"]
    assert everything["series"] == Embedded.model["series"]
    assert everything["axes"] == Embedded.model["axes"]
    # What today's reader also holds came from replaying an older panel.
    today = lambda: {"model": model, "binding": Embedded.binding}  # noqa: E731
    assert originsoftsave.setting_changes(body, Embedded, today) == []


def test_the_time_limit_is_read_when_isolation_starts(monkeypatch):
    monkeypatch.setattr(originsoftsave, "TIME_LIMIT_S", -1.0)
    monkeypatch.setattr(originsoftsave, "SECONDS_PER_CHANGE", 0.0)
    isolation = originsoftsave.Isolation(["a"], lambda dropped: None)
    assert isolation.deadline < time.monotonic()


@pytest.mark.parametrize(
    "path,value,gid,prop,kind",
    [
        (("column_metadata", "Book1_B", "unit"), "mm", "Book1_B", "label", "data"),
        (("series", "s", "event_span", "filled_head"), False, "s", "filled_head", "setting"),
    ],
)
def test_headers_and_arrowheads_are_detected_restored_and_listed(path, value, gid, prop, kind):
    class Embedded:
        model = {
            "dataset": {"columns": {}},
            "data_digest": "a",
            "column_metadata": {"Book1_B": {"unit": "cm"}},
            "series": [{"id": "s", "event_span": {"head_pt": 3, "filled_head": True}}],
        }
        binding = {}
        overrides = ()

    model = originsoftsave._set(Embedded.model, path, value)
    body = {"chart": {"model": model, "binding": {}}, "patches": []}
    (item,) = originsoftsave.changes(body, Embedded)
    assert item == ("setting", path)
    assert originsoftsave.without(body, Embedded, [item])["chart"]["model"] == Embedded.model
    (entry,) = originsoftsave.report(None, [item], [])
    assert (entry["gid"], entry["prop"], entry["kind"]) == (gid, prop, kind)
    assert (
        originsoftsave.changes(
            {**body, "chart": {"model": Embedded.model, "binding": {}}}, Embedded
        )
        == []
    )


def _saved_beside(client, file, panel, chart, patches, unwritable, *, other_changes=True):
    """Save ``chart`` with one edit that cannot be written: only that edit is listed."""
    edits = [*patches, unwritable]
    hot = _render(client, chart, edits, file=file)
    response = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    assert (unwritable["gid"], unwritable["prop"]) in _missed(result), result
    if other_changes:
        assert not result.get("nothing_written"), result
    assert not [e for e in result["not_saved"] if e["kind"] in ("setting", "data")], result
    return read_origin_copy(result)


def test_a_written_column_header_is_not_listed(project):
    client, _ = project
    raw = (FIXTURES / "originlab/BarStyle.opju").read_bytes()
    file, page = import_origin_page(client, "Columns.opju", raw)
    bound = post_origin_binding(
        client,
        file,
        page["chart"],
        chart_source=page["chart_source"],
        depth_headers={"Book1_B": {"label": "Renamed group", "unit": "N"}},
    )
    assert bound.status_code == 200, bound.get_json()
    hatch = _patch("axes_0.barseries_0", "hatch", "//")
    saved = _saved_beside(client, file, page, bound.get_json(), page["overrides"], hatch)
    fresh, cold = import_origin_page(client, "saved.opju", saved)
    assert cold["chart"]["model"]["column_metadata"]["Book1_B"]["unit"] == "N"


def test_a_written_arrowhead_is_not_listed(project):
    client, _ = project
    raw = (LAB / "Speedometer.opju").read_bytes()
    raw = _plot_edits(
        raw,
        [(105, b"\x41"), (104, b"\x50"), (106, struct.pack("<H", 1250))],
        page="Graph1",
        layer_index=1,
    )
    file, page = _import(client, raw, "Wide.opju", page="Graph1")
    chart = page["chart"]
    chart["model"]["series"][1]["event_span"]["filled_head"] = True
    dashed = _patch("axes_1.lines_0", "linestyle", "-.")
    saved = _saved_beside(client, file, page, chart, page["overrides"], dashed)
    _, cold = _import(client, saved, "saved.opju", page="Graph1")
    assert cold["chart"]["model"]["series"][1]["event_span"]["filled_head"] is True


@pytest.mark.parametrize("target", ["axes", "legend"])
def test_a_written_axes_or_legend_setting_is_not_listed(project, monkeypatch, target):
    """An older panel takes the setting today's reader holds; the copy keeps it."""
    client, _ = project
    if target == "axes":
        name, reader = "originlab/BarStyle.opju", "import_view"
        unwritable = _patch("axes_0.barseries_0", "hatch", "//")

        def held(chart):
            return chart["model"]["axes"][0], "tick_label_pad"

    else:
        name, reader = "iris.opju", "import_selected_page"
        unwritable = _patch("axes_0.fill_0", "hatch", "//")

        def held(chart):
            return chart["binding"]["legend"][0], "label_metrics"

    raw = (FIXTURES / name).read_bytes()
    current = import_origin_page(client, "current.opju", raw)[1]
    real = getattr(originchart, reader)

    def older(*args, **kwargs):
        result = real(*args, **kwargs)
        where, key = held(result[1])
        where.pop(key)
        return result

    with monkeypatch.context() as old:
        old.setattr(originchart, reader, older)
        response = client.post("/api/assets/import", query_string={"name": "old.opju"}, data=raw)
        assert response.status_code in (200, 201), response.get_json()
    asset = response.get_json()
    page = {**asset["imported_chart"]}
    chart = copy.deepcopy(page["chart"])
    where, key = held(chart)
    assert key not in where
    wanted_in, _ = held(current["chart"])
    where[key] = wanted_in[key]
    # The project already holds it: nothing but the unwritable edit is asked for.
    saved = _saved_beside(
        client, asset["id"], page, chart, page["overrides"], unwritable, other_changes=False
    )
    cold = import_origin_page(client, "saved.opju", saved)[1]
    where, key = held(cold["chart"])
    assert where[key] == wanted_in[key]


def test_a_written_series_setting_is_not_listed(project, monkeypatch, grouped_worksheet_scatter):
    client, _ = project
    fields = {}
    originchart.import_page(grouped_worksheet_scatter, m._chart_engine_identity(), fields=fields)
    _, (_, slot), _ = fields["series:plot2", "marker"]
    raw = originwrite.ProjectEdits(slots={slot: struct.pack("<I", 6)}).apply(
        grouped_worksheet_scatter
    )
    with monkeypatch.context() as old:
        old.setitem(origingroupstyle.GROUP_SYMBOLS, 6, "+")
        read = originsave.origin_render
        old.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: read(*a, **kw, archived_scatter_defaults=True),
        )
        file, page = import_origin_page(client, "old.opju", raw)
    edits = [*page["overrides"], _patch("axes_0.lines_1", "color", "#903DC7")]
    hot = _render(client, page["chart"], edits, file=file)
    reply = post_origin_copy(client, file, page, chart=page["chart"], patches=edits, render=hot)
    upgrade = reply.get_json()["params"]
    body = {**page, "chart_source": upgrade["source"]}
    chart = upgrade["chart"]
    saved = _saved_beside(
        client,
        file,
        body,
        chart,
        [*edits, *upgrade["patches"]],
        _patch("axes_0.lines_0", "linestyle", "-."),
    )
    cold = import_origin_page(client, "saved.opju", saved)[1]
    assert cold["chart"]["model"]["series"][1]["style"]["marker"] == "<"
