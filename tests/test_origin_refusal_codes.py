"""No Origin save refusal may cost the whole copy unless this file says it may.

Every ``origin_copy_*`` code belongs to one of three lists. A new code that is in
none of them fails the gate below, so it cannot quietly refuse a whole file.
"""

import ast
import re
from pathlib import Path

import pytest

from support.origin_http import assert_saved_or_listed, read_origin_copy
from tavotto import app as m
from tavotto.engine import assetimport, originchart, origintext, originwrite
from test_chart_native_api import _render
from test_origin_annotations_http import _iris_with_note
from test_origin_soft_save import (
    FIXTURES,
    IRIS,
    _assert_nothing_silent,
    _missed,
    _page,
    _patch,
    _reopen,
    _save,
    _shown,
    _values,
    project,
)

__all__ = ["project"]

SOURCE = Path(m.__file__)

# The panel is updated first and saved next; asked again, the copy is noted.
CONFIRM = {
    f"origin_copy_{name}"
    for name in (
        "annotation_layout",
        "axis_font",
        "axis_layout",
        "axis_points",
        "column_styles",
        "drawing_layout",
        "layer_captions",
        "legend_frame",
        "legend_layout",
        "legend_size",
        "legend_title",
        "minor_step",
        "scale_tick_length",
        "scale_tick_width",
        "scale_ticks",
        "sector_labels",
        "sector_size",
        "symbol_layout",
        "text_opacity",
        "title_layout",
        "title_position",
        "viewport",
    )
}
# The change is left out of the copy and listed.
NOTED = {f"origin_copy_{name}" for name in ("shared_conflict", "layer_scope", "axis_reverse")}
# Still an error: the request or the original file is unusable ("unavailable" also
# covers a change that cannot be written, which is noted), another page is being
# drawn or edited, no page could be redrawn (retry), or the wrapper around a page's own code.
ALLOWED = {
    f"origin_copy_{name}"
    for name in (
        "unavailable",
        "page_failed",
        "page_unready",
        "page_failed_render",
        "document_changed",
    )
}


def _codes_in_source() -> set:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    codes = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.fullmatch(r"origin_copy_[a-z_]+", node.value)
    }
    codes |= {code for code in assetimport.ERRORS if code.startswith("origin_copy_")}
    top_bar = SOURCE.parents[2] / "web/src/components/TopBar.tsx"
    # Every quoted code: the client also picks one with a conditional expression.
    codes |= set(re.findall(r"'(origin_copy_[a-z_]+)'", top_bar.read_text(encoding="utf-8")))
    return codes


def test_every_refusal_code_is_classified():
    assert not (CONFIRM & NOTED or CONFIRM & ALLOWED or NOTED & ALLOWED)
    assert _codes_in_source() == CONFIRM | NOTED | ALLOWED


REFUSED = ("axes_0.lines_1", "color")
KEPT = ("axes_0", "xlim")
EDITS = [_patch(*REFUSED, "#985691"), _patch(*KEPT, [4, 9])]


def _asks_for(patches, value="#985691"):
    return any((p["gid"], p["prop"]) == REFUSED and p["value"] == value for p in patches)


def _refuse_in_planner(monkeypatch, error):
    plan = originwrite.plan_records

    def refusing(*args, **kwargs):
        if _asks_for(args[4]):
            raise error
        return plan(*args, **kwargs)

    monkeypatch.setattr(originwrite, "plan_records", refusing)


def _assert_only_the_refused_change_is_missing(client, response):
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    assert REFUSED in _missed(result)
    assert KEPT not in _missed(result)
    _, cold = _reopen(client, read_origin_copy(result))
    assert _values(cold["manifest"])[KEPT] == [4, 9]


ERRORS = {
    "origin_copy_shared_conflict": originwrite.SharedRecordConflict("shared"),
    "origin_copy_layer_scope": originwrite.LayerScopeError("scope"),
    "origin_copy_axis_reverse": originwrite.AxisReverseError("x"),
    "format": originwrite.OriginFormatError("unreadable"),
    "value": ValueError("value"),
    "overflow": OverflowError("overflow"),
    "runtime": RuntimeError("runtime"),
    "key": KeyError("key"),
    "index": IndexError("index"),
    "type": TypeError("type"),
}


@pytest.mark.parametrize("kind", ERRORS)
def test_a_change_the_writer_refuses_is_left_out_and_listed(project, monkeypatch, kind):  # noqa: F811
    assert NOTED <= ERRORS.keys()
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)
    _refuse_in_planner(monkeypatch, ERRORS[kind])
    _assert_only_the_refused_change_is_missing(
        client, client.post("/api/assets/origin-copy", json=body)
    )


def _ask_first(monkeypatch, code, params):
    plan = m._plan_origin_page

    def asking(body, pages, **drawn):
        if _asks_for(body.get("patches", [])) or _asks_for(body.get("patches", []), "#123456"):
            return m._import_error(code, 409, params)
        return plan(body, pages, **drawn)

    monkeypatch.setattr(m, "_plan_origin_page", asking)
    monkeypatch.setattr(m, "_ORIGIN_PROMPTS", {})


@pytest.mark.parametrize("code", sorted(CONFIRM))
def test_a_suggestion_that_is_asked_again_ends_in_a_noted_copy(project, monkeypatch, code):  # noqa: F811
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)
    _ask_first(monkeypatch, code, {"patches": [_patch(*REFUSED, "#123456")]})
    # A suggestion that never resolves is no longer offered once tried; this is
    # about the rule for one that was offered and asked again.
    monkeypatch.setattr(m, "_origin_offer_is_written", lambda *args: True)
    first = client.post("/api/assets/origin-copy", json=body)
    assert (first.status_code, first.get_json()["code"]) == (409, code)
    body, _ = _shown(client, page, [*EDITS, *first.get_json()["params"]["patches"]])
    _assert_only_the_refused_change_is_missing(
        client, client.post("/api/assets/origin-copy", json=body)
    )


# These suggestions change the panel's chart, not its patches.
MODEL_SUGGESTIONS = {
    "origin_copy_annotation_layout": {"axes": {}},
    "origin_copy_axis_layout": {"axes": {}, "scales": {}},
    "origin_copy_drawing_layout": {"axes": []},
    "origin_copy_sector_labels": {"labels": {}},
    "origin_copy_symbol_layout": {"symbols": {}},
    "origin_copy_title_layout": {"axes": {}},
}


@pytest.mark.parametrize("code", MODEL_SUGGESTIONS)
def test_an_accepted_chart_suggestion_that_is_asked_again_ends_in_a_noted_copy(
    project,  # noqa: F811
    monkeypatch,
    code,
):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)
    model = body["chart"]["model"]
    axes = [{**model["axes"][0], "xlabel": "Sepal"}, *model["axes"][1:]]
    suggested = {**body["chart"], "model": {**model, "axes": axes}}
    # Every chart suggestion carries the redrawn chart it asks the panel to adopt.
    _ask_first(monkeypatch, code, {**MODEL_SUGGESTIONS[code], "chart": suggested, "patches": []})
    first = client.post("/api/assets/origin-copy", json=body)
    assert (first.status_code, first.get_json()["code"]) == (409, code)
    # Saving again without accepting asks again.
    again = client.post("/api/assets/origin-copy", json=body)
    assert (again.status_code, again.get_json()["code"]) == (409, code)
    # Accepting redraws the panel with another chart.
    accepted = {**body, "chart": suggested}
    hot = _render(client, accepted["chart"], accepted["patches"], file=page["id"])
    accepted["chart_revision"] = hot["chart_revision"]
    response = client.post("/api/assets/origin-copy", json=accepted)
    assert response.status_code == 201, response.get_json()


# A suggestion with nothing to adopt leaves the panel no way forward, so it must not
# stand between the user and the copy.
@pytest.mark.parametrize("code", MODEL_SUGGESTIONS)
def test_a_suggestion_with_nothing_to_accept_saves_straight_away(
    project,  # noqa: F811
    monkeypatch,
    code,
):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)
    _ask_first(monkeypatch, code, MODEL_SUGGESTIONS[code])
    response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()


# Several real suggestions redraw through fields of their own instead of a chart.
def test_a_suggestion_without_a_chart_that_was_adopted_is_not_asked_forever(
    project,  # noqa: F811
    monkeypatch,
):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)
    code = "origin_copy_sector_labels"
    _ask_first(monkeypatch, code, {"labels": {"plot1": {"visible": True}}})
    first = client.post("/api/assets/origin-copy", json=body)
    assert (first.status_code, first.get_json()["code"]) == (409, code)
    model = body["chart"]["model"]
    axes = [{**model["axes"][0], "xlabel": "Sepal"}, *model["axes"][1:]]
    accepted = {**body, "chart": {**body["chart"], "model": {**model, "axes": axes}}}
    hot = _render(client, accepted["chart"], accepted["patches"], file=page["id"])
    accepted["chart_revision"] = hot["chart_revision"]
    response = client.post("/api/assets/origin-copy", json=accepted)
    assert response.status_code == 201, response.get_json()


@pytest.mark.parametrize(
    "damage",
    [
        {"pages": []},
        {"origin_source": None},
        {"origin_source": {"sha256": "0" * 64}},  # the archived original is gone
    ],
    ids=["no-page", "no-source", "missing-original"],
)
def test_an_unusable_request_or_original_is_still_an_error(project, damage):  # noqa: F811
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)
    body = damage if "pages" in damage else {**body, **damage}
    response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 409
    assert response.get_json()["code"] in ALLOWED


def test_a_copy_that_cannot_be_written_to_disk_is_still_an_error(project, monkeypatch):  # noqa: F811
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)

    def full(*args, **kwargs):
        raise OSError(28, "full")

    monkeypatch.setattr(m.engine_atomicio, "write_bytes_if_absent", full)
    response = client.post("/api/assets/origin-copy", json=body)
    assert (response.status_code, response.get_json()["code"]) == (507, "asset_import_disk_full")


# One change each on projects a sweep over every earlier import picked as typical: a size
# Origin cannot hold, a line width, and an edge that drags its partner along.
SAMPLES = {
    "fractional-tick-size": ("originlab/YSharedDoubleX.opju", "axes_1.xticks", "fontsize", 22.5),
    "curve-width": ("originlab/gStackedLines.opju", "axes_0.lines_3", "linewidth", 3.0),
    "tick-length": ("originlab/BoxNWidth.opju", "axes_0.xticks", "length", 10),
}


@pytest.mark.parametrize("case", SAMPLES)
def test_one_change_never_refuses_the_copy_or_differs_silently(project, case):  # noqa: F811
    client, _ = project
    name, gid, prop, value = SAMPLES[case]
    page = _page(client, (FIXTURES / name).read_bytes(), Path(name).name)
    body, hot = _shown(client, page, [_patch(gid, prop, value)])
    response = client.post("/api/assets/origin-copy", json=body)
    if case == "fractional-tick-size":
        # A size Origin cannot hold is shown to the user before anything is written.
        assert response.status_code == 409, response.get_json()
        assert response.get_json()["code"] == "origin_copy_axis_font"
        offered = response.get_json()["params"]["patches"]
        (rounded,) = [p["value"] for p in offered if (p["gid"], p["prop"]) == (gid, prop)]
        assert rounded != value
        body, hot = _shown(client, page, offered)
        response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    _assert_nothing_silent(client, result, hot, body["patches"])


def _assert_every_value_is_asked_for_or_original(client, raw, name, result, hot, listed_only=True):
    """A copy may miss a change. It never holds a value nobody asked for."""
    _, cold = _reopen(client, read_origin_copy(result), name="copy-" + name)
    _, untouched = _reopen(client, raw, name="untouched-" + name)
    shown, saved, base = (_values(s["manifest"]) for s in (hot, cold, untouched))
    third = {
        key: (base.get(key), shown.get(key), saved.get(key))
        for key in shown.keys() | saved.keys() | base.keys()
        if saved.get(key) not in (shown.get(key), base.get(key))
    }
    assert not third
    lost = {key for key in shown if saved.get(key) != shown[key]}
    assert lost <= _missed(result)


# A fraction puts a percentage run around a title Origin fills from the worksheet; the
# run is not read back, so every title and the tick sizes used to come out changed.
def test_a_title_size_that_cannot_be_written_does_not_damage_the_copy(project):  # noqa: F811
    client, _ = project
    raw = (FIXTURES / "originlab/BoxNWidth.opju").read_bytes()
    page = _page(client, raw, "box.opju")
    edits = [
        _patch("axes_0.xlabel", "fontsize", 27.5),
        _patch("axes_0.xlabel", "color", "#985691"),
    ]
    body, hot = _shown(client, page, edits)
    response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    _assert_every_value_is_asked_for_or_original(client, raw, "box.opju", response.get_json(), hot)


def test_a_title_with_a_fractional_size_reads_its_worksheet_name_back(project):  # noqa: F811
    client, _ = project
    raw = (FIXTURES / "originlab/BoxNWidth.opju").read_bytes()
    page = _page(client, raw, "box.opju")
    body, _ = _shown(client, page, [_patch("axes_0.xlabel", "fontsize", 27.5)])
    result = _save(client, body)
    _, cold = _reopen(client, read_origin_copy(result), name="copy.opju")
    values = _values(cold["manifest"])
    assert values["axes_0.xlabel", "text"] == "Product"
    if ("axes_0.xlabel", "fontsize") not in _missed(result):
        assert values["axes_0.xlabel", "fontsize"] == 27.5


# Emptying the one enlarged line of a note used to refuse the whole copy.
@pytest.mark.parametrize(
    ("native", "words"),
    [(r"\p150(alpha)|beta", "\nbeta"), (r"alpha|\p150(beta)|delta", "alpha\n\ndelta")],
    ids=["first", "middle"],
)
def test_emptying_an_enlarged_note_line_saves_the_copy(project, native, words):  # noqa: F811
    client, _ = project
    raw = _iris_with_note(native.replace("|", "\r\n"))
    page = _page(client, raw, "note.opju")
    body, hot = _shown(client, page, [_patch("fig.texts_0", "text", words)])
    response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    _, cold = _reopen(client, read_origin_copy(result), name="copy.opju")
    if ("fig.texts_0", "text") in _missed(result):
        assert read_origin_copy(result) == raw
    else:
        assert _values(cold["manifest"])["fig.texts_0", "text"] == words


def _box_with_title(client, monkeypatch, native):
    """BoxNWidth with its worksheet-named X title stored as ``native``.

    The project names no X title of its own and its records are compressed, so the
    product's writer stores one, with the formula it composes replaced.
    """
    raw = (FIXTURES / "originlab/BoxNWidth.opju").read_bytes()
    page = _page(client, raw, "box.opju")
    body, _ = _shown(client, page, [_patch("axes_0.xlabel", "fontsize", 27.5)])
    with monkeypatch.context() as mp:
        edited = origintext.edited

        def composed(text, base, changes):
            _, size = edited(text, base, changes)
            return native.encode(), size

        mp.setattr(origintext, "edited", composed)
        # Planned and applied without the save's own comparison against the preview.
        with m.app.test_request_context():
            plan = m._plan_origin_page(body, originchart.ProjectPages(raw))
    combined = originwrite.ProjectEdits()
    combined.include(plan.edits)
    saved = combined.apply(raw)
    assert native.encode() in saved
    return saved


# A user can format the series-name title in Origin itself. The wrapper must neither
# show the formula nor change anything else the page reads.
@pytest.mark.parametrize(
    "wrapper",
    [r"\p110({})", r"\b({})", r"\i({})", r"\c4({})", r"\u({})", r"\+({})", r"\b(\i({}))"],
    ids=["size", "bold", "italic", "colour", "underline", "superscript", "nested"],
)
def test_a_formatted_series_title_is_read_as_its_worksheet_name(
    project,  # noqa: F811
    monkeypatch,
    wrapper,
):
    client, _ = project
    raw = (FIXTURES / "originlab/BoxNWidth.opju").read_bytes()
    plain = _values(_reopen(client, raw, name="plain.opju")[1]["manifest"])
    wrapped = _box_with_title(client, monkeypatch, wrapper.format("%(?Y,@LH0)"))
    asset, state = _reopen(client, wrapped, name="wrapped.opju")
    values = _values(state["manifest"])
    title = values["axes_0.xlabel", "text"]
    assert "%(" not in title and "Product" in title
    if wrapper.startswith((r"\u", r"\+")):
        omissions = originchart.import_page(wrapped, m._chart_engine_identity())[3]
        assert "axis_format" in omissions
    changed = {
        key
        for key in plain.keys() | values.keys()
        if plain.get(key) != values.get(key) and key[0] != "axes_0.xlabel"
    }
    assert not changed


# The four pages where a size Origin cannot hold put a value nobody asked for in the copy.
@pytest.mark.parametrize(
    ("name", "gid", "size"),
    [
        ("originlab/BoxNWidth.opju", "axes_0.xlabel", 27.5),
        ("originlab/PolarHeatmap.opju", "axes_0.xticks", 19.5),
        ("originlab/CircularRadar.opju", "axes_0.yticks", 21.5),
        ("originlab/pColormapLine.opju", "axes_0.yticks", 23.5),
    ],
    ids=["box", "polar-heatmap", "circular-radar", "colormap-line"],
)
def test_a_copy_holds_only_asked_for_or_original_values(project, name, gid, size):  # noqa: F811
    client, _ = project
    raw = (FIXTURES / name).read_bytes()
    page = _page(client, raw, Path(name).name)
    body, hot = _shown(client, page, [_patch(gid, "fontsize", size)])
    response = client.post("/api/assets/origin-copy", json=body)
    if response.status_code == 409:
        body, hot = _shown(client, page, response.get_json()["params"]["patches"])
        response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    _assert_every_value_is_asked_for_or_original(
        client, raw, Path(name).name, response.get_json(), hot
    )


# A project stores how many parts a major interval is cut into, never "automatic". So
# automatic minor ticks are written as the count the preview draws: the copy reopens
# as that fixed interval, drawn exactly like the preview. It is not listed as unwritten:
# the picture is byte for byte the preview's, and only the spelling of the setting differs.
@pytest.mark.parametrize(
    ("name", "query", "step"),
    [
        ("markup/multiline-markup.opju", {"page": "Nest"}, 5),
        ("originlab/Notch.opju", {}, 0.05),
        ("originlab/gStackedLines.opju", {}, 200),
    ],
    ids=["nest", "notch", "stacked-lines"],
)
def test_automatic_minor_ticks_are_stored_as_the_ticks_shown(project, name, query, step):  # noqa: F811
    client, _ = project
    raw = (FIXTURES / name).read_bytes()
    page = _page(client, raw, "auto.opju", **query)
    body, hot = _shown(client, page, [_patch("axes_0.yticks", "minor_mode", "auto")])
    result = _save(client, body)
    assert "not_saved" not in result
    _, cold = _reopen(client, read_origin_copy(result), name="copy.opju", **query)
    values = _values(cold["manifest"])
    assert values["axes_0.yticks", "minor_mode"] == "step"
    assert values["axes_0.yticks", "minor_step"] == pytest.approx(step)
    strip = re.compile(r"tvsrc_\w+")
    assert strip.sub("", cold["svg"]) == strip.sub("", hot["svg"])


# Moving a depth axis title is not something the project can take. It is listed, and
# the other change on the page is still written.
def test_a_moved_depth_axis_title_is_listed_and_the_rest_is_saved(project):  # noqa: F811
    client, _ = project
    raw = (FIXTURES / "originlab/waterfallinset.opju").read_bytes()
    page = _page(client, raw, "fall.opju")
    base = _shown(client, page)[1]
    title = next(e for e in base["manifest"]["elements"] if e["gid"] == "fig.texts_1")
    x, y = title["bbox"][:2]
    body, hot = _shown(
        client,
        page,
        [
            _patch("fig.texts_1", "pos_frac", [x + 0.03, y + 0.02]),
            _patch("axes_0.xlabel", "fontsize", 33),
        ],
    )
    result = _save(client, body)
    _, cold = _reopen(client, read_origin_copy(result), name="copy.opju")
    assert assert_saved_or_listed(hot, base, cold, result["not_saved"]) == [
        ("fig.texts_1", "pos_frac", "unsupported")
    ]
    assert _values(cold["manifest"])["axes_0.xlabel", "fontsize"] == 33


# Hiding a curve and restacking it have no form in this project: both are listed, and
# the other change on the page is still written.
def test_a_hidden_and_a_restacked_curve_are_listed_and_the_rest_is_saved(project):  # noqa: F811
    client, _ = project
    raw = (FIXTURES / "originlab/gLineSymbol.opju").read_bytes()
    page = _page(client, raw, "symbols.opju", page="Graph1")
    base = _shown(client, page)[1]
    zorder = _values(base["manifest"])["axes_0.lines_0", "zorder"]
    body, hot = _shown(
        client,
        page,
        [
            _patch("axes_0.lines_1", "visible", False),
            _patch("axes_0.lines_0", "zorder", zorder + 5),
            _patch("axes_0.xlabel", "color", "#ff0000"),
        ],
    )
    result = _save(client, body)
    _, cold = _reopen(client, read_origin_copy(result), name="copy.opju", page="Graph1")
    assert assert_saved_or_listed(hot, base, cold, result["not_saved"]) == [
        ("axes_0.lines_0", "zorder", "unsupported"),
        ("axes_0.lines_1", "visible", "unsupported"),
    ]
    assert _values(cold["manifest"])["axes_0.xlabel", "color"] == "#ff0000"


# The text at the end of a curve can be dragged, and no project can store where to:
# the move is listed and the other change on the page is still written.
@pytest.mark.parametrize("name", ["gStackedLines", "xrdpdf", "OffsetStackArea"])
def test_a_dragged_end_label_is_listed_and_the_rest_is_saved(project, name):  # noqa: F811
    client, _ = project
    raw = next(FIXTURES.rglob(f"{name}.opju")).read_bytes()
    query = {"page": "Graph2"} if name == "OffsetStackArea" else {}
    page = _page(client, raw, "labels.opju", **query)
    base = _shown(client, page)[1]
    label = next(e for e in base["manifest"]["elements"] if e["gid"] == "axes_0.texts_0")
    x, y = label["anchor"]
    body, hot = _shown(
        client,
        page,
        [
            _patch("axes_0.texts_0", "pos_frac", [x - 0.05, y - 0.04]),
            _patch("axes_0.xlabel", "color", "#ff0000"),
        ],
    )
    result = _save(client, body)
    _, cold = _reopen(client, read_origin_copy(result), name="copy.opju", **query)
    assert assert_saved_or_listed(hot, base, cold, result["not_saved"]) == [
        ("axes_0.texts_0", "pos_frac", "unsupported")
    ]
    assert _values(cold["manifest"])["axes_0.xlabel", "color"] == "#ff0000"
