"""Saving an Origin copy writes what it can and names everything it could not."""

import dataclasses
import random
from pathlib import Path

import pytest

from support.origin_http import (
    post_origin_binding,
    read_origin_copy,
    untouched_origin_copy,
    worksheet_tsv,
)
from tavotto import app as m
from tavotto.engine import originsave, originsoftsave, originwrite, pool, saveflow
from tavotto.engine.opju import not_written
from tavotto.rendercore.fonts import FontsUnavailable
from tavotto.rendercore.renderhost import RenderChildError
from test_chart_native_api import _render, project as _native_project
from test_origin_project_copy import _grid_value

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin"
IRIS = (FIXTURES / "iris.opju").read_bytes()


def _page(client, raw, name, **query):
    response = client.post("/api/assets/import", query_string={"name": name, **query}, data=raw)
    assert response.status_code in (200, 201), response.get_json()  # 200: already imported
    asset = response.get_json()
    chart = asset["imported_chart"]
    return dict(
        id=asset["id"],
        chart=chart["chart"],
        patches=chart["overrides"],
        origin_source=chart["origin_source"],
    )


def _shown(client, page, patches=()):
    body = {**page, "patches": [*page["patches"], *patches]}
    hot = _render(client, body["chart"], body["patches"], file=body["id"])
    return {**body, "chart_revision": hot["chart_revision"]}, hot


def _patch(gid, prop, value):
    return dict(gid=gid, prop=prop, value=value)


def _values(manifest):
    return {
        (element["gid"], field["prop"]): field["value"]
        for element in manifest["elements"]
        for field in element["editable"]
        if "value" in field
    }


def _reopen(client, raw, name="reopened.opju", **query):
    cold = _page(client, raw, name, **query)
    return cold, _render(client, cold["chart"], cold["patches"], file=cold["id"])


def _missed(result):
    return {(entry["gid"], entry["prop"]) for entry in result.get("not_saved", [])}


def _save(client, body):
    response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def _assert_nothing_silent(client, result, hot, patches, **query):
    """Every value the reopened copy holds differently from the preview is listed."""
    _, cold = _reopen(client, read_origin_copy(result), **query)
    shown, saved = _values(hot["manifest"]), _values(cold["manifest"])
    differing = {key for key in shown.keys() | saved.keys() if shown.get(key) != saved.get(key)}
    listed = _missed(result)
    whole = {gid for gid, prop in listed if prop == "object"}
    assert {key for key in differing if key[0] not in whole} <= listed
    for edit in patches:
        key = edit["gid"], edit["prop"]
        if saved.get(key, edit["value"]) != shown.get(key, edit["value"]):
            assert key in listed


def test_writable_save_does_not_enter_the_noted_path(project, monkeypatch):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")

    def forbidden(*args, **kwargs):
        raise AssertionError("a writable copy took the noted path")

    monkeypatch.setattr(saveflow, "save_with_notes", forbidden)
    body, _ = _shown(client, page, [_patch("axes_0.lines_1", "color", "#985691")])
    assert "not_saved" not in _save(client, body)


def test_unwritable_properties_on_several_objects_leave_the_rest_written(project):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    kept = [
        _patch("axes_0.lines_1", "color", "#985691"),
        _patch("axes_0", "xlim", [4, 9]),
    ]
    lost = [
        _patch("fig.texts_0", "ha", "right"),
        _patch("axes_0.legend.texts_0", "va", "bottom"),
    ]
    values = _values(_shown(client, page)[1]["manifest"])
    lost = [edit for edit in lost if (edit["gid"], edit["prop"]) in values]
    assert lost
    body, hot = _shown(client, page, [*kept, *lost])
    result = _save(client, body)
    listed = _missed(result)
    assert {(e["gid"], e["prop"]) for e in lost} <= listed
    assert not {(e["gid"], e["prop"]) for e in kept} & listed
    _, cold = _reopen(client, read_origin_copy(result))
    saved = _values(cold["manifest"])
    assert saved["axes_0.lines_1", "color"] == "#985691"
    assert saved["axes_0", "xlim"] == [4, 9]
    _assert_nothing_silent(client, result, hot, body["patches"])


def test_nothing_writable_still_saves_the_original_bytes(project, monkeypatch):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")

    def refuse(*args, **kwargs):
        raise originwrite.OriginFormatError("unwritable page")

    monkeypatch.setattr(originwrite, "plan_records", refuse)
    edits = [
        _patch("axes_0.lines_1", "color", "#985691"),
        _patch("fig.texts_0", "text", "r = .87"),
    ]
    body, _ = _shown(client, page, edits)
    result = _save(client, body)
    assert read_origin_copy(result) == IRIS
    assert result["nothing_written"] is True
    assert {(e["gid"], e["prop"]) for e in edits} <= _missed(result)


def test_unwritable_worksheet_value_is_listed_first_and_never_half_written(project, monkeypatch):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    columns = page["chart"]["model"]["dataset"]["columns"]
    name = next(iter(columns))
    changed = {key: list(values) for key, values in columns.items()}
    changed[name][0] = 5.45
    bound = post_origin_binding(
        client, page["id"], page["chart"], dataset_text=worksheet_tsv(changed, pad=True)
    )
    assert bound.status_code == 200, bound.get_json()
    edited = {**page, "chart": {k: bound.get_json()[k] for k in ("model", "binding")}}

    def refuse(*args, **kwargs):
        if args[1] != args[2]:
            raise originwrite.OriginFormatError("unwritable cell")
        return plan(*args, **kwargs)

    from tavotto.engine import originworksheet

    plan = originworksheet.plan
    monkeypatch.setattr(originworksheet, "plan", refuse)
    body, _ = _shown(client, edited, [_patch("axes_0.lines_1", "color", "#985691")])
    result = _save(client, body)
    first = result["not_saved"][0]
    assert first["kind"] == "data" and first["wanted"]["0"] == 5.45
    assert first["actual"]["0"] == columns[first["gid"]][0]
    cold, scene = _reopen(client, read_origin_copy(result))
    assert cold["chart"]["model"]["dataset"] == page["chart"]["model"]["dataset"]
    assert _values(scene["manifest"])["axes_0.lines_1", "color"] == "#985691"


def test_one_bad_page_does_not_hold_back_the_other(project):
    client, _ = project
    raw = (FIXTURES / "originlab/HeatmapGroup_Preview.opju").read_bytes()
    a = _page(client, raw, "Heat.opju", page="Graph4")
    b = _page(client, raw, "Heat.opju", page="Graph2")
    title = next(
        element["gid"]
        for element in _shown(client, b)[1]["manifest"]["elements"]
        if any(f["prop"] == "ha" for f in element["editable"])
    )
    good, _ = _shown(client, a, [_patch("axes_0", "xlim", [-1, 4])])
    bad, _ = _shown(client, b, [_patch(title, "ha", "right")])
    result = _save(client, {"pages": [good, bad]})
    assert {entry["page"] for entry in result["not_saved"]} == {"Graph2"}
    assert result["unwritten_pages"] == ["Graph2"]
    assert (title, "ha") in _missed(result)


def test_random_combinations_never_drop_a_change_silently(project):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    _, hot = _shown(client, page)
    choices = []
    for element in hot["manifest"]["elements"]:
        for field in element["editable"]:
            value, prop = field.get("value"), field["prop"]
            if isinstance(value, bool):
                new = not value
            elif isinstance(value, str) and value.startswith("#"):
                new = "#2a7f62"
            elif isinstance(value, (int, float)):
                new = round(value * 1.25 + 0.5, 2)
            elif prop == "text" and value:
                new = value + " B"
            elif prop in ("ha", "va"):
                new = "right" if prop == "ha" else "bottom"
            else:
                continue
            choices.append(_patch(element["gid"], prop, new))
    rng = random.Random(20261225)
    checked = 0
    while checked < 6:
        edits = rng.sample(choices, 5)
        body = {**page, "patches": [*page["patches"], *edits]}
        rendered = client.post("/api/engine/render", json={**body, "inline_svg": True})
        if rendered.status_code != 200:
            continue
        hot = rendered.get_json()
        response = client.post(
            "/api/assets/origin-copy", json={**body, "chart_revision": hot["chart_revision"]}
        )
        if response.status_code == 409 and response.get_json()["params"].get("patches"):
            continue  # The ordinary "update the preview first" reply.
        assert response.status_code == 201, response.get_json()
        _assert_nothing_silent(client, response.get_json(), hot, edits)
        checked += 1


def test_isolation_keeps_everything_that_can_be_written():
    items = [(gid, "color") for gid in "abcdefgh"]
    bad = {items[2], items[6]}
    probes = []

    def attempt(dropped):
        kept = [item for item in items if item not in dropped]
        probes.append(kept)
        return (None, "unsupported") if bad & set(kept) else (kept, None)

    isolation = originsoftsave.Isolation(items, attempt)
    result, dropped = isolation.run()
    assert set(dropped) == bad and set(result) == set(items) - bad
    assert isolation.reasons == dict.fromkeys(bad, "unsupported")
    probes.clear()
    _, dropped = originsoftsave.Isolation(items, attempt).run(hinted=sorted(bad))
    # Everything, the rest, both suspects together, then each of them.
    assert set(dropped) == bad and len(probes) == 5


def test_isolation_budget_lists_what_it_did_not_try():
    def attempt(dropped):
        return (None, "unsupported") if len(dropped) < 8 else ("base", None)

    result, dropped = originsoftsave.Isolation(list("abcdefgh"), attempt, limit=3).run()
    assert result == "base" and dropped == list("abcdefgh")


def test_many_changes_get_enough_probes_to_name_every_unwritable_one():
    items = [(i, "color") for i in range(64)]

    def attempt(dropped):
        kept = set(items) - set(dropped)
        return (kept, None) if not any(i % 2 for i, _ in kept) else (None, "unsupported")

    isolation = originsoftsave.Isolation(items, attempt)
    result, dropped = isolation.run(hinted=items[1:40:2])
    assert not isolation.exhausted
    assert dropped == items[1::2]
    assert result == set(items[::2])


@pytest.mark.parametrize("told_at_first", [True, False])
def test_changes_the_planner_names_cost_no_probe_each(told_at_first):
    items = [(i, "color") for i in range(64)]
    bad = set(items[1::2])
    hinted, probes = [], []

    def attempt(dropped):
        kept = set(items) - set(dropped)
        probes.append(kept)
        if not kept & bad:
            return kept, None
        hinted.extend(sorted(kept & bad))
        return None, "unsupported"

    if told_at_first:
        attempt([])
        probes.clear()
    isolation = originsoftsave.Isolation(items, attempt)
    result, dropped = isolation.run(hinted)
    assert result == set(items) - bad and dropped == sorted(bad)
    assert isolation.reasons == dict.fromkeys(bad, "unsupported")
    assert len(probes) <= 5


def test_two_changes_of_one_object_refused_as_a_pair_each_get_an_attempt():
    corner, point = ("key", "loc"), ("key", "loc_frac")

    def attempt(dropped):
        kept = {corner, point} - set(dropped)
        if len(kept) < 2:
            return kept, None
        hinted.extend(kept)
        return None, "unsupported"

    hinted = []
    result, dropped = originsoftsave.Isolation([corner, point], attempt).run(hinted)
    assert result == {corner} and dropped == [point]


def test_isolation_finds_a_change_the_page_cannot_be_written_without():
    # An older panel: nothing is writable until "needed" is included.
    def attempt(dropped):
        kept = {"needed", "bad", "plain"} - set(dropped)
        return (kept, None) if "needed" in kept and "bad" not in kept else (None, "unsupported")

    result, dropped = originsoftsave.Isolation(["needed", "bad", "plain"], attempt).run()
    assert result == {"needed", "plain"} and dropped == ["bad"]


def test_a_changed_grid_cell_is_reported_by_its_position():
    grid = dict(x=[1.0, 2.0], y=[3.0], values=[[4.0, 5.0]])
    other = dict(grid, values=[[4.0, 6.0]])
    (entry,) = originsoftsave.data_differences(
        {"grids": {"grid1": grid}}, {"grids": {"grid1": other}}
    )
    assert entry["wanted"] == {"values.0.1": 5.0} and entry["actual"] == {"values.0.1": 6.0}


def test_a_declared_refusal_drops_only_that_change_and_keeps_its_reason(project, monkeypatch):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    refused = ("axes_0.lines_1", "color")
    plan = originwrite.plan_records

    def declaring(*args, **kwargs):
        patches = args[4]
        if any((p["gid"], p["prop"]) == refused and p["value"] == "#985691" for p in patches):
            raise not_written("declared by a test", refused, reason="too_large")
        return plan(*args, **kwargs)

    monkeypatch.setattr(originwrite, "plan_records", declaring)
    body, _ = _shown(client, page, [_patch(*refused, "#985691"), _patch("axes_0", "xlim", [4, 9])])
    result = _save(client, body)
    entries = {(e["gid"], e["prop"]): e["reason"] for e in result["not_saved"]}
    assert entries[refused] == "too_large"
    assert ("axes_0", "xlim") not in entries
    _, cold = _reopen(client, read_origin_copy(result))
    assert _values(cold["manifest"])["axes_0", "xlim"] == [4, 9]


@pytest.mark.parametrize("name", ["waterfallinset", "waterfallcolorfill"])
def test_a_moved_waterfall_plot_area_reopens_where_it_was_shown(project, name):
    """The plot is displayed away from its stored frame; the shift must be undone."""
    client, _ = project
    page = _page(client, (FIXTURES / "originlab" / f"{name}.opju").read_bytes(), f"{name}.opju")
    _, hot = _shown(client, page)
    left, bottom, width, height = _values(hot["manifest"])["axes_0", "position"]
    moved = [left - 0.01, bottom + 0.03, width * 0.9, height * 0.93]
    edits = [_patch("axes_0", "position", moved)]
    body, hot = _shown(client, page, edits)
    response = client.post("/api/assets/origin-copy", json=body)
    # Page units are whole numbers: the nearest frame is offered once, then saved.
    if response.status_code == 409:
        assert response.get_json()["code"] == "origin_copy_viewport"
        edits = response.get_json()["params"]["patches"]
        assert edits[0]["value"] == pytest.approx(moved, abs=5e-4)
        body, hot = _shown(client, page, edits)
        response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    assert "not_saved" not in response.get_json()
    _, cold = _reopen(client, read_origin_copy(response.get_json()))
    assert _values(cold["manifest"])["axes_0", "position"] == pytest.approx(
        _values(hot["manifest"])["axes_0", "position"], abs=2e-4
    )


def test_an_accepted_suggestion_that_is_asked_again_falls_to_the_noted_save(project, monkeypatch):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    plan = originsave._plan_origin_page

    def insisting(host, body, pages):
        values = {(p["gid"], p["prop"]): p["value"] for p in body.get("patches", [])}
        if "xlim" in {prop for _, prop in values}:
            value = [values["axes_0", "xlim"][0], values["axes_0", "xlim"][1] + 1]
            return originsave.SaveRefused(
                "origin_copy_viewport", 409, {"patches": [_patch("axes_0", "xlim", value)]}
            )
        return plan(host, body, pages)

    monkeypatch.setattr(originsave, "_plan_origin_page", insisting)
    monkeypatch.setattr(saveflow, "PROMPTS", {})
    color = _patch("axes_0.lines_1", "color", "#985691")
    body, _ = _shown(client, page, [color, _patch("axes_0", "xlim", [4, 9])])
    first = client.post("/api/assets/origin-copy", json=body)
    assert first.status_code == 409
    body, _ = _shown(client, page, [color, *first.get_json()["params"]["patches"]])
    result = _save(client, body)
    assert ("axes_0", "xlim") in _missed(result)
    assert ("axes_0.lines_1", "color") not in _missed(result)
    assert "nothing_written" not in result


def test_a_difference_that_no_change_explains_refuses_the_copy():
    knock_on = dict(page=None, gid="axes_0.lines_3", prop="color", reason="follows")
    assert originsoftsave.attributed([knock_on], True) == [{**knock_on, "reason": "mismatch"}]
    with pytest.raises(ValueError):
        originsoftsave.attributed([knock_on], False)


# Real edits that refused the whole copy. Each is saved together with a colour
# that has a native form, which must still be written.
@pytest.mark.parametrize(
    "name,page,gid,prop,change",
    [
        ("BoxNWidth", None, "axes_0.xlabel", "fontsize", 27.5),
        ("YSharedDoubleX", "Graph1", "axes_1.xticks", "fontsize", 22.5),
        ("2YsWaterfall3D", "Graph1", "axes_0.xticks", "fontsize", 22.5),
        ("RadialBub", None, "axes_0.xticks", "length", None),
    ],
)
def test_a_previously_refused_edit_keeps_the_other_change(project, name, page, gid, prop, change):
    client, _ = project
    raw = (FIXTURES / "originlab" / f"{name}.opju").read_bytes()
    query = {"page": page} if page else {}
    panel = _page(client, raw, f"{name}.opju", **query)
    values = _values(_shown(client, panel)[1]["manifest"])
    if change is None:
        change = values[gid, prop] * 1.5 or 6
    ink = next(key for key in values if key[1] == "color" and key[0] != gid)
    edits = [_patch(gid, prop, change), _patch(*ink, "#985691")]
    body, hot = _shown(client, panel, edits)
    response = client.post("/api/assets/origin-copy", json=body)
    if response.status_code == 409:  # A nearest native value is offered first.
        edits = [*edits, *response.get_json()["params"]["patches"]]
        body, hot = _shown(client, panel, edits)
        response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    assert not result.get("nothing_written")
    assert ink not in _missed(result)
    _, cold = _reopen(client, read_origin_copy(result), **query)
    saved = _values(cold["manifest"])
    assert saved[ink] == "#985691"
    if (gid, prop) not in _missed(result):
        assert saved[gid, prop] == pytest.approx(_values(hot["manifest"])[gid, prop])


@pytest.mark.parametrize(
    "gid,prop,value",
    [
        ("axes_0.xticks", "minor_visible", False),
        ("axes_0.legend", "frameon", False),
        ("axes_0.lines_0", "marker", "*"),
        ("axes_0.lines_0", "marker", (8, 2, 0)),
    ],
)
def test_a_style_without_a_sure_native_form_never_refuses_the_copy(project, gid, prop, value):
    client, _ = project
    panel = _page(client, IRIS, "iris.opju")
    values = _values(_shown(client, panel)[1]["manifest"])
    if (gid, prop) not in values:
        pytest.skip("iris does not offer this property")
    ink = ("axes_0.lines_1", "color")
    body, _ = _shown(client, panel, [_patch(gid, prop, value), _patch(*ink, "#985691")])
    response = client.post("/api/assets/origin-copy", json=body)
    if response.status_code == 409:
        edits = [
            *body["patches"][len(panel["patches"]) :],
            *response.get_json()["params"]["patches"],
        ]
        body, _ = _shown(client, panel, edits)
        response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    assert ink not in _missed(response.get_json())
    _, cold = _reopen(client, read_origin_copy(response.get_json()))
    assert _values(cold["manifest"])[ink] == "#985691"


@pytest.mark.parametrize("edited", [False, True], ids=["unedited", "edited"])
def test_an_unmatched_older_panel_only_reports_what_the_user_changed(project, monkeypatch, edited):
    """The planner cannot match the panel, and reading it again looks different."""
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    real = originsoftsave.object_differences

    def differing(wanted, actual, compared):
        stray = dict(gid="axes_0.lines_3", prop="color", wanted=1, actual=2, kind="style")
        return [*real(wanted, actual, compared), stray]

    def refuse(*args, **kwargs):
        raise originwrite.OriginFormatError("unmatched panel")

    ink = [_patch("axes_0.lines_1", "color", "#985691")] if edited else []
    body, _ = _shown(client, page, ink)
    monkeypatch.setattr(originsoftsave, "object_differences", differing)
    monkeypatch.setattr(originwrite, "plan_records", refuse)
    response = client.post("/api/assets/origin-copy", json=body)
    if not edited:
        assert "nothing_written" not in response.get_json()
        untouched_origin_copy(response, IRIS)
        return
    result = response.get_json()
    assert result["nothing_written"] is True
    assert ("axes_0.lines_1", "color") in _missed(result)
    assert read_origin_copy(result) == IRIS


@pytest.mark.parametrize(
    "broke",
    [
        FontsUnavailable("fonts_dir_missing", "no fonts"),
        RenderChildError("render_child_died", "child closed its stdout"),
        RenderChildError("render_child_timeout", "no response"),
        MemoryError(),
        pool.WorkerError("the worker stopped", code="session_dead"),
        pool.WorkerError("no response", code="worker_timeout"),
    ],
    ids=["fonts", "child-died", "child-timeout", "memory", "worker-lost", "worker-timeout"],
)
def test_a_redraw_that_breaks_down_asks_to_retry(project, monkeypatch, broke):
    """核对用的重画自己出错，不许说成 Origin 不支持这项改动。"""
    client, root = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, [_patch("axes_0.lines_1", "color", "#985691")])

    def fail(*args, **kwargs):
        raise broke

    plan = originsave._plan_origin_page
    monkeypatch.setattr(
        originsave,
        "_plan_origin_page",
        lambda *args: dataclasses.replace(plan(*args), reopen=fail, verify=fail),
    )
    response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 409, response.get_json()
    said = response.get_json()
    assert said["code"] == "origin_copy_page_failed_render"
    assert said["params"]["page"]
    assert not list(Path(root).rglob("*-edited*.opju"))


def _break_redraw(monkeypatch, broke, graph=None, *, times=None, stage="check"):
    """Make the redraw of ``graph`` (all pages when None) raise, ``times`` times or for good."""
    calls = []

    def fail():
        calls.append(None)
        if times is None or len(calls) <= times:
            raise broke

    def hit(file_id):
        return graph is None or graph in file_id

    if stage == "snapshot":
        draw = m._render_chart_snapshot

        def snapshot(file_id, *args, **kwargs):
            if hit(file_id):
                fail()
            return draw(file_id, *args, **kwargs)

        monkeypatch.setattr(m, "_render_chart_snapshot", snapshot)
        return calls
    plan = originsave._plan_origin_page

    def planned(host, body, project):
        result = plan(host, body, project)
        if not hit(body["id"]) or not isinstance(result, originsave._OriginPagePlan):
            return result

        def checked(run):
            return lambda candidate: (fail(), run(candidate))[1]

        return dataclasses.replace(
            result, reopen=checked(result.reopen), verify=checked(result.verify)
        )

    monkeypatch.setattr(originsave, "_plan_origin_page", planned)
    return calls


def _two_pages(client):
    raw = (FIXTURES / "originlab/HeatmapGroup_Preview.opju").read_bytes()
    return [_page(client, raw, "Heat.opju", page=name) for name in ("Graph4", "Graph2")]


@pytest.mark.parametrize("stage", ["check", "snapshot"])
def test_a_page_that_cannot_be_checked_is_left_as_it_was(project, monkeypatch, stage):
    client, _ = project
    a, b = _two_pages(client)
    good, _ = _shown(client, a, [_patch("axes_0", "xlim", [-1, 4])])
    bad, _ = _shown(client, b, [_patch("axes_0", "xlim", [0, 3])])
    _break_redraw(monkeypatch, FontsUnavailable("face_missing", "no face"), "Graph2", stage=stage)
    result = _save(client, {"pages": [good, bad]})
    monkeypatch.undo()
    assert result["pages_not_updated"] == ["Graph2"]
    assert not [e for e in result.get("not_saved", []) if e["page"] == "Graph2"]
    assert "nothing_written" not in result
    copy = read_origin_copy(result)
    written, _ = _reopen(client, copy, "copy.opju", page="Graph4")
    assert _values(_shown(client, written)[1]["manifest"])["axes_0", "xlim"] == [-1, 4]
    kept, _ = _reopen(client, copy, "copy.opju", page="Graph2")
    assert kept["chart"]["model"] == b["chart"]["model"]
    assert kept["patches"] == b["patches"]


def test_a_redraw_that_works_the_second_time_leaves_nothing_out(project, monkeypatch):
    client, _ = project
    a, b = _two_pages(client)
    good, _ = _shown(client, a, [_patch("axes_0", "xlim", [-1, 4])])
    other, _ = _shown(client, b, [_patch("axes_0", "xlim", [0, 3])])
    calls = _break_redraw(
        monkeypatch, RenderChildError("render_child_died", "gone"), "Graph2", times=1
    )
    result = _save(client, {"pages": [good, other]})
    monkeypatch.undo()
    assert len(calls) > 1
    assert "pages_not_updated" not in result and "not_saved" not in result, result
    written, _ = _reopen(client, read_origin_copy(result), "copy.opju", page="Graph2")
    assert _values(_shown(client, written)[1]["manifest"])["axes_0", "xlim"] == [0, 3]


def test_no_page_can_be_checked_asks_to_retry(project, monkeypatch):
    client, root = project
    a, b = _two_pages(client)
    bodies = [_shown(client, page, [_patch("axes_0", "xlim", [-1, 4])])[0] for page in (a, b)]
    _break_redraw(monkeypatch, FontsUnavailable("fonts_dir_missing", "no fonts"))
    response = client.post("/api/assets/origin-copy", json={"pages": bodies})
    assert response.status_code == 409, response.get_json()
    assert response.get_json()["code"] == "origin_copy_page_failed_render"
    assert not list(Path(root).rglob("*-edited*.opju"))


def test_worksheet_values_reach_a_left_out_page_without_holding_back_the_save(project, monkeypatch):
    """两页共用数据：留下没写的那页只跟着看到另一页要改的单元格。"""
    client, _ = project
    a, b = _two_pages(client)
    edited = _grid_value(client, a, 1050)
    shown, _ = _shown(client, b)
    _break_redraw(monkeypatch, FontsUnavailable("face_missing", "no face"), "Graph2")
    result = _save(client, {"pages": [edited, shown]})
    monkeypatch.undo()
    assert result["pages_not_updated"] == ["Graph2"]
    assert "nothing_written" not in result
    cold, _ = _reopen(client, read_origin_copy(result), "copy.opju", page="Graph4")
    assert cold["chart"]["model"]["dataset"]["grids"]["grid1"]["values"][1][2] == 1050


def test_a_waterfall_note_that_cannot_move_is_listed_and_the_rest_saved(project):
    client, _ = project
    raw = (FIXTURES / "originlab/waterfallcolorfill.opju").read_bytes()
    page = _page(client, raw, "waterfallcolorfill.opju")
    elements = {e["gid"]: e for e in _shown(client, page)[1]["manifest"]["elements"]}
    x, y = elements["fig.texts_1"]["anchor"]
    patches = [
        _patch("fig.texts_1", "pos_frac", [x + 0.08, y - 0.06]),
        _patch("axes_0.xlabel", "color", "#ff0000"),
    ]
    body, hot = _shown(client, page, patches)
    result = _save(client, body)
    assert ("fig.texts_1", "pos_frac") in _missed(result)
    assert ("axes_0.xlabel", "color") not in _missed(result)
    _assert_nothing_silent(client, result, hot, patches)


LAYER_EDITS = {
    "move": ("position", [0.0838, 0.1149, 0.8723, 0.7228]),
    "resize": ("position", [0.0638, 0.0949, 0.8287, 0.6867]),
    "move_resize": ("position", [0.0838, 0.1149, 0.8287, 0.6867]),
    "xlim": ("xlim", [1000.0, 6000.0]),
    "xlim_reversed": ("xlim", [5500.0, 1250.0]),
    "ylim": ("ylim", [0.5, 1.5]),
    "ylim_reversed": ("ylim", [1.3, 0.61]),
}


def _changed_histogram(client, change="move_resize"):
    """Save BoxHist with its layer changed, accepting the native grid if asked."""
    raw = (FIXTURES / "originlab/BoxHist.opju").read_bytes()
    page = _page(client, raw, "BoxHist.opju", page="Graph2")
    body, hot = _shown(client, page, [_patch("axes_0", *LAYER_EDITS[change])])
    response = client.post("/api/assets/origin-copy", json=body)
    if response.status_code == 409:
        assert response.get_json()["code"] == "origin_copy_viewport", response.get_json()
        suggested = {p["gid"]: p for p in response.get_json()["params"]["patches"]}
        page = {**page, "patches": [p for p in body["patches"] if p["gid"] not in suggested]}
        body, hot = _shown(client, page, suggested.values())
        response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    return response.get_json(), hot


def _places(manifest):
    return {e["gid"]: e["bbox"] for e in manifest["elements"] if e["gid"].startswith("fig.texts_")}


@pytest.mark.parametrize("change", list(LAYER_EDITS))
def test_notes_on_the_scale_follow_a_changed_layer(project, change):
    """百分位标签随图层和坐标范围走，其余文字原样：副本与画布一致，清单为空。"""
    client, _ = project
    result, hot = _changed_histogram(client, change)
    assert "not_saved" not in result, result["not_saved"]
    _, cold = _reopen(client, read_origin_copy(result), page="Graph2")
    shown, saved = _places(hot["manifest"]), _places(cold["manifest"])
    for gid in shown:
        assert saved[gid] == pytest.approx(shown[gid], abs=1e-4), gid


def test_a_note_left_behind_is_the_only_object_listed(project, monkeypatch):
    """反例：人为让一个标签不跟着走，清单恰好列它一项。"""
    client, _ = project
    follow, left_behind = originwrite._follow_layer, []

    def all_but_one(record, *args, **kwargs):
        box = bytes(originwrite.sparse(record, 0, 11)[3:11])
        left_behind[1:] = []
        if not left_behind:
            left_behind.append(box)
        if box != left_behind[0]:
            follow(record, *args, **kwargs)

    monkeypatch.setattr(originwrite, "_follow_layer", all_but_one)
    result, _ = _changed_histogram(client)
    assert left_behind
    missed = _missed(result)
    assert len(missed) == 1, missed
    ((gid, prop),) = missed
    assert gid.startswith("fig.texts_") and prop == "geometry"


@pytest.mark.parametrize(
    ("name", "page", "box", "listed"),
    [
        # A coarse page: the right edge lands 0.67 pt from where it was asked for.
        ("PStackedBarMap", "Graph2", [0.1854, 0.1561, 0.5499, 0.7569], True),
        ("gradSunburst", "Graph1", [0.0911, 0.0692, 0.7886, 0.845], False),
    ],
)
def test_a_plot_area_rounded_by_more_than_a_quarter_point_is_named(
    project, name, page, box, listed
):
    client, _ = project
    raw = (FIXTURES / f"originlab/{name}.opju").read_bytes()
    shown = _page(client, raw, f"{name}.opju", page=page)
    body, _ = _shown(client, shown, [_patch("axes_0", "position", box)])
    result = _save(client, body)
    assert "nothing_written" not in result
    assert _missed(result) == ({("axes_0", "position")} if listed else set())


@pytest.mark.parametrize("moved", [False, True])
def test_clip_names_alone_do_not_make_an_object_look_redrawn(moved):
    def svg(name, width):
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg"><clipPath id="{name}">'
            f'<rect x="0" width="{width}"/></clipPath>'
            f'<g id="bar"><path d="M0 0" clip-path="url(#{name})"/></g></svg>'
        )

    manifest = {"elements": [{"gid": "bar"}]}
    found = originsoftsave.redrawn(manifest, svg("p01", 5), svg("p02", 6 if moved else 5))
    assert [entry["gid"] for entry in found] == (["bar"] if moved else [])


# The stored box gives the gap and the inset in whole units. A new font size
# splits them a little differently, which is not a change that was lost.
@pytest.mark.parametrize("size", [21, 23, 48])
def test_a_new_legend_font_size_is_written_into_a_row_box(project, size):
    client, _ = project
    raw = (FIXTURES / "originlab/ErrorRectangle.opju").read_bytes()
    panel = _page(client, raw, "ErrorRectangle.opju", page="Graph2")
    body, _ = _shown(client, panel, [_patch("axes_0.legend", "fontsize", size)])
    result = _save(client, body)
    assert not result.get("nothing_written")
    assert ("axes_0.legend", "fontsize") not in _missed(result)
    _, cold = _reopen(client, read_origin_copy(result), page="Graph2")
    assert _values(cold["manifest"])["axes_0.legend", "fontsize"] == size


@pytest.mark.parametrize(
    "name, page, gid",
    [
        ("iris.opju", "", "axes_0.xlabel"),
        ("originlab/waterfallcolorfill.opju", "Graph1", "fig.texts_1"),
    ],
)
def test_a_title_box_with_the_default_edge_is_written(project, name, page, gid):
    # A black edge of no width paints nothing, and reads back as no edge.
    client, _ = project
    query = {"page": page} if page else {}
    panel = _page(client, (FIXTURES / name).read_bytes(), name.split("/")[-1], **query)
    edits = [_patch(gid, "bbox_visible", True), _patch(gid, "bbox_facecolor", "#ffcc00")]
    body, hot = _shown(client, panel, edits)
    assert _values(hot["manifest"])[gid, "bbox_edgecolor"] == "#000000"
    result = _save(client, body)
    assert "not_saved" not in result and not result.get("nothing_written")
    values = _values(_reopen(client, read_origin_copy(result), **query)[1]["manifest"])
    assert values[gid, "bbox_visible"] is True
    assert values[gid, "bbox_facecolor"] == "#ffcc00"
    assert values[gid, "bbox_linewidth"] == 0


def test_an_edge_that_is_painted_is_still_compared():
    from tavotto.engine import originwrite

    box = {"bbox_visible": True, "bbox_edgecolor": "#000000", "bbox_linewidth": 1.0}
    other = {**box, "bbox_edgecolor": "#ff0000"}
    assert originwrite.compared_values("a", box) != originwrite.compared_values("a", other)
    thin = [{**value, "bbox_linewidth": 0.0} for value in (box, other)]
    assert originwrite.compared_values("a", thin[0]) == originwrite.compared_values("a", thin[1])


@pytest.mark.parametrize(
    "name, gid, want",
    [
        # The file keeps the spacing as lengths, so it reads back as another share.
        ("originlab/DistBoxData.opju", "axes_1.legend", 19),
        # A ring of swatches: the spacing is read from the box, and the text size
        # is a whole size the layer scales. Both are offered before saving.
        ("originlab/gcirbar.opju", "axes_0.legend", 17),
        ("originlab/gcirbar.opju", "axes_0.legend", 34.88),
        ("originlab/gradSunburst.opju", "axes_0.legend", 18.6),
    ],
)
def test_the_offered_legend_size_is_one_that_is_written(project, name, gid, want):
    client, _ = project
    query = {"page": "Graph1"}
    panel = _page(client, (FIXTURES / name).read_bytes(), name.split("/")[-1], **query)
    edits = [_patch(gid, "fontsize", want)]
    for _ in range(3):
        body, _hot = _shown(client, panel, edits)
        response = client.post("/api/assets/origin-copy", json=body)
        if response.status_code != 409:
            break
        offer = response.get_json()["params"]["patches"]
        offered = {(p["gid"], p["prop"]) for p in offer}
        edits = [p for p in edits if (p["gid"], p["prop"]) not in offered] + offer
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    assert "not_saved" not in result and not result.get("nothing_written")
    values = _values(_reopen(client, read_origin_copy(result), **query)[1]["manifest"])
    size = next(p["value"] for p in edits if (p["gid"], p["prop"]) == (gid, "fontsize"))
    assert values[gid, "fontsize"] == pytest.approx(size)


@pytest.mark.parametrize("page", ["N00", "N01"])
def test_an_offered_size_ends_in_a_copy_once_accepted(project, page):
    # At the offered size N01's key name may or may not wrap, so the value cannot
    # be written there: accepting it still saves the copy and lists the size.
    client, _ = project
    raw = (FIXTURES / "refused/key-names.opju").read_bytes()
    panel = _page(client, raw, "key-names.opju", page=page)
    legend = ("axes_0.legend", "fontsize")
    body, _hot = _shown(client, panel, [_patch(*legend, 30.52)])
    response = client.post("/api/assets/origin-copy", json=body)
    asked = 0
    while response.status_code == 409 and asked < 4:
        asked += 1
        offer = {(p["gid"], p["prop"]): p for p in response.get_json()["params"]["patches"]}
        kept = [p for p in body["patches"] if (p["gid"], p["prop"]) not in offer]
        body, _hot = _shown(client, panel, [*kept, *offer.values()])
        response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    assert (legend in _missed(response.get_json())) is (page == "N01")


@pytest.mark.parametrize("size", [12, 28])
def test_a_legend_in_a_box_of_an_unapplied_scale_takes_a_new_size(project, size):
    # Only the box's top left corner is read, so it moves to keep the drawn key.
    client, _ = project
    raw = (FIXTURES / "originlab/Delaunay.opju").read_bytes()
    panel = _page(client, raw, "Delaunay.opju", page="Graph2")
    body, hot = _shown(client, panel, [_patch("axes_0.legend", "fontsize", size)])
    result = _save(client, body)
    assert "not_saved" not in result and not result.get("nothing_written")
    cold = _reopen(client, read_origin_copy(result), page="Graph2")[1]["manifest"]

    def box(manifest):
        return next(e["bbox"] for e in manifest["elements"] if e["gid"] == "axes_0.legend")

    assert _values(cold)["axes_0.legend", "fontsize"] == size
    assert box(cold) == pytest.approx(box(hot["manifest"]), abs=1e-6)


def test_a_legend_drawn_elsewhere_is_not_where_it_was_dragged():
    def page(x):
        return {"elements": [{"gid": "axes_0.legend", "bbox": [x, 0.2, 0.3, 0.1]}]}

    def stays(shown, saved):
        return originsoftsave.stays(shown, saved, (800, 600), "axes_0.legend")

    assert stays(page(0.5), page(0.5 + 0.2 / 800))
    assert not stays(page(0.5), page(0.5 + 0.3 / 800))
    assert not stays(page(0.5), {"elements": []})
