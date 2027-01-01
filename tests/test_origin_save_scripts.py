"""Raised and lowered characters are saved as Origin's runs, not as bare characters.

The assertions read the bytes of the saved project. Reading it back with our own
reader alone would pass for a bare "ᵒ" too, which Origin draws from another face,
on the baseline.
"""

from pathlib import Path
from urllib.parse import quote

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import origintext
from test_origin_soft_save import _patch, _render, _shown, _two_pages, _values, project

__all__ = ["project"]

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


@pytest.mark.parametrize(
    "text, source, native",
    [
        ("2θ (ᵒ)", r"%(?X)", "2θ (\\+(o))"),
        ("s⁻¹ H₂O", "", r"s\+(-1) H\-(2)O"),
        # Stored as a character before the edit, so it stays one.
        ("m² s⁻¹", "Area (m²)", r"m² s\+(-1)"),
        # A common face holds these, and no run reads back as them.
        ("Xⁿ 90º", "", "Xⁿ 90º"),
        (r"a\b (s⁻¹))", "", r"a\b (s\+(-1)))"),
        ("plain (1)", "", "plain (1)"),
        # Read from a Symbol run, so it goes back into one.
        ("2θ (ᵒ)", "2\\g(q) (\\+(o))", "2\\g(q) (\\+(o))"),
        ("αβ Δ", r"\g(abD) x", r"\g(ab) \g(D)"),
        # Stored as a character before the edit, or never stored: left alone.
        ("θ μ", "θ (%)", "θ μ"),
    ],
)
def test_native_scripts(text, source, native):
    assert origintext.native_scripts(text, source) == native


def _reread(gid, text):
    """A 2D title or legend label reads its runs back as formulas, other texts as characters."""
    caption = gid.endswith("label") or gid.startswith("axes_0.legend")
    return origintext.scripts_as_formulas(text) if caption else text


def test_scripts_as_formulas():
    read = origintext.scripts_as_formulas
    assert read("H₂O s⁻¹ x²₃") == "H$_{2}$O s$^{-1}$ x$^{2}$$_{3}$"
    assert read("$5 m⁻¹") == r"\$5 m$^{-1}$"
    assert read("$x^2$ m⁻¹") == "$x^2$ m$^{-1}$"
    assert read("m² s⁻¹", "Area (m²)") == "m² s$^{-1}$"  # stored as a character before
    assert read("plain $5") == "plain $5"


@pytest.mark.parametrize(
    "name, gid, text, native",
    [
        # A 3D axis title, stored in the title theme's XML.
        ("3DXRD", "axes_0.texts_0", "2θ (ᵒ) H₂", "2\\g(q) (\\+(o)) H\\-(2)"),
        # A 2D axis title and a legend entry, stored in text objects.
        ("gLineSymbol", "axes_0.xlabel", "Age (ᵒ) H₂", r"Age (\p100(\+(\p100(o)))) H\p100(\-(2))"),
        ("gLineSymbol", "axes_0.xlabel", "浓度 mol L⁻¹", r"浓度 mol L\p100(\+(-1))"),
        ("gLineSymbol", "axes_0.legend.texts_0", "Run s⁻¹", r"Run s\p100(\+(-1))"),
    ],
)
def test_the_saved_project_holds_the_runs(project, name, gid, text, native):
    client, _ = project
    source = (FIXTURES / f"{name}.opju").read_bytes()
    asset, page = import_origin_page(client, f"{name}.opju", source)
    chart = page["chart"]
    edits = [*page["overrides"], _patch(gid, "text", text)]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    assert "not_saved" not in receipt, receipt["not_saved"]
    copy = read_origin_copy(receipt)
    assert native.encode() in copy
    assert text.encode() not in copy
    cold_asset, cold_page = import_origin_page(client, f"{name}-saved.opju", copy)
    cold = _render(client, cold_page["chart"], cold_page["overrides"], file=cold_asset)
    assert _values(cold["manifest"])[gid, "text"] == _reread(gid, text)


@pytest.mark.parametrize("text", ["aₑ", "xᵢ", "tᵃ"])
def test_a_character_without_a_run_stays_a_character(text):
    assert origintext.native_scripts(text) == text
    assert origintext.unwritable_scripts(text)
    assert not origintext.unwritable_scripts(text, text)


def _save(client, data, name, patches):
    asset, page = import_origin_page(client, name, data)
    chart = page["chart"]
    edits = [*page["overrides"], *patches]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    copy = read_origin_copy(receipt)
    cold_asset, cold_page = import_origin_page(client, f"saved-{name}", copy)
    cold = _render(client, cold_page["chart"], cold_page["overrides"], file=cold_asset)
    return copy, receipt.get("not_saved", []), _values(hot["manifest"]), _values(cold["manifest"])


@pytest.mark.parametrize(
    "name, gid, before, after",
    [
        ("3DXRD", "axes_0.texts_0", "Angle (ᵒ)", "Phase (ᵒ)"),
        ("gLineSymbol", "axes_0.xlabel", "Age (ᵒ)", "Time (ᵒ)"),
    ],
)
def test_later_edits_keep_or_drop_the_run(project, name, gid, before, after):
    client, _ = project
    source = (FIXTURES / f"{name}.opju").read_bytes()
    first = _save(client, source, f"{name}.opju", [_patch(gid, "text", before)])[0]
    second, listed, _, cold = _save(client, first, f"{name}-2.opju", [_patch(gid, "text", after)])
    assert not listed and cold[gid, "text"] == _reread(gid, after)
    run = r"\+(o)" if name == "3DXRD" else r"\p100(\+(\p100(o)))"
    assert after.replace("ᵒ", run).encode() in second
    plain = after.replace(" (ᵒ)", "")
    third, listed, _, cold = _save(client, second, f"{name}-3.opju", [_patch(gid, "text", plain)])
    assert not listed and cold[gid, "text"] == plain
    assert f"{plain} (".encode() not in third and f"{plain}\\+".encode() not in third


@pytest.mark.parametrize(
    "gid, text",
    [
        ("axes_0.xlabel", "θ (ᵒ) (s⁻¹) x"),
        ("axes_0.legend.texts_0", "α-H₂O (s⁻¹)"),
    ],
)
def test_runs_inside_a_bold_italic_label(project, gid, text):
    client, _ = project
    source = (FIXTURES / "gLineSymbol.opju").read_bytes()
    styled = [_patch(gid, "text", text), _patch(gid, "weight", "bold")]
    styled.append(_patch(gid, "style", "italic"))
    first, listed, hot, cold = _save(client, source, "a.opju", styled)
    for prop in ("text", "weight", "style"):
        if not any((e["gid"], e["prop"]) == (gid, prop) for e in listed):
            shown = _reread(gid, hot[gid, prop]) if prop == "text" else hot[gid, prop]
            assert cold[gid, prop] == shown, (prop, listed)
    assert cold[gid, "text"] == _reread(gid, text), listed
    again = text + " ₂"
    copy, listed, hot, cold = _save(client, first, "b.opju", [_patch(gid, "text", again)])
    assert cold[gid, "text"] == _reread(gid, again), listed
    assert cold[gid, "weight"] == hot[gid, "weight"] and cold[gid, "style"] == hot[gid, "style"]
    assert rb"\-(2)" in copy


def test_an_unwritable_character_is_written_and_listed(project):
    client, _ = project
    source = (FIXTURES / "gLineSymbol.opju").read_bytes()
    changes = [_patch("axes_0.xlabel", "text", "Age xᵢ"), _patch("axes_0.ylabel", "text", "N s⁻¹")]
    copy, listed, _, cold = _save(client, source, "a.opju", changes)
    assert [(e["gid"], e["prop"], e["reason"]) for e in listed] == [
        ("axes_0.xlabel", "text", "mismatch")
    ]
    assert "Age xᵢ".encode() in copy
    assert cold["axes_0.xlabel", "text"] == "Age xᵢ"
    assert cold["axes_0.ylabel", "text"] == "N s$^{-1}$"


# Labels drawn from worksheet cells or a formula: our reader cannot read a run back there.
DATA_LABELS = [
    ("csunburst", "axes_0.ring_1_label_0"),
    ("PieCat", "axes_0.sector_label_0"),
    ("BoxStyle", "axes_0.legend.texts_0"),
    ("multiBridge", "fig.texts_0"),
]


@pytest.mark.parametrize("name, gid", DATA_LABELS)
def test_a_label_that_cannot_hold_a_run_is_still_written(project, name, gid):
    client, _ = project
    source = (FIXTURES / f"{name}.opju").read_bytes()
    asset, page = import_origin_page(client, f"{name}.opju", source)
    drawn = _render(client, page["chart"], page["overrides"], file=asset)
    old = _values(drawn["manifest"])[gid, "text"]
    text = old + " s⁻¹"
    _, listed, _, cold = _save(client, source, f"{name}-edit.opju", [_patch(gid, "text", text)])
    assert cold[gid, "text"] == text
    assert [(e["gid"], e["prop"], e["reason"]) for e in listed] == [(gid, "text", "mismatch")]


@pytest.mark.parametrize("name, gid", DATA_LABELS)
def test_a_plain_wording_of_such_a_label_saves_without_a_note(project, name, gid):
    client, _ = project
    source = (FIXTURES / f"{name}.opju").read_bytes()
    asset, page = import_origin_page(client, f"{name}.opju", source)
    drawn = _render(client, page["chart"], page["overrides"], file=asset)
    old = _values(drawn["manifest"])[gid, "text"]
    _, listed, _, cold = _save(
        client, source, f"{name}-edit.opju", [_patch(gid, "text", old + " x")]
    )
    assert not listed and cold[gid, "text"] == old + " x"


# A legend entry's own colour and size have no native form, as before.
@pytest.mark.parametrize(
    "name, gid, size",
    [(*DATA_LABELS[0], 16.8), (*DATA_LABELS[1], 17.0), (*DATA_LABELS[3], 17.0)],
)
def test_the_look_of_such_a_label_saves_as_before(project, name, gid, size):
    client, _ = project
    source = (FIXTURES / f"{name}.opju").read_bytes()
    changes = [_patch(gid, "color", "#c0392b"), _patch(gid, "fontsize", size)]
    _, listed, _, cold = _save(client, source, f"{name}-edit.opju", changes)
    assert not any(e["gid"] == gid for e in listed), listed
    assert cold[gid, "color"] == "#c0392b" and cold[gid, "fontsize"] == size


# multiBridge's wording is a formula ("$(v)"): another label holding it needs the
# fallback by itself, so only the shorter wording tests the scope there.
@pytest.mark.parametrize(
    "name, gid, wording",
    [
        (*DATA_LABELS[2], "Rate {}"),
        (*DATA_LABELS[2], "{}"),
        (*DATA_LABELS[2], "s⁻¹"),
        (*DATA_LABELS[3], "s⁻¹"),
    ],
    ids=["contains", "same", "inside", "inside-formula"],
)
def test_the_fallback_stays_on_the_label_that_needs_it(project, name, gid, wording):
    """另一个标签的文字包含它、被它包含或与它相同，都照样写成上下标。"""
    client, _ = project
    source = (FIXTURES / f"{name}.opju").read_bytes()
    asset, page = import_origin_page(client, f"{name}.opju", source)
    drawn = _values(_render(client, page["chart"], page["overrides"], file=asset)["manifest"])
    text = drawn[gid, "text"] + " s⁻¹"
    other = "axes_0.ylabel"
    changes = [_patch(gid, "text", text), _patch(other, "text", wording.format(text))]
    copy, listed, _, cold = _save(client, source, f"{name}-edit.opju", changes)
    assert [(e["gid"], e["prop"]) for e in listed] == [(gid, "text")]
    spelled = wording.format(text)
    assert cold[gid, "text"] == text and cold[other, "text"] == _reread(other, spelled)
    assert spelled.replace("⁻¹", r"\p100(\+(-1))").encode() in copy


@pytest.mark.parametrize("fallback", [0, 1], ids=["first-page", "second-page"])
def test_the_fallback_stays_on_its_page(project, monkeypatch, fallback):
    """两页有同编号的纵轴标题：一页的退回字符，另一页照样写成上下标，清单只列前者。"""
    client, _ = project
    pages = _two_pages(client)  # Graph4、Graph2
    texts = ["N s⁻¹", "N s⁻¹"]
    texts[fallback] = "Q s⁻¹"
    read = origintext.unmarked_math  # 让这一条写成上下标后读不回
    monkeypatch.setattr(
        origintext, "unmarked_math", lambda t: t if t.startswith("Q s\\") else read(t)
    )
    bodies = [
        _shown(client, page, [_patch("axes_0.ylabel", "text", text)])[0]
        for page, text in zip(pages, texts, strict=True)
    ]
    saved = post_origin_copy_pages(client, bodies)
    listed = [(e["page"], e["gid"]) for e in saved.get("not_saved", [])]
    assert listed == [(("Graph4", "Graph2")[fallback], "axes_0.ylabel")]
    copy = read_origin_copy(saved)
    assert rb"N s\p100(\+(-1))" in copy and "Q s⁻¹".encode() in copy
    assert "N s⁻¹".encode() not in copy


def post_origin_copy_pages(client, bodies):
    response = client.post("/api/assets/origin-copy", json={"pages": bodies})
    assert response.status_code == 201, response.get_json()
    return response.get_json()


# Tick labels kept in tick-indexed strings, worksheet long names and cells.
BARE_LABELS = [
    ("../flights", None, "axes_0.xticklabels_0"),
    ("BarStick", "Graph1", "axes_0.yticklabels_0"),
    ("BoxNWidth", "[Book2]GBoxGraph1", "axes_1.xticklabels_0"),
]


@pytest.mark.parametrize("name, page, gid", BARE_LABELS, ids=["indexed", "long-name", "cell"])
@pytest.mark.parametrize("text, noted", [("m⁻²", True), ("m²", False)])
def test_a_label_kept_as_characters_is_listed(project, name, page, gid, text, noted):
    """这几处不写上下标标记：少见的上下标字符照写裸字符并列出，常见字体都有的不列。"""
    client, _ = project
    source = (FIXTURES / f"{name}.opju").read_bytes()
    query = f"&page={quote(page)}" if page else ""
    asset, opened = import_origin_page(client, f"a.opju{query}", source)
    chart = opened["chart"]
    edits = [*opened["overrides"], _patch(gid, "text", text)]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, opened, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    listed = [(e["gid"], e["reason"]) for e in receipt.get("not_saved", [])]
    assert listed == ([(gid, "mismatch")] if noted else [])
    copy = read_origin_copy(receipt)
    assert text.encode() in copy and rb"m\+(" not in copy
