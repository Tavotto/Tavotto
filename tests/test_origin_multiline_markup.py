"""Origin 2027 ends an inline run with its line: styled multiline labels repeat it per line."""

import base64
import io
import json
import re
from contextlib import nullcontext
from pathlib import Path

import pytest

from support.origin_http import assert_saved_or_listed, post_origin_copy, read_origin_copy
from tavotto.engine import chartprofile, originchart, origintext, originwrite, svgchart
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


def _note(client, page, text="alpha\nbeta)", sample=MARKUP):
    response = client.post(
        f"/api/assets/import?name=markup.opju&page={page}", data=sample.read_bytes()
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


@pytest.mark.parametrize(("text", "italic"), [("gamma\ndelta)", True), ("gamma", False)])
def test_new_words_keep_the_line_styles_only_while_the_lines_match(project, text, italic):
    client = project[0]
    file, opened, gid, _ = _note(client, "Italic")
    patches = [e for e in opened["overrides"] if (e["gid"], e["prop"]) != (gid, "text")]
    patches.append({"gid": gid, "prop": "text", "value": text})
    svg = _render(client, opened["chart"], patches, file=file)["svg"]
    element = re.search(r"<text [^>]*>gamma</text>", svg)[0]
    assert ("italic" in element) is italic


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


RICH = MARKUP.with_name("rich-notes.opju")
ENGINE = {"tavotto": "t", "matplotlib": "t", "numpy": "t"}


@pytest.mark.parametrize(
    ("page", "drawn"),
    [
        (
            "Words",
            [
                [("Sample", "bold"), (" ", None), ("n", "italic"), (" = 5", None)],
                [("an ", None), ("under", "underline"), (" word", None)],
            ],
        ),
        (
            "Inks",
            [
                [("red", "#FF0000"), (" and ", None), ("blue", "#0000FF")],
                [("Big", 1.5), (" small", None)],
            ],
        ),
    ],
)
def test_common_mixed_notes_keep_each_run(page, drawn):
    _, chart, _, diagnostics = originchart.import_page(RICH.read_bytes(), ENGINE, page=page)
    found = [
        [
            (
                run["text"],
                run.get("weight")
                or run.get("style")
                or ("underline" if run.get("underline") else None)
                or run.get("color")
                or run.get("scale"),
            )
            for run in item["runs"]["lines"][0]
        ]
        for item in chart["model"]["texts"]
        if "runs" in item
    ]
    assert sorted(found, key=str) == sorted(drawn, key=str)
    assert "text_appearance" not in diagnostics


@pytest.mark.parametrize(
    ("source", "advances"),
    [
        # Measured on Origin 2027 at 36 pt and 300 dpi (150 px an em).
        ("X\r\na\\-(1)\r\nX", [165, 203]),
        ("X\r\na\\+(1)\r\nX", [187, 165]),
        ("a\\-(1)\r\nX\r\nX", [203, 165]),
        ("X\r\na\\-(1)b\\+(2)\r\nX", [187, 203]),
        ("a\\-(1)\r\na\\-(2)\r\nX", [203, 203]),
    ],
)
def test_a_script_opens_its_line_as_origin_does(source, advances):
    lines = [[{"text": "x"}]] * 3
    scripts = origintext.line_scripts(source)
    measured = origintext.line_pitch(lines, 150, scripts=scripts)
    assert measured == pytest.approx(advances, abs=1.5)


def test_the_editable_text_of_a_mixed_note_is_drawn_run_by_run(project):
    client = project[0]
    response = client.post("/api/assets/import?name=rich.opju&page=Words", data=RICH.read_bytes())
    assert response.status_code == 201, response.get_json()
    imported = response.get_json()["imported_chart"]
    svg = _render(client, imported["chart"], imported["overrides"], file=response.get_json()["id"])[
        "svg"
    ]
    element = re.search(r"<text [^>]*>Sample</text>", svg)[0]
    assert "font-weight: 700" in element


@pytest.mark.parametrize(
    ("sample", "page", "text", "status"),
    [
        (MARKUP, "Size", "alpha\nbeta)", 201),
        # Lines around a script follow the saved size, which the kept box cannot
        # confirm after replay: the size is saved and the changed picture is listed.
        (RICH, "Lines", "A\nα$_{1}$\nnote", None),
    ],
)
def test_a_new_size_on_a_mixed_note_reopens_or_is_refused(project, sample, page, text, status):
    client = project[0]
    file, opened, gid, _ = _note(client, page, text, sample)
    patches = [e for e in opened["overrides"] if (e["gid"], e["prop"]) != (gid, "fontsize")]
    patches.append({"gid": gid, "prop": "fontsize", "value": 40})
    hot = _render(client, opened["chart"], patches, file=file)
    saved = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    again = client.post(
        f"/api/assets/import?name=again.opju&page={page}", data=read_origin_copy(saved.get_json())
    ).get_json()
    cold = _render(
        client,
        again["imported_chart"]["chart"],
        again["imported_chart"]["overrides"],
        file=again["id"],
    )
    if status is None:
        # The list names the note that is drawn differently, and only that.
        base = _render(client, opened["chart"], opened["overrides"], file=file)
        listed = assert_saved_or_listed(hot, base, cold, saved.get_json()["not_saved"])
        assert listed == [(gid, "geometry", "mismatch")]
        element = next(e for e in cold["manifest"]["elements"] if e["gid"] == gid)
        size = {e["prop"]: e.get("value") for e in element["editable"]}
        assert size["fontsize"] == 40
        return
    # The source identifiers name the file, which the copy changed.
    assert re.sub(r"tvsrc_\w+", "", hot["svg"]) == re.sub(r"tvsrc_\w+", "", cold["svg"])


@pytest.mark.parametrize(
    "native",
    [
        b"\\b(alpha)\r\nbeta",
        b"\\i(alpha)\r\n\\c3(beta)",
        b"\\b(alpha)\r\n\\b(beta)",
        b"\\f:Times New Roman(alpha)\r\nbeta",
    ],
    ids=["one-bold-line", "two-formats", "shared", "one-font-line"],
)
def test_changing_one_line_leaves_the_other_lines_bytes(native):
    source = SUNBURST.read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(source, "Graph1")
    locations = {}
    notes = originchart._texts(source, layer, stop, locations, {})
    record = source[slice(*locations["PIE_1"][0])]
    record = originwrite._rewrite_text(record, {(0, len(notes["PIE_1"][0].encode())): native})
    first, second = native.split(b"\r\n")
    wanted = first + b"\r\n" + second.replace(b"beta", b"gamma")
    text = wanted.replace(b"\\b(", b"").replace(b"\\i(", b"").replace(b"\\c3(", b"")
    text = text.replace(b"\\f:Times New Roman(", b"")
    changed = originwrite._rewrite_text(record, {(0, len(native)): text.replace(b")", b"")})
    assert wanted + b"\x00" in changed


def test_unformatted_line_takes_a_literal_parenthesis():
    native = b"\\b(alpha)\r\nbeta"
    assert origintext.rewrapped(native.decode(), "alpha\r\n1) gamma") == b"\\b(alpha)\r\n1) gamma"
    with pytest.raises(origintext.OriginFormatError):
        origintext.rewrapped(native.decode(), "1) alpha\r\nbeta")


@pytest.mark.parametrize(
    "native",
    [b"alpha\r\nbeta", b"\\i(alpha)\r\n\\i(beta)", b"\\c3(alpha)\r\n\\c3(beta)"],
)
def test_bold_then_not_bold_returns_the_original_bytes(native):
    bold, size = origintext.edited(native, 20, {"weight": "bold"})
    assert bold != native
    assert origintext.edited(bold, size, {"weight": "normal"}) == (native, size)


def _reopen(client, saved, page="Paren"):
    copy = read_origin_copy(saved.get_json())
    response = client.post(f"/api/assets/import?name=again.opju&page={page}", data=copy)
    assert response.status_code == 201, response.get_json()
    return copy, response.get_json()["imported_chart"]


@pytest.mark.parametrize(
    "typed", [r"mass \b(before) x", r"\ad(x) kept", r"\f:Nope Face(z) y", r"\i(a) \b(b)"]
)
@pytest.mark.parametrize(
    "gid", ["fig.texts_0", "axes_0.xlabel", "axes_0.ylabel", "axes_0.legend.texts_0"]
)
def test_a_copy_with_typed_commands_is_never_left_unopenable(project, gid, typed):
    client = project[0]
    file, opened, *_ = _note(client, "Paren", "1 first)")
    patches = [e for e in opened["overrides"] if (e["gid"], e["prop"]) != (gid, "text")]
    patches.append({"gid": gid, "prop": "text", "value": typed})
    hot = _render(client, opened["chart"], patches, file=file)
    saved = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    # The preview draws typed commands as written while Origin would read them,
    # so a save may be refused. A copy that is handed out has to open.
    if saved.status_code == 201:
        _reopen(client, saved)


@pytest.mark.parametrize("new", ["plain words", "gamma\ndelta", "a\nb\nc"])
def test_a_note_given_another_number_of_lines_saves_and_reopens(project, new):
    client = project[0]
    file, opened, gid, _ = _note(client, "Italic")
    patches = [e for e in opened["overrides"] if (e["gid"], e["prop"]) != (gid, "text")]
    patches.append({"gid": gid, "prop": "text", "value": new})
    hot = _render(client, opened["chart"], patches, file=file)
    saved = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    _, again = _reopen(client, saved, "Italic")
    cold = _render(client, again["chart"], again["overrides"], file="again - Italic.svg")
    assert re.sub(r"tvsrc_\w+", "", hot["svg"]) == re.sub(r"tvsrc_\w+", "", cold["svg"])


@pytest.mark.parametrize("page", ["Italic", "Color", "Size", "Font", "Nest", "Under"])
@pytest.mark.parametrize(
    "prop,value", [("color", "#ff0000"), ("weight", "bold"), ("style", "italic")]
)
def test_a_whole_style_on_a_mixed_note_saves_and_reopens(project, page, prop, value):
    client = project[0]
    text = "alpha\nbeta))" if page == "Nest" else "alpha\nbeta)"
    file, opened, gid, _ = _note(client, page, text)
    patches = [e for e in opened["overrides"] if (e["gid"], e["prop"]) != (gid, prop)]
    patches.append({"gid": gid, "prop": prop, "value": value})
    hot = _render(client, opened["chart"], patches, file=file)
    saved = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    _reopen(client, saved, page)


def test_an_unreadable_command_opens_as_its_words_and_stays_in_the_file():
    raw = MARKUP.read_bytes()
    fields = {}
    _, _, edits, _ = originchart.import_page(raw, ENGINE, fields=fields, page="Paren")
    edit = dict(gid="fig.texts_0", prop="text", value=r"\ad(x) \i(kept)")
    scaffold = {
        "gid_roles": {"fig.texts_0": "text:note1"},
        "roles": {"text:note1": {"primary_gid": "fig.texts_0"}},
    }
    project = originwrite.prepare(raw, fields, scaffold, edits, [*edits, edit])
    _, chart, edits, notices = originchart.import_page(project, ENGINE, page="Paren")
    shown = {e["gid"]: e["value"] for e in edits if e["prop"] == "text"}
    assert shown["fig.texts_0"] == "x kept"
    assert "text_appearance" in notices
    assert rb"\ad(x) \i(kept)" in project


def test_line_spacing_that_cannot_be_worked_out_is_ordinary(monkeypatch):
    def unknown(source):
        raise OriginFormatError("Unresolved line positions around stacked scripts")

    monkeypatch.setattr(origintext, "line_scripts", unknown)
    _, chart, _, notices = originchart.import_page(MARKUP.read_bytes(), ENGINE, page="Italic")
    assert "text_appearance" in notices
    assert all(item["runs"]["pitch"] == pytest.approx([1.233]) for item in chart["model"]["texts"])


def _script_baselines(svg, text):
    """逐字排的上下标行的基线纵坐标：外层平移加上 ``tspan`` 自己的偏移。"""
    groups = re.findall(
        r'<g transform="translate\([\d.]+ ([\d.]+)\)"[^>]*>\s*<text[^>]*>(.*?)</text>', svg, re.S
    )
    return [
        float(y) + float(re.search(r'\by="(-?[\d.]+)"', body)[1])
        for y, body in groups
        if "".join(re.findall(r">([^<]*)</tspan>", body)) == text
    ]


def test_a_superscript_line_sits_where_it_does_on_every_matplotlib(project):
    # Under 页右侧：第一行是上标 alpha。3.11 之前的 matplotlib 按 Arial 的 PCLT 表把它多抬约 12 pt。
    client = project[0]
    file, imported, _, item = _note(client, "Under", "$^{\\mathrm{alpha}}$\nbeta)")
    svg = _render(client, imported["chart"], imported["overrides"], file=file)["svg"]
    size, (pitch,) = item["fontsize"], item["runs"]["pitch"]
    (raised,) = _script_baselines(svg, "alpha")
    # 两行基线相距一个行距，上标再抬 0.388 em；3.8 到 3.11 画出来应当相同。
    assert item["y"] - raised == pytest.approx((pitch + 0.388) * size, abs=0.5)


def _script_svg():
    """用户自己写的脚本图：Arial 公式、上下标。"""
    import matplotlib
    from matplotlib.figure import Figure

    rc = {"svg.hashsalt": "x", "mathtext.default": "regular", "font.family": ["Arial"]}
    with matplotlib.rc_context(rc):
        figure = Figure(figsize=(3, 2))
        figure.text(0.2, 0.5, "cm$^{-1}$ PO$_4$", fontsize=36)
        buffer = io.BytesIO()
        figure.savefig(buffer, format="svg", metadata={"Date": None})
    return buffer.getvalue()


def test_an_origin_drawing_leaves_no_mark_on_script_figures(monkeypatch):
    """同一进程里先后画脚本图与 Origin 图，谁先谁后都不改对方；中途失败也还原。"""
    import matplotlib
    from matplotlib import _mathtext, font_manager, mathtext

    _, chart, *_ = originchart.import_page(
        MARKUP.read_bytes(), {"tavotto": "t", "matplotlib": "t", "numpy": "t"}, page="Under"
    )
    model = chart["model"]
    frame = {"view_box": [0, 0, 400, 300], "w_pt": 400, "h_pt": 300, "preserve": None}
    original = _mathtext.TruetypeFonts.get_xheight

    def draw():
        return svgchart.scaffold_fragment(
            model, frame, render_profile=chartprofile.COMPLETE_PROFILE
        )["fragment"]

    script = _script_svg()
    drawn = draw()
    assert _mathtext.TruetypeFonts.get_xheight is original
    assert _script_svg() == script
    assert draw() == drawn  # 脚本图先进了缓存，Origin 图仍按自己的量法
    with svgchart._measured_xheight(model):
        inside = _script_svg()  # 同一段公式在替换期间进缓存
    # 旧版 matplotlib 上两种量法确实不同，下面那句才有意义；没装 Arial 的机器换成别的字体，
    # 字体没有 PCLT 表时两种量法本来就一样
    font = font_manager.get_font(font_manager.findfont("Arial"))
    same = matplotlib.__version_info__[:2] >= (3, 11) or font.get_sfnt_table("pclt") is None
    assert (inside == script) == same
    if inside != script:  # 替换期间量出来的缓存不留给后面的图
        assert mathtext.MathTextParser._parse_cached.cache_info().currsize == 0
    assert _script_svg() == script

    def fail(*args, **kwargs):
        _script_svg()  # 在替换期间填进缓存
        raise RuntimeError("drawing failed")

    monkeypatch.setattr(svgchart, "_scaffold_fragment", fail)
    with pytest.raises(RuntimeError):
        draw()
    assert _mathtext.TruetypeFonts.get_xheight is original
    assert _script_svg() == script


def test_a_chart_without_source_fonts_is_drawn_as_before():
    from matplotlib import _mathtext

    original = _mathtext.TruetypeFonts.get_xheight
    with svgchart._measured_xheight({}):
        assert _mathtext.TruetypeFonts.get_xheight is original


def test_a_released_chart_with_superscripts_is_drawn_byte_for_byte_as_before(monkeypatch):
    """1.0.3 导出的对数轴图（刻度是 10 的乘方）换成 Arial：这段修正不碰它。"""
    released = Path(__file__).parent / "fixtures/chart_bundle_1_0_3/line_log.svg"
    encoded = re.search(rb'data-tavotto-chart="([^"]+)"', released.read_bytes()).group(1)
    meta = json.loads(base64.b64decode(encoded))
    frame = {"view_box": [0, 0, 400, 300], "w_pt": 400, "h_pt": 300, "preserve": None}
    ticks = [
        {"gid": gid, "prop": prop, "value": value}
        for gid in ("axes_0.xticks", "axes_0.yticks")
        for prop, value in (("fontfamily", "Arial"), ("fontsize", 24))
    ]
    taken = {(patch["gid"], patch["prop"]) for patch in ticks}
    patches = [p for p in meta["overrides"] if (p["gid"], p["prop"]) not in taken] + ticks

    def draw():
        return svgchart.scaffold_fragment(
            meta["model"], frame, render_profile=chartprofile.NATIVE_PROFILE, patches=patches
        )["fragment"]

    drawn = draw()
    monkeypatch.setattr(svgchart, "_measured_xheight", lambda model: nullcontext())
    assert draw() == drawn
