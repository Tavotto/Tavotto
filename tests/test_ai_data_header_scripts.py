# ruff: noqa: F811 - project 是测试夹具
"""Excel 标出的上、下标只用于展示。列名、重读路径、数值和输出数据契约保持原文。"""

from __future__ import annotations

import ast
import json
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as prop,
    ai_data_template as tpl,
    xlsxread,
)
from tests.test_ai_data_cited_pairs import measurements
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read

UP = "superscript"
DOWN = "subscript"
X = "Δ[CO32-]"
PROPER = "Δ[CO$_{3}^{2-}$]"
ATOMS = [("Δ[CO", ""), ("3", DOWN), ("2-", UP), ("]", "")]


def text_xml(runs):
    return "".join(
        f'<r><rPr><vertAlign val="{typ}"/></rPr><t>{escape(label)}</t></r>' for label, typ in runs
    )


def marked(path, values, inline=False):
    with zipfile.ZipFile(path) as z:
        data = {k: z.read(k) for k in z.namelist()}
    shared = "xl/sharedStrings.xml"
    worksheet = "xl/worksheets/sheet1.xml"
    sst = data[shared].decode()
    xml = data[worksheet].decode()
    for v, runs in values.items():
        idx = next(i for i, si in enumerate(ET.fromstring(sst)) if si.findtext("{*}t") == v)
        rich = text_xml(runs)
        assert "".join(t for t, _ in runs) == v
        if inline:
            original = f't="s"><v>{idx}</v>'
            assert original in xml
            xml = xml.replace(original, f't="inlineStr"><is>{rich}</is>')
        else:
            part = "<si><t>" + escape(v) + "</t></si>"
            assert part in sst
            sst = sst.replace(part, "<si>" + rich + "</si>")
    data[shared] = sst.encode()
    data[worksheet] = xml.encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for member, b in data.items():
            z.writestr(member, b)
    return path


def xy():
    return [["δ18O", "δ2H"], [0.03, 2], [0.8, 6], [0.02, 4], [1.3, 9], [0.3, 12], [0.6, 7]]


def heavy():
    return {
        "δ18O": [("δ", ""), ("1", UP), ("8", UP), ("O", "")],
        "δ2H": [("δ", ""), ("2", UP), ("H", "")],
    }


@pytest.mark.parametrize("inline", [True, False])
def test_original_spelling_and_run_positions_survive_both_string_forms(
    tmp_path, monkeypatch, inline
):
    p = marked(book(tmp_path, xy()), heavy(), inline)
    keep = p.read_bytes()
    s = read(p)
    assert s.columns == ["δ18O", "δ2H"]
    assert adf.axis_label(s.columns[0], s) == "δ18O"
    assert tpl.typeset_units("δ18O", s) == "δ$^{18}$O"
    assert tpl.typeset_units("δ2H", s) == "δ$^{2}$H"
    assert tpl.typeset_units("δ18O (‰)", s) == "δ$^{18}$O (‰)"
    assert "label_scripts" not in s.to_dict() and "$" not in json.dumps(s.to_dict())
    assert adf.inspect_data_source(p, "Raw").columns == s.columns
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_xlsx(p, "Raw") == (s.columns, s.rows)
    assert keep == p.read_bytes()
    plain = read(book(tmp_path, xy()))
    assert plain.columns == s.columns and plain.rows == s.rows
    assert not plain.label_scripts and tpl.typeset_units("δ18O", plain) == "δ18O"


def citation_panel(tmp_path):
    rows = measurements()
    rows[3][2] = X
    return marked(book(tmp_path, rows), {X: ATOMS})


def test_station_axis_shows_the_original_subscript_and_charge_in_addition_to_units(tmp_path):
    path = citation_panel(tmp_path)
    s = read(path, region="A1:D23")
    assert s.columns[2] == X
    assert tpl.typeset_units(adf.axis_label(X, s), s) == PROPER + " (μmol/kg)"
    assert tpl.typeset_units(X + " other", s) == X + " other"
    assert tpl.typeset_units(X + " (cm2)", s) == PROPER + " (cm$^{2}$)"
    assert tpl.typeset_units("B/Ca (μmol/mol)", s) == "B/Ca (μmol/mol)"
    assert read(path, region="A1:D23", header_row=4).label_scripts == s.label_scripts
    d = prop.propose(
        tmp_path,
        project="p",
        folder=None,
        table=path.name,
        sheet="Raw",
        region="A1:D23",
        understand=False,
        render="lazy",
    )
    try:
        top = d["items"][0]
        assert top["values"]["x"] == X and top["values"]["y"] == ["Mg/Ca"]
        session, item = prop.get_item("p", d["session"], top["id"])
        text = (session.dir / "tavotto_figures" / (item.stem + ".py")).read_text(encoding="utf8")
        labels = {
            n.targets[0].id: ast.literal_eval(n.value)
            for n in ast.parse(text).body
            if isinstance(n, ast.Assign)
            and isinstance(n.targets[0], ast.Name)
            and n.targets[0].id in ("XLABEL", "YLABEL", "X")
        }
        assert labels == {"X": X, "XLABEL": PROPER + " (μmol/kg)", "YLABEL": "Mg/Ca (μmol/mol)"}
    finally:
        prop.discard("p", d["session"])


def test_plot_commit_does_not_require_rewriting_headers_or_source_workbook(project):
    _, client, figs, _ = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    p = citation_panel(folder)
    original = p.read_bytes()
    d = propose(
        client, table=p.name, sheet="Raw", region="A1:D23", understand=False, render="lazy"
    ).get_json()
    assert d["items"][0]["values"]["x"] == X
    status = commit(client, d["session"], d["items"][0]["id"]).get_json()
    assert status["task"]["outcome"] == "completed" and status["data_check"] == "verified"
    assert original == p.read_bytes()


def test_two_level_header_does_not_leak_markup_over_a_blank_column(tmp_path):
    data = [
        ["Depth (cm)", None, "Band", None, None, "Band", None],
        [None, None, "Fe3O4", "Signal", None, "Other", "Count"],
    ]
    data.extend([[i, None, 2 * i, i + 1, None, 3 * i, i - 1] for i in range(1, 8)])
    p = marked(
        book(tmp_path, data, ("C1:D1", "F1:G1")),
        {"Fe3O4": [("Fe", ""), ("3", DOWN), ("O", ""), ("4", DOWN)]},
    )
    s = read(p)
    assert s.header_layers
    name = next(n for n in s.columns if "Fe3O4" in n)
    assert tpl.typeset_units(name, s) == name.replace("Fe3O4", "Fe$_{3}$O$_{4}$")
    assert set(s.label_scripts) == {name}


def test_plain_text_in_a_different_block_is_not_reformatted(tmp_path):
    rows = [[1, 2, *r] for r in xy()]
    rows[0][:2] = ["Time", "Count"]
    rows.extend([[None, None], [None, None], *xy()])
    p = marked(book(tmp_path, rows), heavy(), inline=True)
    with zipfile.ZipFile(p) as z:
        files = {name: z.read(name) for name in z.namelist()}
    k = "xl/worksheets/sheet1.xml"
    src = files[k].decode()
    for atom, segments in heavy().items():
        val = text_xml(segments)
        assert src.count(val) == 2
        files[k] = src.replace(val, "<t>" + atom + "</t>", 1).encode()
        src = files[k].decode()
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in files.items():
            z.writestr(name, body)
    assert not read(p, region="C1:D7").label_scripts
    s = read(p, region="A10:B16")
    assert tpl.typeset_units("δ18O", s) == "δ$^{18}$O"


@pytest.mark.parametrize("mark", ["x", "2x", "2.1.3", "$", "{9}", "\\pi", "a-b", "123456789"])
def test_only_explicit_numeric_scripts_are_typeset(tmp_path, mark):
    raw = "X" + mark + " band"
    path = marked(
        book(tmp_path, [[raw, "Value"], [1, 1], [2, 3], [3, 5]]),
        {raw: [("X", ""), (mark, UP), (" band", "")]},
    )
    s = read(path)
    assert tpl.typeset_units(raw, s) == raw


def test_phonetic_text_is_not_axis_content_and_cell_values_are_verbatim():
    runs = text_xml(ATOMS)
    val = xlsxread._text_of(ET.fromstring(f"<si>{runs}<rPh><t>IGNORE</t></rPh></si>"))
    assert val == X and str(val) == X and json.loads(json.dumps(val)) == X
    assert tpl.typeset_units("CO32-") == "CO32-"
    assert tpl.typeset_units("1.0E-3") == "1.0E-3"


def test_compound_columns_only_use_their_own_marked_headers(tmp_path):
    raw = "D0.1"
    path = marked(
        book(tmp_path, [[raw, raw + " (cm)"], [1, 0.2], [3, 0.3], [5, 0.4]]),
        {raw: [("D", ""), ("0.1", DOWN)]},
    )
    s = read(path)
    assert tpl.typeset_units(raw, s) == "D$_{0.1}$"
    assert tpl.typeset_units(raw + " (cm)", s) == raw + " (cm)"
    assert tpl.typeset_units(raw + " (mm)", s) == "D$_{0.1}$ (mm)"


def test_profile_footers_and_errors_do_not_steal_the_measurement_format(tmp_path):
    rows = [
        ["Sample ID", "Depth", "δ18O", "δ18O-SD", "Area", "Area-SD"],
        [None, "cm", "‰", "‰", "m", "m"],
    ]
    rows.extend([[f"g-{i}", i, 1 - i / 5, 0.1, i * 10, 1] for i in range(1, 10)])
    p = marked(book(tmp_path, rows), {"δ18O": heavy()["δ18O"]})
    s = read(p, region="A1:F11")
    assert s.sections == "profiles"
    assert tpl.typeset_units(adf.axis_label("δ18O", s), s) == "δ$^{18}$O (‰)"
    assert tpl.typeset_units(adf.axis_label("δ18O-SD", s), s) == "δ18O-SD (‰)"
