"""One save request draws each distinct chart once; reading and checking still run."""

import inspect
import json
import threading

import pytest

from support.origin_http import import_origin_page, post_origin_copy
from tavotto import app as m, chartrender
from tavotto.engine import chartprocess, chartwire, originsave, originsoftsave, pool
from test_chart_native_api import project as _native_project
from test_origin_soft_save import FIXTURES, _render

project = _native_project

# Two values per drawing input. A new parameter has to be listed here, and has
# to change what is sent to the worker, or a reused drawing would ignore it.
INPUTS = {
    "model": ({"a": 1}, {"a": 2}),
    "frame": ({"w_pt": 1}, {"w_pt": 2}),
    "render_profile": ("one", "two"),
    "patches": ([], [{"gid": "a"}]),
    "legend": ([], [{"id": "main"}]),
    "outline_text": (False, True),
    "include_series_points": (False, True),
    "archive_order": (None, ["a"]),
    "simplify_paths": (False, True),
    "former_looks": ((), ("flat",)),
}


def test_every_drawing_input_reaches_the_reuse_key(monkeypatch, tmp_path):
    sent = []

    def send(root, request, *, timeout):
        sent.append(chartwire.json_bytes(request, chartwire.MAX_REQUEST_BYTES))
        return {"ok": True, "fragment_b64": ""}

    monkeypatch.setattr(chartprocess, "run_request", send)
    monkeypatch.setattr(m, "require_project", lambda: tmp_path)
    assert set(inspect.signature(chartrender.scaffold).parameters) == {"root", *INPUTS}
    base = {name: first for name, (first, _) in INPUTS.items()}
    m._chart_scaffold_via_worker(**base)
    for name, (_, other) in INPUTS.items():
        # The profile travels with its patches, and patches only with a profile.
        m._chart_scaffold_via_worker(**{**base, name: other})
        assert sent[-1] != sent[0], name


class _Worker:
    python, python_source, python_generation, launch_context = "py", "env", "1", ""
    env_overlay, env_overlay_key = None, ""

    def __init__(self):
        self.drawn = []

    def chart_request(self, request, timeout):
        self.drawn.append(request)
        return {"ok": request["model"] != "broken", "drawing": [len(self.drawn)]}


@pytest.fixture
def worker(monkeypatch):
    fake = _Worker()
    monkeypatch.setattr(pool, "acquire_chart", lambda _root: fake)
    monkeypatch.setattr(chartwire, "response", lambda result, probe, prepared=None: result)
    return fake


def _draw(model="m", root="project", **request):
    return chartprocess.run_request(root, {"model": model, **request}, timeout=5)


def test_a_drawing_is_reused_only_for_the_same_request_and_environment(worker):
    assert _draw()["drawing"] == [1] and _draw()["drawing"] == [2]  # nothing outside a request
    with chartprocess.reuse_drawings():
        first = _draw()
        first["drawing"].append("changed by the caller")
        assert _draw()["drawing"] == [3]
        assert _draw(root="other")["drawing"] == [4]
        assert _draw(patches=[1])["drawing"] == [5]
        worker.python_generation = "2"
        assert _draw()["drawing"] == [6]
        worker.env_overlay_key = "root"
        assert _draw()["drawing"] == [7]
        # Failures and packaging actions are never reused.
        assert _draw("broken")["drawing"] == [8] and _draw("broken")["drawing"] == [9]
        assert _draw(action="pack")["drawing"] == [10]
        assert _draw(action="pack")["drawing"] == [11]
    assert _draw()["drawing"] == [12]


def test_reused_drawings_stay_within_a_byte_limit(worker, monkeypatch):
    size = len(json.dumps({"ok": True, "drawing": [1]}))
    monkeypatch.setattr(chartprocess, "MAX_REUSED_BYTES", 2 * size, raising=False)
    with chartprocess.reuse_drawings():
        assert [_draw(m)["drawing"] for m in "abc"] == [[1], [2], [3]]
        assert _draw("c")["drawing"] == [3] and _draw("b")["drawing"] == [2]
        assert _draw("a")["drawing"] == [4]  # the oldest was given up
        monkeypatch.setattr(chartprocess, "MAX_REUSED_BYTES", size - 1, raising=False)
        assert [_draw("d")["drawing"], _draw("d")["drawing"]] == [[5], [6]]  # too big to keep


def test_two_requests_at_once_do_not_see_each_other(worker):
    both_drawn = threading.Barrier(2, timeout=10)
    seen = []

    def request():
        with chartprocess.reuse_drawings():
            first = _draw()["drawing"]
            both_drawn.wait()
            seen.append((first, _draw()["drawing"]))

    threads = [threading.Thread(target=request) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(seen) == [([1], [1]), ([2], [2])]


def test_a_soft_save_draws_each_distinct_chart_once(project, monkeypatch):
    client, _ = project
    file, page = import_origin_page(client, "iris.opju", (FIXTURES / "iris.opju").read_bytes())
    edits = [
        *page["overrides"],
        dict(gid="axes_0.lines_1", prop="color", value="#985691"),
        dict(gid="axes_0", prop="spine_color", value="#336699"),
    ]
    hot = _render(client, page["chart"], edits, file=file)
    asked, drawn = [], []
    run, acquire = chartprocess.run_request, pool.acquire_chart

    def counted(root, request, *, timeout):
        if "model" in request:
            asked.append(chartwire.json_bytes(request, chartwire.MAX_REQUEST_BYTES))
        return run(root, request, timeout=timeout)

    def watched(root):
        hot_worker = acquire(root)

        class Watched:
            def __getattr__(self, name):
                return getattr(hot_worker, name)

            def chart_request(self, request, timeout):
                if "model" in request:
                    drawn.append(chartwire.json_bytes(request, chartwire.MAX_REQUEST_BYTES))
                return hot_worker.chart_request(request, timeout)

        return Watched()

    monkeypatch.setattr(chartprocess, "run_request", counted)
    monkeypatch.setattr(pool, "acquire_chart", watched)
    response = post_origin_copy(client, file, page, chart=page["chart"], patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    # The search asks for 24 drawings of only 6 different charts.
    assert (len(asked), len(drawn), len(set(asked))) == (24, 6, 6)


def test_a_worker_that_breaks_down_before_the_search_loses_no_change(project, monkeypatch):
    """The strict save and the first try can both fail for a passing reason; the search asks again."""
    client, _ = project
    file, page = import_origin_page(client, "iris.opju", (FIXTURES / "iris.opju").read_bytes())
    edits = [*page["overrides"], dict(gid="axes_0.lines_1", prop="color", value="#985691")]
    hot = _render(client, page["chart"], edits, file=file)
    run, tries, searching = chartprocess.run_request, [], []

    class Isolation(originsoftsave.Isolation):
        def __init__(self, *args, **kwargs):
            searching.append(True)
            super().__init__(*args, **kwargs)

    def plan(*args, _plan=originsave._plan_origin_page):
        tries.append(True)
        return _plan(*args)

    broken = []

    def unsteady(root, request, *, timeout):
        # Once per try to save, and never again after the search has begun.
        if "model" in request and not searching and len(broken) < len(tries):
            broken.append(True)
            raise pool.WorkerError("the worker stopped", code="worker_died")
        return run(root, request, timeout=timeout)

    monkeypatch.setattr(originsoftsave, "Isolation", Isolation)
    monkeypatch.setattr(originsave, "_plan_origin_page", plan)
    monkeypatch.setattr(chartprocess, "run_request", unsteady)
    response = post_origin_copy(client, file, page, chart=page["chart"], patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    assert searching and len(broken) >= 2
    assert not response.get_json().get("not_saved"), response.get_json()["not_saved"]
