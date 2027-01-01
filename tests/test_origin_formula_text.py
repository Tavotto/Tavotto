"""“上标 / 下标”按钮写的 ``$^{…}$``：存回写成 Origin 的 run，重读仍是同样的文字。"""

import copy
from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import originchart, origintext
from tavotto.engine.opju import OriginFormatError
from test_chart_native_api import _render, project as _native_project
from test_origin_save_scripts import _values

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"


def _save(client, data, name, gid, value, page=""):
    asset, opened = import_origin_page(client, name + page, data)
    chart = opened["chart"]
    patches = [*opened["overrides"], dict(gid=gid, prop="text", value=value)]
    hot = _render(client, chart, patches, file=asset)
    saved = post_origin_copy(client, asset, opened, chart=chart, patches=patches, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    listed = [
        (e["gid"], e["reason"])
        for e in receipt.get("not_saved", [])
        if e["gid"] == gid and e["reason"] != "follows"
    ]
    return (None if receipt.get("nothing_written") else read_origin_copy(receipt)), listed


def _reread(client, data, gid, page=""):
    asset, opened = import_origin_page(client, "again.opju" + page, data)
    cold = _render(client, opened["chart"], opened["overrides"], file=asset)
    return _values(cold["manifest"])[gid, "text"]


@pytest.mark.parametrize("gid", ["axes_0.xlabel", "axes_0.ylabel", "axes_0.legend.texts_0"])
@pytest.mark.parametrize(
    "text", ["x$^{2}$ H$_{2}$O", "$^{2}$", "v$_{max}$ (s$^{-1}$)", r"$\alpha$ $\mu$m"]
)
def test_formulas_are_saved_as_runs_and_read_back(project, gid, text):
    client, _ = project
    source = (FIXTURES / "ColumnLine.opju").read_bytes()
    copy, listed = _save(client, source, "a.opju", gid, text)
    assert not listed and rb"\p100(" in copy
    assert b"$^{" not in copy and b"$_{" not in copy and rb"$\alpha" not in copy
    assert _reread(client, copy, gid) == text


def test_the_button_can_take_a_saved_script_off_again(project):
    client, _ = project
    gid = "axes_0.xlabel"
    source = (FIXTURES / "ColumnLine.opju").read_bytes()
    first, _ = _save(client, source, "a.opju", gid, "x$^{2}$")
    second, listed = _save(client, first, "b.opju", gid, "x2")
    assert not listed and _reread(client, second, gid) == "x2"


@pytest.mark.parametrize(
    "name, gid, text, page",
    [
        ("ColumnLine", "axes_0.xlabel", r"$\frac{1}{2}$", ""),
        ("BarStick", "axes_0.yticklabels_0", "m$^{2}$", "&page=Graph1"),
        ("BoxNWidth", "axes_1.xticklabels_0", "m$^{2}$", "&page=%5BBook2%5DGBoxGraph1"),
    ],
    ids=["fraction", "worksheet-header", "cell"],
)
def test_what_no_run_can_state_is_listed_not_printed(project, name, gid, text, page):
    client, _ = project
    source = (FIXTURES / f"{name}.opju").read_bytes()
    copy, listed = _save(client, source, "a.opju", gid, text, page)
    assert listed == [(gid, "unsupported")]
    assert copy is None or text.encode() not in copy


def test_a_formula_another_dollar_keeps_literal_is_listed(project):
    client, _ = project
    gid = "axes_0.xlabel"
    source = (FIXTURES / "ColumnLine.opju").read_bytes()
    _, listed = _save(client, source, "a.opju", gid, "US$ x$^{2}$")
    assert listed == [(gid, "mismatch")]


@pytest.mark.parametrize(
    "text, stored, expected",
    [
        ("Cost ($)", "", "Cost ($)"),
        ("a $x$ b$^{2}$", "a $x$ b", r"a $x$ b\p100(\+(2))"),
        ("x$^{2}$$_{i}$", "", r"x\p100(\+(2))\p100(\-(\p100(i)))"),
        ("x$^{(2)}$", "", r"x\p100(\+((2)))"),
        ("x$^{)}$", "", r"x\p100(\+(\(41)))"),
    ],
)
def test_formula_spellings(text, stored, expected):
    written = origintext.math_runs(text, stored)
    assert written == expected
    if not stored:
        assert origintext.unmarked_math(written) == text


@pytest.mark.parametrize("text", ["$x^{y^{2}}$", "$^{2}_{i}$", "$H_2O$", "$^{a b}$", r"$\sum$"])
def test_unsupported_formulas_are_refused(text):
    with pytest.raises(OriginFormatError):
        origintext.math_runs(text)


def test_runs_already_in_a_file_still_read_as_characters():
    assert origintext.scientific_text(r"m\+(2)") == "m²"


NOTES = Path(__file__).parent / "fixtures" / "origin" / "markup" / "rich-notes.opju"
# 单层页面，与由两个以上图层合成的页面。
NOTE_PAGES = {"one-layer": (NOTES, "&page=Words"), "layers": (FIXTURES / "BeAfBar.opju", "")}


@pytest.mark.parametrize("name", NOTE_PAGES)
@pytest.mark.parametrize("earlier", [False, True], ids=["new-panel", "earlier-panel"])
@pytest.mark.parametrize(
    "text", ["x$^{2}$", r"$\alpha$", "cost $5 and $6"], ids=["script", "greek", "dollars"]
)
def test_a_page_text_formula_is_saved_as_it_is_previewed(project, monkeypatch, name, earlier, text):
    """早先导入的面板按原文画页面文字里的公式，存回也照原文；新面板画成公式、写成 run。"""
    client, _ = project
    path, page = NOTE_PAGES[name]
    with monkeypatch.context() as patch:
        if earlier:
            read = originchart.import_selected_page
            patch.setattr(
                originchart,
                "import_selected_page",
                lambda *a, **k: read(*a, **{**k, "native_page_formulas": False}),
            )
        asset, opened = import_origin_page(client, "a.opju" + page, path.read_bytes())
    chart = opened["chart"]
    assert ("page_formulas" in chart["model"]) is not earlier
    patches = [*opened["overrides"], dict(gid="fig.texts_0", prop="text", value=text)]
    hot = _render(client, chart, patches, file=asset)
    literal = earlier or "$^" not in text and "\\" not in text
    plain = _render(
        client,
        {**chart, "model": {k: v for k, v in chart["model"].items() if k != "page_formulas"}},
        patches,
        file=asset,
    )
    assert (hot["svg"] == plain["svg"]) is literal
    saved = post_origin_copy(client, asset, opened, chart=chart, patches=patches, render=hot)
    assert saved.status_code == 201, saved.get_json()
    listed = [e for e in saved.get_json().get("not_saved", []) if e["gid"] == "fig.texts_0"]
    if earlier and name == "layers" and "\\" in text:
        # 这条文字带格式命令，原样的反斜杠写不进去（此前版本也是如此）：逐项说明，不改写。
        assert [(e["prop"], e["reason"]) for e in listed] == [("text", "unsupported")]
        return
    # Origin 的上下标版式与公式版式不同：文字照写，只报位置对不齐。
    assert [e["prop"] for e in listed if e["reason"] != "follows"] in (
        [[]] if literal else [[], ["geometry"]]
    ), repr(listed)
    copy = read_origin_copy(saved.get_json())
    assert (text.encode() in copy) is literal
    assert _reread(client, copy, "fig.texts_0", page) == text


@pytest.mark.parametrize("name", NOTE_PAGES)
def test_the_same_wording_on_a_title_and_an_earlier_page_text(project, monkeypatch, name):
    """同一串文字：页面文字按原文写，坐标轴标题预览是上标、照样写成 run。"""
    client, _ = project
    path, page = NOTE_PAGES[name]
    with monkeypatch.context() as patch:
        read = originchart.import_selected_page
        patch.setattr(
            originchart,
            "import_selected_page",
            lambda *a, **k: read(*a, **{**k, "native_page_formulas": False}),
        )
        asset, opened = import_origin_page(client, "a.opju" + page, path.read_bytes())
    chart = opened["chart"]
    text = "x$^{2}$"
    gids = ("fig.texts_0", "axes_0.xlabel")
    patches = [*opened["overrides"], *(dict(gid=g, prop="text", value=text) for g in gids)]
    hot = _render(client, chart, patches, file=asset)
    saved = post_origin_copy(client, asset, opened, chart=chart, patches=patches, render=hot)
    assert saved.status_code == 201, saved.get_json()
    listed = [e for e in saved.get_json().get("not_saved", []) if e["gid"] in gids]
    assert not [e for e in listed if e["prop"] == "text"], repr(listed)
    copy = read_origin_copy(saved.get_json())
    assert text.encode() in copy  # the page text
    assert b"x\\p100(\\+(2))" in copy  # the title


def test_a_note_keeps_the_dollars_its_file_already_had(project):
    """文件里原有的 ``$…$`` 照旧按原文画，接着打字也一样；只有新写的公式才按公式画。"""
    client, _ = project
    source = (FIXTURES / "multiBridge.opju").read_bytes()
    asset, opened = import_origin_page(client, "a.opju", source)
    gid = "fig.texts_0"

    def width(stored, typed):
        chart = copy.deepcopy(opened["chart"])
        chart["model"]["texts"][0]["text"] = stored
        shown = [p for p in opened["overrides"] if (p["gid"], p["prop"]) != (gid, "visible")]
        patches = [*shown, dict(gid=gid, prop="text", value=typed)]
        drawn = _render(client, chart, patches, file=asset)["manifest"]
        return next(e["bbox"][2] for e in drawn["elements"] if e["gid"] == gid)

    literal = width("m$^{2}$", "m$^{2}$ total")
    assert literal > width("m", "m$^{2}$ total") * 1.1


def test_formula_letters_stay_upright_as_the_preview_draws_them():
    """来源工程的图把公式按正体画（``mathtext.default = regular``），写回不加斜体。"""
    written = origintext.math_runs(r"v$_{max}$ $\alpha$ $\Delta$")
    assert written == r"v\p100(\-(\p100(max))) \p100(\g(a)) \p100(\g(D))"


@pytest.mark.parametrize(
    "text, expected",
    [
        (r"v$_{\mathrm{max}}$", r"v\p100(\-(max))"),
        (r"x$^{\mathit{a}}$", r"x\p100(\+(\i(a)))"),
        (r"x$_{\mathbf{2}}$", r"x\p100(\-(\b(2)))"),
        (r"x$_{\mathbfit{n}}$", r"x\p100(\-(\b(\i(n))))"),
        (r"$\mathit{T}$ (K)", r"\p100(\i(T)) (K)"),
        (r"$\mathbf{a}$ $\mathbfit{b}$", r"\p100(\b(a)) \p100(\b(\i(b)))"),
        (r"$\mathit{a\ b}$", r"\p100(\i(a b))"),
        (r"x$_{\mathrm{(max)}}$", r"x\p100(\-((max)))"),
    ],
)
def test_the_button_spellings_round_trip(text, expected):
    written = origintext.math_runs(text)
    assert written == expected
    assert origintext.unmarked_math(written) == text
    assert origintext.scientific_text(written) == text


@pytest.mark.parametrize("gid", ["axes_0.xlabel", "axes_0.legend.texts_0"])
def test_what_the_button_writes_survives_a_save(project, gid):
    client, _ = project
    text = r"$\mathit{v}$$_{\mathrm{max}}$ $\mathbf{b}$$^{\mathit{2}}$ H$_{2}$O"
    source = (FIXTURES / "ColumnLine.opju").read_bytes()
    copy_, listed = _save(client, source, "a.opju", gid, text)
    assert not listed and b"mathrm" not in copy_ and b"mathit" not in copy_
    assert _reread(client, copy_, gid) == text


@pytest.mark.parametrize(
    "native, shown",
    [
        (r"m s\+(-1)", "m s$^{-1}$"),
        (r"SO\-(4)\+(2-)", "SO$_{4}$$^{2-}$"),
        (r"k\-(off)", "k$_{off}$"),
        (r"x\=(2,i)", "x$_{2}^{i}$"),
        (r"\g(s)\-(y)", "σ$_{y}$"),
        (r"\i(T)\-(c)", r"$\mathit{T}$$_{c}$"),
    ],
)
def test_title_scripts_are_read_as_formulas(native, shown):
    assert origintext.formula_caption(native).text == shown
    assert origintext.unmarked_math(origintext.math_runs(shown)) == shown


@pytest.mark.parametrize("native", [r"浓度 CO\-(2)", r"$5 m\+(2)", r"x\+(a\-(i))", "plain"])
def test_what_formulas_cannot_draw_keeps_the_earlier_reading(native):
    assert origintext.formula_caption(native) is None


def test_a_formula_read_beside_plain_dollars_keeps_them_plain():
    stored = r"$5 vs $10 x\p100(\+(2))"
    shown = r"\$5 vs \$10 x$^{2}$"
    assert origintext.unmarked_math(stored) == shown
    assert origintext.math_runs(shown, "$5 vs $10") == stored


def test_an_older_panel_keeps_its_recorded_titles(project):
    """没有读法开关的面板照它自己记下的文字画。"""
    client, _ = project
    source = (FIXTURES / "ColumnLine.opju").read_bytes()
    asset, opened = import_origin_page(client, "a.opju", source)
    chart = copy.deepcopy(opened["chart"])
    assert chart["model"].pop("title_formulas") is True
    chart["model"]["axes"][0]["xlabel"] = "$5 vs $10"
    drawn = _render(client, chart, opened["overrides"], file=asset)
    assert "5 vs $10" not in drawn["svg"]


def test_dollars_of_a_category_or_title_are_drawn_as_written(project):
    client, _ = project
    source = (FIXTURES / "ColumnLine.opju").read_bytes()
    copy_, listed = _save(client, source, "a.opju", "axes_0.xlabel", r"\$5 vs \$10")
    assert not listed and b"$5 vs $10" in copy_
    asset, opened = import_origin_page(client, "again.opju", copy_)
    cold = _render(client, opened["chart"], opened["overrides"], file=asset)
    assert _values(cold["manifest"])["axes_0.xlabel", "text"] == "$5 vs $10"


@pytest.mark.parametrize("name", origintext._GREEK_COMMANDS)
def test_every_writable_greek_command_reads_back_as_something_mathtext_draws(name):
    mathtext = pytest.importorskip("matplotlib.mathtext")
    text = f"$\\{name}$"
    written = origintext.math_runs(text)
    assert written != text
    assert origintext.unmarked_math(written) == text
    mathtext.MathTextParser("path").parse(text)


@pytest.mark.parametrize("letter", "ABEZHIKMNOTCaobV")
def test_a_marked_symbol_letter_never_reads_back_as_an_unknown_command(letter):
    mathtext = pytest.importorskip("matplotlib.mathtext")
    text = origintext.unmarked_math(rf"\p100(\g({letter}))")
    if origintext.is_math(text):
        mathtext.MathTextParser("path").parse(text)


def test_the_lunate_epsilon_is_listed_not_written_as_the_round_one():
    with pytest.raises(OriginFormatError):
        origintext.math_runs(r"$\epsilon$")


@pytest.mark.parametrize("gid", ["axes_0.xlabel", "axes_0.legend.texts_0"])
def test_wavelength_and_both_phi_are_saved_and_read_back(project, gid):
    client, _ = project
    data = (FIXTURES / "ColumnLine.opju").read_bytes()
    text = r"$\lambda$ $\Lambda$ $\phi$ $\varphi$ $\varepsilon$"
    copy, listed = _save(client, data, "a.opju", gid, text)
    assert not listed
    for letter in "lLfje":
        assert rb"\g(" + letter.encode() + b")" in copy
    assert _reread(client, copy, gid) == text


@pytest.mark.parametrize(
    "name, added",
    [
        ("originlab/ColumnLine", " Z"),
        ("resaved/BoxStyle", " Z"),
        ("resaved/BoxStyle", " x$^{2}$"),
    ],
    ids=["column-name", "ordinal-rows", "ordinal-rows-formula"],
)
def test_words_added_to_an_automatic_title_keep_its_code(project, name, added):
    """自动标题后面加字：工程里仍是 ``%(?X)``，不写成它当前显示的文字。"""
    client, _ = project
    gid = "axes_0.xlabel"
    source = (FIXTURES.parent / f"{name}.opju").read_bytes()
    asset, opened = import_origin_page(client, "look.opju&page=Graph1", source)
    drawn = _render(client, opened["chart"], opened["overrides"], file=asset)
    text = _values(drawn["manifest"])[gid, "text"] + added
    copy, listed = _save(client, source, "a.opju", gid, text, "&page=Graph1")
    assert not listed
    assert (b"%(?X) Z" if added == " Z" else rb"%(?X) x\p100(\+(2))") in copy
    assert _reread(client, copy, gid, "&page=Graph1") == text


@pytest.mark.parametrize(
    "native",
    [
        r"x\+(a b)",
        r"x\-(a b c)",
        r"x\=(a b,c d)",
        r"x\+(-1)",
        r"x\+(a/b)",
        r"x\=(+,-)",
        r"\i(x)\-(0)",
    ],
)
def test_every_generated_script_is_drawn_and_saved_as_a_formula(native):
    """读工程时写成的公式，画图与存回两处都要认得，不能当成字面的美元号。"""
    from tavotto.engine import origintext, svgchart

    shown = origintext.formula_caption(native).text
    model = {"title_formulas": True, "axes": [{"xlabel": shown}]}
    assert svgchart._literal_captions(model) == frozenset()
    assert origintext.unmarked_math(origintext.math_runs(shown)) == shown
