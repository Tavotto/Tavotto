"""Origin 2027 ends an inline run with its line: styled multiline labels repeat it per line."""

import re
from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from tavotto.engine import originchart, origintext, originwrite
from tavotto.engine.opju import OriginFormatError
from test_chart_native_api import _render, project as _native_project

project = _native_project
PIE = Path(__file__).parent / "fixtures/origin/originlab/PieCat.opju"
SUNBURST = PIE.with_name("csunburst.opju")


@pytest.mark.parametrize(
    "style",
    [{"weight": "bold"}, {"style": "italic"}, {"color": "#FF0000", "weight": "bold"}],
    ids=["bold", "italic", "bold-red"],
)
def test_each_line_gets_its_own_run_and_reads_back(style):
    native = origintext.formatted("alpha (1)\r\n$(p,.1*)%\r\n\r\nbeta", style, (150,)).decode()
    for line in native.split("\r\n"):
        assert not line or (line.startswith("\\") and line.endswith(")"))
    label = origintext.parse(native)
    assert (label.text, label.style, label.percentages) == (
        "alpha (1)\r\n$(p,.1*)%\r\n\r\nbeta",
        style,
        (150,),
    )


@pytest.mark.parametrize("native", ["\\i(alpha\r\nbeta)", "\\b(\\i(alpha\nbeta))"])
def test_a_run_around_two_lines_is_not_read_as_styling_both(native):
    with pytest.raises(OriginFormatError):
        origintext.parse(native)
    assert origintext.inline_caption(native, 0) is None


def test_a_line_whose_parentheses_would_close_the_run_early_is_refused():
    with pytest.raises(OriginFormatError, match="Unbalanced"):
        origintext.formatted("1) first", {"style": "italic"}, ())
    assert origintext.formatted("1) first", {}, ()) == b"1) first"


@pytest.mark.parametrize(
    ("prop", "value", "run"), [("weight", "bold", "b"), ("style", "italic", "i")]
)
def test_a_two_line_sector_label_is_written_one_run_per_line(project, prop, value, run):
    client = project[0]
    response = client.post("/api/assets/import?name=pie.opju", data=PIE.read_bytes())
    assert response.status_code == 201, response.get_json()
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    gid = "axes_0.sector_label_12"
    patches = [e for e in opened["overrides"] if (e["gid"], e["prop"]) != (gid, prop)]
    patches.append({"gid": gid, "prop": prop, "value": value})
    hot = _render(client, opened["chart"], patches, file=file)
    saved = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    data = read_origin_copy(saved.get_json())
    assert f"\\{run}(%(c$))\r\n\\{run}($(p,.1*)%)".encode() in data
    again = client.post("/api/assets/import?name=pie2.opju", data=data).get_json()
    scene = _render(
        client,
        again["imported_chart"]["chart"],
        again["imported_chart"]["overrides"],
        file=again["id"],
    )
    element = next(e for e in scene["manifest"]["elements"] if e["gid"] == gid)
    assert next(f["value"] for f in element["editable"] if f["prop"] == prop) == value


def test_replacing_a_per_line_styled_caption_keeps_the_style():
    source = SUNBURST.read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(source, "Graph1")
    locations = {}
    notes = originchart._texts(source, layer, stop, locations, {})
    span = locations["PIE_1"][0]
    record = source[slice(*span)]
    before = notes["PIE_1"][0].encode()
    for after in (rb"\b(%(c$))" + b"\r\n" + rb"\b(two)", b"three\r\nfour"):
        record = originwrite._rewrite_text(record, {(0, len(before)): after})
        before = after
    assert rb"\b(three)" + b"\r\n" + rb"\b(four)" in record


@pytest.mark.parametrize("newline", ["", "\r\n\\f:Times New Roman(beta)"], ids=["one-line", "two"])
def test_new_wording_keeps_a_font_set_on_the_whole_caption(newline):
    source = SUNBURST.read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(source, "Graph1")
    locations = {}
    notes = originchart._texts(source, layer, stop, locations, {})
    record = source[slice(*locations["PIE_1"][0])]
    native = ("\\f:Times New Roman(alpha)" + newline).encode()
    record = originwrite._rewrite_text(record, {(0, len(notes["PIE_1"][0].encode())): native})
    words = b"new\r\nwords" if newline else b"new"
    record = originwrite._rewrite_text(record, {(0, len(native)): words})
    expected = b"\r\n".join(b"\\f:Times New Roman(" + w + b")" for w in words.split(b"\r\n"))
    assert expected in record


MARKUP = Path(__file__).parent / "fixtures/origin/markup/multiline-markup.opju"


def _note(client, page, text="alpha\nbeta)"):
    response = client.post(
        f"/api/assets/import?name=markup.opju&page={page}", data=MARKUP.read_bytes()
    )
    assert response.status_code == 201, response.get_json()
    imported = response.get_json()["imported_chart"]
    items = imported["chart"]["model"]["texts"]
    gid = next(
        e["gid"] for e in imported["overrides"] if e["prop"] == "text" and e["value"] == text
    )
    return response.get_json()["id"], imported, gid, items[int(gid.rpartition("_")[2])]


@pytest.mark.parametrize(
    ("page", "run"),
    [
        ("Italic", {"style": "italic"}),
        ("Bold", {"weight": "bold"}),
        ("Color", {"color": "#00FF00"}),
        ("Size", {"scale": 1.5}),
        ("Font", {"family": "Courier New"}),
        ("Nest", {"weight": "bold", "style": "italic"}),
    ],
)
def test_the_styled_first_line_is_drawn_in_its_own_style(project, page, run):
    text = "alpha\nbeta))" if page == "Nest" else "alpha\nbeta)"
    *_, item = _note(project[0], page, text)
    assert item["runs"]["lines"] == [[{"text": "alpha", **run}], [{"text": text[6:]}]]


@pytest.mark.parametrize("page", "Italic Bold Color Size Font Nest Under Paren".split())
def test_no_page_reports_formatting_that_was_left_out(page):
    _, _, _, diagnostics = originchart.import_page(
        MARKUP.read_bytes(), {"tavotto": "t", "matplotlib": "t", "numpy": "t"}, page=page
    )
    assert "text_appearance" not in diagnostics


def test_a_new_size_on_a_mixed_note_reopens_as_it_was_drawn(project):
    client = project[0]
    file, opened, gid, _ = _note(client, "Size")
    patches = [e for e in opened["overrides"] if (e["gid"], e["prop"]) != (gid, "fontsize")]
    patches.append({"gid": gid, "prop": "fontsize", "value": 40})
    hot = _render(client, opened["chart"], patches, file=file)
    saved = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    again = client.post(
        "/api/assets/import?name=again.opju&page=Size", data=read_origin_copy(saved.get_json())
    ).get_json()
    cold = _render(
        client,
        again["imported_chart"]["chart"],
        again["imported_chart"]["overrides"],
        file=again["id"],
    )
    # The source identifiers name the file, which the copy changed.
    assert re.sub(r"tvsrc_\w+", "", hot["svg"]) == re.sub(r"tvsrc_\w+", "", cold["svg"])


@pytest.mark.parametrize(("text", "italic"), [("gamma\ndelta)", True), ("gamma", False)])
def test_new_words_keep_the_line_styles_only_while_the_lines_match(project, text, italic):
    client = project[0]
    file, opened, gid, _ = _note(client, "Italic")
    patches = [e for e in opened["overrides"] if (e["gid"], e["prop"]) != (gid, "text")]
    patches.append({"gid": gid, "prop": "text", "value": text})
    svg = _render(client, opened["chart"], patches, file=file)["svg"]
    element = re.search(r"<text [^>]*>gamma</text>", svg)[0]
    assert ("italic" in element) is italic


def test_a_new_weight_on_a_mixed_note_is_refused_at_save(project):
    client = project[0]
    file, opened, gid, _ = _note(client, "Italic")
    patches = [*opened["overrides"], {"gid": gid, "prop": "weight", "value": "bold"}]
    hot = _render(client, opened["chart"], patches, file=file)
    saved = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert saved.status_code >= 400


@pytest.mark.parametrize(
    ("native", "runs"),
    [
        (
            "\\g(a)-\\b(Fe)\\-(2)O\\-(3)",
            [{"text": "α-"}, {"text": "Fe", "weight": "bold"}, {"text": "₂O₃"}],
        ),
        ("10\\+(3) \\i(k)", [{"text": "10³ "}, {"text": "k", "style": "italic"}]),
        ("\\i(\\g(m)m)", [{"text": "μm", "style": "italic"}]),
    ],
)
def test_scripts_and_greek_keep_their_run_styles(native, runs):
    assert origintext.inline_runs(native, 0) == ([runs], 100)


def test_an_unverified_command_is_not_shown_as_text():
    assert not origintext.has_commands("\\l(1) %(1) \\(40)")
    assert origintext.has_commands("\\ad(x)")
    assert origintext.inline_caption("\\ad(x)", 0) is None
