"""Chart settings (the model itself) are changes too: written, or listed."""

import copy
import os
import sys
import time

import pytest

from support.origin_http import read_origin_copy
from tavotto import chartbundle
from tavotto.engine import originchart, originsoftsave
from test_chart_native_api import project as _native_project
from test_origin_soft_save import (
    FIXTURES,
    _missed,
    _page,
    _patch,
    _reopen,
    _save,
    _shown,
    _values,
)

project = _native_project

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
    from tavotto import app as m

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
