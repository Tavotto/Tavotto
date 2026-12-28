"""The source-neutral save flow: a refusal lets go of the project, a passing fault decides nothing."""

import copy
import gc
import weakref
from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto import app as m
from tavotto.engine import chartprocess, originchart, originsave, originsoftsave, pool, saveflow
from tavotto.rendercore.fonts import FontsUnavailable
from tavotto.rendercore.renderhost import RenderChildError
from test_chart_native_api import project as _native_project
from test_origin_soft_save import (
    IRIS,
    _break_redraw,
    _grid_value,
    _page,
    _patch,
    _render,
    _shown,
    _two_pages,
    project,
)

__all__ = ["_native_project", "project"]


class _Project:
    pass


class _Writer:
    PAGE_FAILED = "page_failed"
    PAGE_FAILED_RENDER = "page_failed_render"

    def __init__(self, plan):
        self._plan = plan

    def open(self, original):
        project = _Project()
        self.opened = weakref.ref(project)
        return project

    def new_edits(self):
        return None

    def page_of(self, body):
        return "Graph1"

    def plan(self, host, body, project):
        return self._plan()

    def is_plan(self, value):
        return False

    def refusal(self, host, exc):
        return saveflow.SaveRefused("unavailable", 409, {})


def _suggestion():
    return saveflow.SaveRefused("suggestion", 409, {})


def _cannot_plan():
    raise ValueError("cannot be planned")


@pytest.mark.parametrize("plan, code", [(_suggestion, "suggestion"), (_cannot_plan, "unavailable")])
@pytest.mark.parametrize("batch", [False, True], ids=["one", "several"])
def test_a_refused_save_keeps_nothing_alive(monkeypatch, plan, code, batch):
    def broken(*args):
        raise ValueError("cannot be saved with notes either")

    monkeypatch.setattr(saveflow, "save_with_notes", broken)
    # A captured log record would hold the traceback, and with it the frame.
    monkeypatch.setattr(saveflow.LOG, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(saveflow, "prompt_repeats", lambda *args: False)
    host = saveflow.Host(**{**dict.fromkeys(saveflow.Host.__dataclass_fields__), "wire": dict})
    writer = _Writer(plan)

    gc.disable()
    try:
        refused = saveflow.plan_copy(
            writer, [{"id": "a.svg"}], lambda: b"project", host, digest="d", batch=batch
        )
        assert writer.opened() is None
    finally:
        gc.enable()
    assert refused.code == ("page_failed" if batch else code)


# ---- a redraw that breaks down once says nothing about a change ----------------------------


def _died():
    return RenderChildError("render_child_died", "child closed its stdout")


def _saved(response):
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    listed = {key: result.get(key) for key in ("not_saved", "nothing_written")}
    listed["pages_not_updated"] = result.get("pages_not_updated")
    return read_origin_copy(result), listed


def test_a_breakdown_while_reading_the_page_again_is_tried_again(project, monkeypatch):
    """Today's reader tells a replayed setting from the user's own; one failure must not hide it."""
    client, _ = project
    raw = IRIS
    current = import_origin_page(client, "current.opju", raw)[1]
    real = originchart.import_selected_page

    def older(*args, **kwargs):
        result = real(*args, **kwargs)
        result[1]["binding"]["legend"][0].pop("label_metrics")
        return result

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_selected_page", older)
        file, page = import_origin_page(client, "old.opju", raw)
    chart = copy.deepcopy(page["chart"])
    metrics = current["chart"]["binding"]["legend"][0]["label_metrics"]
    chart["binding"]["legend"][0]["label_metrics"] = metrics
    edits = [*page["overrides"], _patch("axes_0.fill_0", "hatch", "//")]
    hot = _render(client, chart, edits, file=file)

    def save():
        return _saved(post_origin_copy(client, file, page, chart=chart, patches=edits, render=hot))

    expected = save()
    read, calls = originsave.OriginWriter.read_chart, []

    def flaky(*args):
        calls.append(None)
        if len(calls) == 1:
            raise _died()
        return read(*args)

    saveflow.PROMPTS.clear()
    monkeypatch.setattr(originsave.OriginWriter, "read_chart", flaky)
    assert save() == expected
    assert len(calls) == 2


def test_a_breakdown_while_following_the_objects_is_tried_again(project, monkeypatch):
    """It is not read as "these edits do not apply to the reduced page"."""
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    edits = [
        _patch("axes_0.lines_1", "color", "#985691"),
        _patch("axes_0.fill_0", "hatch", "//"),
    ]
    body, _ = _shown(client, page, edits)

    def save():
        saveflow.PROMPTS.clear()
        return _saved(client.post("/api/assets/origin-copy", json=body))

    expected = save()
    without, draw = originsoftsave.without, m._render_chart_snapshot
    armed, drawn = [], []

    def reduced(request, embedded, dropped):
        # Only a trial that still holds the recolouring has something to take off.
        kept = ("style", "axes_0.lines_1", "color") not in dropped
        if dropped and kept and not drawn:
            armed.append(True)
        return without(request, embedded, dropped)

    def snapshot(file_id, *args, **kwargs):
        if armed:
            drawn.append(kwargs.get("overrides"))
            if len(drawn) == 1:
                raise _died()
            if len(drawn) == 2:
                armed.clear()
        return draw(file_id, *args, **kwargs)

    monkeypatch.setattr(originsoftsave, "without", reduced)
    monkeypatch.setattr(m, "_render_chart_snapshot", snapshot)
    assert save() == expected
    # The retry asks for the same drawing, not for one with the style edits taken off.
    assert drawn[1] == drawn[0]


def test_a_breakdown_while_reading_a_left_out_page_is_tried_again(project, monkeypatch):
    client, _ = project
    a, b = _two_pages(client)
    bodies = [_grid_value(client, a, 1050), _shown(client, b)[0]]
    _break_redraw(monkeypatch, FontsUnavailable("face_missing", "no face"), "Graph2")

    def save():
        return _saved(client.post("/api/assets/origin-copy", json={"pages": bodies}))

    expected = save()
    assert expected[1]["pages_not_updated"] == ["Graph2"]
    read, calls = originsave.OriginWriter.read_stored, []

    def flaky(*args):
        calls.append(None)
        if len(calls) == 1:
            raise OSError("try again")
        return read(*args)

    monkeypatch.setattr(originsave.OriginWriter, "read_stored", flaky)
    assert save() == expected


def test_a_lost_chart_worker_during_a_trial_does_not_list_the_change(project, monkeypatch):
    """Chart drawings fail with the worker's own error, not the render child's."""
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    edits = [
        _patch("axes_0.lines_1", "color", "#985691"),
        _patch("axes_0.fill_0", "hatch", "//"),
    ]
    body, _ = _shown(client, page, edits)

    def save():
        saveflow.PROMPTS.clear()
        return _saved(client.post("/api/assets/origin-copy", json=body))

    expected = save()
    plan, broken = originsave._plan_origin_page, []

    def flaky(host, request, project):
        values = {(p["gid"], p["prop"]): p["value"] for p in request["patches"]}
        recoloured = values.get(("axes_0.lines_1", "color")) == "#985691"
        # The first trial that could keep the recolouring loses its worker.
        if recoloured and values.get(("axes_0.fill_0", "hatch")) != "//" and not broken:
            broken.append(True)
            raise pool.WorkerError("the worker stopped", code="session_dead")
        return plan(host, request, project)

    monkeypatch.setattr(originsave, "_plan_origin_page", flaky)
    assert save() == expected
    assert broken


def _recoloured_body(client):
    page = _page(client, IRIS, "iris.opju")
    edits = [
        _patch("axes_0.lines_1", "color", "#985691"),
        _patch("axes_0.fill_0", "hatch", "//"),
    ]
    return _shown(client, page, edits)[0]


def _is_trial_of_the_recolouring(request) -> bool:
    """A drawing that keeps the recolouring without the edit that cannot be written."""
    patches = {(p["gid"], p["prop"]): p["value"] for p in request.get("patches", [])}
    recoloured = patches.get(("axes_0.lines_1", "color")) == "#985691"
    return recoloured and patches.get(("axes_0.fill_0", "hatch")) != "//"


def _timed_out():
    """What the chart channel raises when the drawing process does not answer in time."""
    error = pool.WorkerError("no response", code="svg_scaffold_timeout")
    error.__cause__ = pool.WorkerError("no response", code="worker_timeout")
    return error


@pytest.mark.parametrize("every", [True, False], ids=["every-drawing", "only-a-trial"])
def test_a_drawing_that_keeps_timing_out_names_the_page_and_is_not_tried_again(
    project, monkeypatch, every
):
    client, root = project
    body = _recoloured_body(client)
    run, waits = chartprocess.run_request, []

    def slow(figures_dir, request, *, timeout):
        if "model" in request and (every or _is_trial_of_the_recolouring(request)):
            waits.append(timeout)
            raise _timed_out()
        return run(figures_dir, request, timeout=timeout)

    saveflow.PROMPTS.clear()
    monkeypatch.setattr(chartprocess, "run_request", slow)
    response = client.post("/api/assets/origin-copy", json=body)
    said = response.get_json()
    assert response.status_code == 409 and said["code"] == "origin_copy_page_failed_render", said
    assert said["params"]["page"]
    # One wait for the save as asked (only when that drawing times out), one for the search.
    assert len(waits) == (2 if every else 1)
    assert not list(Path(root).rglob("*-edited*.opju"))


def test_a_drawing_the_chart_itself_refuses_is_listed_as_before(project, monkeypatch):
    client, _ = project
    body = _recoloured_body(client)
    run, asked = chartprocess.run_request, []

    def refusing(figures_dir, request, *, timeout):
        if "model" in request and _is_trial_of_the_recolouring(request):
            asked.append(True)
            return {"ok": False, "code": "svg_scaffold_invalid", "error": "cannot be drawn"}
        return run(figures_dir, request, timeout=timeout)

    saveflow.PROMPTS.clear()
    monkeypatch.setattr(chartprocess, "run_request", refusing)
    result = _saved(client.post("/api/assets/origin-copy", json=body))[1]
    assert asked
    listed = {(e["gid"], e["prop"]) for e in result["not_saved"]}
    assert ("axes_0.lines_1", "color") in listed
    assert not result["pages_not_updated"]


def test_a_worker_that_will_not_start_once_during_the_search_loses_no_change(project, monkeypatch):
    client, _ = project
    body = _recoloured_body(client)
    probed = []

    class Isolation(originsoftsave.Isolation):
        def __init__(self, items, probe):
            def recorded(dropped):
                result = probe(dropped)
                probed.append((list(dropped), result[1]))
                return result

            super().__init__(items, recorded)

    monkeypatch.setattr(originsoftsave, "Isolation", Isolation)

    def save():
        saveflow.PROMPTS.clear()
        probed.clear()
        return _saved(client.post("/api/assets/origin-copy", json=body)), list(probed)

    expected = save()
    plan, acquire = originsave._plan_origin_page, pool.acquire_chart
    armed, broken = [], []

    def planning(host, request, project):
        # Armed while the first trial that keeps the recolouring is being planned.
        if _is_trial_of_the_recolouring(request):
            armed.append(True)
        return plan(host, request, project)

    def refusing_to_start(figures_dir):
        if armed and not broken:
            broken.append(True)
            raise pool.WorkerError("could not start", code="spawn_failed")
        return acquire(figures_dir)

    monkeypatch.setattr(originsave, "_plan_origin_page", planning)
    monkeypatch.setattr(pool, "acquire_chart", refusing_to_start)
    # The same copy, and the search hears the same verdicts: none of them is the fault's.
    assert save() == expected
    assert broken and expected[1]
