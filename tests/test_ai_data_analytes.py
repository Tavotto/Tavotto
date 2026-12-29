"""一份样本测几种物质。按物质分面比较各组，保留每条原始读数。"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_model as model,
    ai_data_overview as overview,
    ai_data_propose as propose,
    ai_data_recipe as R,
    ai_data_roles as roles,
    ai_data_service as service,
    ai_data_template as T,
    profiles,
)
from tests.test_ai_data_first_choice import _items
from tests.test_ai_data_roles_named import _answers, _read

PAPER = Path(__file__).parent / "fixtures/data_figure_cases/public/elife-84988-fig1-data1-v1.xlsx"
HEAD = ["Specimen ID", "Treatment", "Analyte", "pos x", "Amount (µg/L)"]


def measured():
    return [
        [f"R{j}-{i}", group, ion, 3 * (i % 3) + j, round(10**k * (i + 0.7 * j) / 4, 3)]
        for k, ion in enumerate(("Cu", "Zn", "Mg"))
        for j, group in enumerate(("Untreated", "Rinsed"))
        for i in range(6)
    ]


def _candidates(s, **params):
    entry = adf.TableEntry(s.path_name, s.sheet, False, s)
    return R.default_candidates(
        adf.FolderProfile((entry,), (), False, None),
        table=entry.path,
        sheet=entry.sheet,
        confirmed=R.Confirmed(),
        values=s,
        **params,
    )


def test_paper_uses_the_two_genotypes_in_every_analyte_panel():
    s = adf.inspect_data_source(PAPER, "Figure_1A", v2=True)
    got = _candidates(s)
    top = got.items[0]
    rec = top.recipe
    assert (top.code, rec.x, rec.facet, rec.y) == (
        "points_mean",
        "genotype",
        "compound_name",
        ("ng_mL",),
    )
    assert top.identified_axes
    assert [i.code for i in got.items] == ["points_mean", "box_points", "scatter"]
    for item in got.items:
        r = item.recipe
        assert r.y == ("ng_mL",)
        assert {"compound_name", "genotype"} <= {r.x, r.group, r.facet}
        assert not r.paired and not r.unit


@pytest.mark.parametrize("order", [(0, 1, 2, 3, 4), (4, 3, 2, 0, 1), (0, 4, 1, 2)])
def test_grouping_is_by_name_and_id_not_order(tmp_path, order):
    rows = measured()[::-1]
    rows[4][-1] = ""
    head, rows = ([HEAD[i] for i in order], [[r[i] for i in order] for r in rows])
    entry, s = _read(tmp_path, head, rows)
    first = _items(tmp_path, head, rows)[0]
    v = first["values"]
    assert (v["x"], v["facet"], v["y"]) == ("Treatment", "Analyte", ["Amount (µg/L)"])
    assert first["facts"]["drawn"] == 35 and first["unplotted"]["count"] == 1
    assert first["facts"]["analytes"] == {
        "id_column": HEAD[0],
        "samples": 12,
        "factor": HEAD[1],
        "groups": 2,
        "panel": HEAD[2],
        "panels": 3,
        "shared_y": False,
        "unused_position": HEAD[3] if HEAD[3] in head else None,
    }
    assert R.named_figure(entry, s, None, {})
    assert _answers(entry, s, {"x": "none", "group": "Treatment"}) == {}
    if "pos x" in head:
        explicit = _items(tmp_path, head, rows, hint="x=pos x, y=Amount (µg/L)")[0]["values"]
        assert explicit["x"] == "pos x"
        assert not R.named_figure(entry, s, None, {"x": "pos x"})


@pytest.mark.parametrize(
    "head",
    [
        ["样本编号", "处理", "化合物名称", "pos_y", "含量 (mg/L)"],
        ["SubjectID", "Group", "Biomarker", "x_pos", "Intensity [a.u.]"],
        ["sample_no", "Genotype", "metabolite-name", "POS X", "nmol/L"],
        ["Subject ID", "Conditioning", "Analyte", "pos_x", "Abundance (wt%)"],
        ["样本", "样本类型", "待测物", "pos y", "浓度 [mg/L]"],
        ["Specimen", "Experimental condition", "Biomarker", "x pos", "Measurement (ppm)"],
    ],
)
def test_names_and_units_come_from_current_headers(tmp_path, head):
    rows = measured()
    for row in rows:
        row[0] = int(row[0][1]) * 10 + int(row[0][-1]) + 1
    got = _items(tmp_path, head, rows)
    assert [it["title_code"] for it in got] == ["points_mean", "box_points", "scatter"]
    assert got[0]["values"]["facet"] == head[2]
    assert got[0]["values"]["x"] == head[1] and got[0]["values"]["y"] == [head[4]]
    assert got[1]["facts"]["analytes"]["shared_y"]
    assert got[2]["facts"]["analytes"]["unused_position"] is None
    assert got[2]["values"]["x"] == head[3] and got[2]["values"]["group"] == head[1]


@pytest.mark.parametrize("missing", ["NA", "N/A", "#N/A"])
def test_text_missing_is_reported_and_never_turned_into_zero(tmp_path, missing):
    head = ["Subject ID", "Trt", "Biomarker", "Concentration (µg/L)"]
    rows = [r[:3] + r[4:] for r in measured()]
    assert rows[0][-1] == 0
    rows[2][-1] = missing
    entry, s = _read(tmp_path, head, rows)
    ask = _candidates(s)
    assert isinstance(ask, R.MixedCells)
    assert ask.columns[0]["preview"][0]["text"] == missing
    assert R.named_figure(entry, s, None, {})
    # 同一列既有空格，也有明确的缺失标记。不能把两种合并报成一行，或把一行报两次。
    rows[8][-1] = ""
    items = _items(tmp_path, head, rows)
    assert len(items) == 2
    for it in items:
        assert it["values"]["facet"] == "Biomarker" and it["values"]["x"] == "Trt"
        assert it["unplotted"]["count"] == it["facts"]["skipped_missing"] == 2
        assert it["cells"][0]["ignored"] == 1
        assert it["facts"]["drawn"] == 34
        assert it["facts"]["analytes"]["samples"] == 12
    skip = R.CellRule(head[-1], "skip")
    for it in _candidates(s, cells={head[-1]: skip}).items:
        assert it.recipe.cells == (skip,) and it.recipe.convention == "analytes"
    # 自定义映射必须仍然走用户选的流程。不能默认拿 skip 盖过去。
    rule = R.CellRule(head[-1], "map", ((missing, 2.5),))
    other = _candidates(s, cells={head[-1]: rule})
    assert not any(i.recipe.convention == "analytes" for i in getattr(other, "items", []))


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "incomplete",
        "moved",
        "regrouped",
        "shared position",
        "only one",
        "empty group",
        "missing identity",
        "pseudoreplicates",
        "mixed units",
        "censored",
        "unrecognized marker",
        "aggregate",
        "Dose (mg)",
        "pH",
        "Temperature (°C)",
        "Weight",
        "OD600",
        "Standard error of the mean",
        "Time (s)",
        "pos_y (mm)",
        "Value (SEM)",
        "Mean",
        "合计",
        "标准差",
        "SE",
        "Standard deviation",
        "Conditioning time",
        "Treatment intensity",
        "Acquisition order",
    ],
)
def test_uncertain_table_keeps_its_previous_result(tmp_path, monkeypatch, change):
    head, rows = HEAD.copy(), measured()
    if change == "duplicate":
        rows.append(rows[1].copy())
    elif change == "incomplete":
        rows.pop()
    elif change == "moved":
        rows[0][3] = 99
    elif change == "regrouped":
        rows[0][1] = "Rinsed"
    elif change == "shared position":
        for r in rows:
            r[3] = int(r[0][-1])
    elif change == "only one":
        for r in rows[1:6]:
            r[-1] = ""
    elif change in ("empty group", "missing identity"):
        rows[0][1 if change == "empty group" else 0] = ""
    elif change == "pseudoreplicates":
        for r in rows:
            r[-1] = r[3]
    elif change == "mixed units":
        rows[0][-1] = "10%"
    elif change in ("censored", "unrecognized marker"):
        rows[0][-1] = "<0.3" if change == "censored" else "Na"
    elif change == "aggregate":
        head[-1] = "Standard error of the mean"
    elif change in ("Mean", "合计", "标准差", "SE", "Standard deviation"):
        for r in rows:
            if r[0] == "R0-0":
                r[0] = change
    elif change == "Value (SEM)":
        head[-1] = change
    elif change in ("Conditioning time", "Treatment intensity", "Acquisition order"):
        head[1] = change
    elif change in ("Time (s)", "pos_y (mm)"):
        head[3] = change
    else:
        head.append(change)
        for i, r in enumerate(rows):
            r.append(25 if i % 2 == 0 else 60)
    _, s = _read(tmp_path, head, rows)
    actual = _candidates(s)
    # 关掉的只有新入口。原来该追问、该出图还是读不出来，连备选都要相同。
    monkeypatch.setattr(adf, "analyte_columns", lambda _s: None)
    assert actual == _candidates(s)


@pytest.mark.parametrize(
    "names,accepted",
    [
        (("Na", "Se", "Cl"), True),
        (("N", "P", "K"), True),
        (("NA", "Se", "Cl"), False),
        (("Na", "SE", "Cl"), False),
        (("N", "Glucose", "Protein"), False),
        (("Na", "Sample", "Mean"), False),
    ],
)
def test_chemical_symbols_are_case_sensitive_only_in_element_panels(tmp_path, names, accepted):
    rows = measured()
    for row in rows:
        row[2] = names[("Cu", "Zn", "Mg").index(row[2])]
    _, s = _read(tmp_path, HEAD, rows)
    result = _candidates(s)
    assert any(i.recipe.convention == "analytes" for i in getattr(result, "items", [])) == accepted
    # 只有整列都是元素符号时才有这个含义，组别和样本编号列继续拒绝疑似缺值。
    for row in rows:
        if row[1] == "Rinsed":
            row[1] = "NA"
    _, s = _read(tmp_path, HEAD, rows)
    assert not any(i.recipe.convention == "analytes" for i in getattr(_candidates(s), "items", []))


def test_other_series_stay_drawable(tmp_path):
    header = ["x[1] (s)", "y[1] (mV)", "x[2] (s)", "y[2] (mV)"]
    rows = [[i, i * i, i / 4, 9 - i] for i in range(6)]
    assert _items(tmp_path, header, rows)


def test_export_rebuilds_labels_and_points_or_stops_before_saving(tmp_path):
    """把导出的三个脚本交给另一个 Python。对照图上的点和图例，不用生产端分组函数推导答案。"""
    rows = measured()
    entry, s = _read(tmp_path, HEAD, rows)
    for cand in _candidates(s).items:
        built = T.render_recipe_script(entry, cand.recipe, data_rel=entry.path, stem="out")
        (tmp_path / built.runtime_name).write_bytes(built.runtime)
        (tmp_path / f"{cand.code}.py").write_text(built.script, encoding="utf-8")
    mixed = measured()
    mixed[1][-1] = "NA"
    mixed_entry, m = _read(tmp_path, HEAD, mixed)
    skip = R.CellRule(HEAD[-1], "skip")
    picked = _candidates(m, cells={HEAD[-1]: skip}).items[0].recipe
    assert picked.convention == "analytes"
    built = T.render_recipe_script(mixed_entry, picked, data_rel=entry.path, stem="out")
    (tmp_path / "missing.py").write_text(built.script, encoding="utf-8")

    def table(name, header, records):
        lines = [",".join(map(str, row)) for row in (header, *records)]
        (tmp_path / f"{name}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

    table("t", HEAD, rows)
    table("omission", HEAD, mixed)
    mixed[1][-1] = "<0.2"
    table("censored", HEAD, mixed)
    # 换列序、颠倒并改写组名、新增一整组、缺一格，三个候选应保留其余 44 个点。
    for r in rows:
        r[1] = {"Untreated": "Dry", "Rinsed": "Wet"}[r[1]]
    rows[5][-1] = ""
    rows.extend(
        [f"extra-{i}", "New", ion, 20 + i, 300 * k + i]
        for i in range(3)
        for k, ion in enumerate(("Cu", "Zn", "Mg"), start=1)
    )
    cols = [4, 2, 1, 3, 0]
    table("moved", [HEAD[c] for c in cols], [[r[c] for c in cols] for r in reversed(rows)])
    table("units", [*HEAD[:-1], "Amount (mg/L)"], rows)
    table("extra", [*HEAD, "pH"], [[*r, 7] for r in rows])
    table("duplicate", HEAD, [*rows, rows[0]])
    table("incomplete", HEAD, rows[:-1])
    rows[1][1] = "Wet"
    table("regrouped", HEAD, rows)
    inspector = """
import json, re, runpy, shutil, sys
from pathlib import Path
from matplotlib import pyplot as plt
from matplotlib.colors import to_hex
sys.path.insert(0, str(Path.cwd()))
output = Path("out.pdf")
for code in ("points_mean", "box_points"):
    runpy.run_path(code + ".py", run_name="__main__")
    for ax in plt.gcf().axes:
        assert len(ax.get_xticklabels()) == 2
        assert all(t.get_text().endswith("(n = 6)") for t in ax.get_xticklabels())
    output.unlink()
    plt.close("all")
for name in ["units", "extra", "duplicate", "incomplete", "regrouped"]:
    shutil.copy(name + ".csv", "t.csv")
    try:
        runpy.run_path("points_mean.py", run_name="__main__")
    except ValueError as e:
        assert not output.exists() and str(e)
        print("STOP", name, str(e))
    else:
        raise AssertionError(name)
shutil.copy("censored.csv", "t.csv")
try:
    runpy.run_path("missing.py", run_name="__main__")
except ValueError as e:
    assert not output.exists() and "numeric analyte" in str(e)
    print("STOP changed marker", str(e))
else:
    raise AssertionError("censored")
shutil.copy("omission.csv", "t.csv")
runpy.run_path("missing.py", run_name="__main__")
cu = next(ax for ax in plt.gcf().axes if ax.get_title() == "Cu")
assert cu.get_xticklabels()[0].get_text().endswith("(n = 5)")
assert sorted(y for c in cu.collections for x,y in c.get_offsets() if x < 0.5) == [0,0.5,0.75,1,1.25]
output.unlink()
plt.close("all")
shutil.copy("moved.csv", "t.csv")
for code in ("points_mean", "box_points", "scatter"):
    runpy.run_path(code + ".py", run_name="__main__")
    assert output.stat().st_size > 0
    output.unlink()
    axes = plt.gcf().axes
    assert len(axes) == 3
    assert (len({a.get_ylim() for a in axes}) == 1) == (code == "box_points")
    if code == "scatter":
        leg = axes[0].get_legend()
        names = {to_hex(h.get_facecolor()): t.get_text()
                 for h, t in zip(leg.legend_handles, leg.get_texts())}
        assert set(names.values()) == {"New", "Dry", "Wet"}
    obs = []
    for ax in axes:
        labels = [re.sub(r"\\s*\\(n = \\d+\\)$", "", t.get_text()) for t in ax.get_xticklabels()]
        if code != "scatter":
            assert set(labels) == {"New", "Dry", "Wet"}
        for series in ax.collections:
            pts = series.get_offsets()
            for x, y in pts:
                if code == "scatter":
                    group = names[to_hex(series.get_facecolors()[0])]
                    at = float(x)
                else:
                    group = labels[round(float(x))]
                    at = None
                    if code == "points_mean":
                        assert series.get_zorder() > ax.lines[0].get_zorder()
                obs.append([ax.get_title(), group, at, float(y)])
    print("OBS", code, json.dumps(sorted(obs)))
    plt.close("all")
"""
    run = subprocess.run(
        [sys.executable, "-I", "-c", inspector],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MPLBACKEND": "Agg", "PYTHONIOENCODING": "utf-8"},
        timeout=90,
    )
    assert run.returncode == 0, run.stderr[-1600:]
    assert run.stdout.count("Skipped 1 missing analyte reading.") == 4
    assert run.stdout.count("STOP ") == 6
    assert "Column names or units changed" in run.stdout
    rows[1][1] = "Dry"
    observed = [ln.split(" ", 2) for ln in run.stdout.splitlines() if ln.startswith("OBS ")]
    assert len(observed) == 3
    for _, code, values in observed:
        expected = [
            [panel, group, at if code == "scatter" else None, y]
            for _id, group, panel, at, y in rows
            if y != ""
        ]
        assert len(expected) == 44
        assert json.loads(values) == sorted(expected)


LONG_PANELS = (
    "2,4-Dihydroxy-7-methoxy-1,4-benzoxazin-3-one glucoside",
    "2-(2,4-Dihydroxy-7,8-dimethoxy)-1,4-benzoxazin-3-one",
    "6-Methoxy-benzoxazolin-2-one (MBOA)",
    "2-Hydroxy-4,7-dimethoxy-1,4-benzoxazin-3-one",
    "DIMBOA-glucoside",
    "HMBOA",
)
ZH_PANELS = (
    "二羟基甲氧基苯并噁嗪酮葡萄糖苷",
    "甲氧基苯并噁唑啉酮",
    "羟基甲氧基苯并噁嗪酮",
    "丁香酸",
    "阿魏酸",
    "咖啡酸",
)
LONG_GROUPS = (
    "Nitrogen-deficient soil with herbivory",
    "Full nutrient control without herbivory",
)


def _table(groups, panels, n=5):
    return [
        [f"S{g}-{i}", group, panel, (j + 1) ** 3 * (6 + (i * 7 + j * 3 + g) % 9)]
        for g, group in enumerate(groups)
        for i in range(n)
        for j, panel in enumerate(panels)
    ]


PLAIN = ["Sample", "Genotype", "Compound", "Amount"]

#: 在另一个 Python 里跑导出脚本，回报每张图的版面
GEOMETRY = """
import json, runpy, sys
from pathlib import Path
from matplotlib import pyplot as plt
sys.path.insert(0, str(Path.cwd()))
for code in sys.argv[1:]:
    runpy.run_path(code + ".py", run_name="__main__")
    fig = plt.gcf()
    fig.canvas.draw()
    W, H = fig.get_size_inches() * fig.dpi
    texts, sides, axes = [], [], []
    for a, ax in enumerate(fig.axes):
        sides.append(min(ax.bbox.width, ax.bbox.height) / fig.dpi * 25.4)
        ticks = []
        for axis, lim in ((ax.xaxis, ax.get_xlim()), (ax.yaxis, ax.get_ylim())):
            lo, hi = sorted(lim)
            ticks += [
                t.label1 for t in axis.get_major_ticks()
                if lo <= t.get_loc() <= hi and t.label1.get_visible()
            ]
        legend = ax.get_legend().get_texts() if ax.get_legend() else []
        for t in [ax.title, ax.xaxis.label, ax.yaxis.label, *ticks, *legend]:
            if t.get_visible() and t.get_text():
                texts.append(t)
        axes.append({
            "title": ax.get_title(),
            "xt": [t.get_text() for t in ax.get_xticklabels() if t.get_visible()],
            "xl": ax.get_xlabel(),
            "ylim": list(ax.get_ylim()),
            "yt": [float(v) for v in ax.get_yticks() if ax.get_ylim()[0] <= v <= ax.get_ylim()[1]],
            "points": [
                [float(x), float(y), bool(c.get_clip_on())]
                for c in ax.collections for x, y in c.get_offsets()
            ],
        })
    texts += [t for key in fig.legends for t in key.get_texts()]
    boxes = [t.get_window_extent() for t in texts]
    overlap = [
        [texts[i].get_text(), texts[j].get_text()]
        for i in range(len(boxes)) for j in range(i + 1, len(boxes))
        if min(boxes[i].x1, boxes[j].x1) - max(boxes[i].x0, boxes[j].x0) > 1
        and min(boxes[i].y1, boxes[j].y1) - max(boxes[i].y0, boxes[j].y0) > 1
    ]
    outside = [
        t.get_text() for t, b in zip(texts, boxes)
        if b.x0 < -1 or b.y0 < -1 or b.x1 > W + 1 or b.y1 > H + 1
    ]
    print("GEO", json.dumps({
        "code": code, "height": float(fig.get_figheight()) * 25.4, "overlap": overlap, "outside": outside, "side": min(sides),
        "font": min(t.get_fontsize() for t in texts),
        "turned": sorted({t.get_rotation() for ax in fig.axes for t in ax.get_xticklabels()}),
        "axes": axes,
    }))
    plt.close("all")
"""


def _quoted(tmp_path, head, rows):
    """化学名里有逗号，按 CSV 规则写。"""
    path = tmp_path / "t.csv"
    with path.open("w", encoding="utf-8", newline="") as out:
        csv.writer(out, lineterminator="\n").writerows([head, *rows])
    return adf.profile_folder(tmp_path).tables[0], adf.inspect_data_source(path, v2=True)


def _render(tmp_path, head, rows):
    entry, s = _quoted(tmp_path, head, rows)
    got = _candidates(s)
    codes = []
    for cand in got.items:
        built = T.render_recipe_script(entry, cand.recipe, data_rel=entry.path, stem="out")
        (tmp_path / built.runtime_name).write_bytes(built.runtime)
        (tmp_path / f"{cand.code}.py").write_text(built.script, encoding="utf-8")
        assert cand.recipe.convention == "analytes"
        codes.append(cand.code)
    run = subprocess.run(
        [sys.executable, "-I", "-c", GEOMETRY, *codes],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MPLBACKEND": "Agg", "PYTHONIOENCODING": "utf-8"},
        timeout=180,
    )
    assert run.returncode == 0, run.stderr[-1600:]
    return [json.loads(ln[4:]) for ln in run.stdout.splitlines() if ln.startswith("GEO ")]


@pytest.mark.parametrize(
    "groups,panels",
    [
        (("WT", "bx1"), LONG_PANELS),
        (LONG_GROUPS, LONG_PANELS),
        (tuple(f"Nitrogen-deficient treatment {i}" for i in range(8)), ("a1", "a2", "a3", "a4")),
        (("野生型对照组植株", "苯并噁嗪合成缺失突变体"), ZH_PANELS),
    ],
    ids=["long panels", "long groups", "eight groups", "chinese"],
)
def test_long_names_wrap_without_collisions(tmp_path, groups, panels):
    for got in _render(tmp_path, PLAIN, _table(groups, panels)):
        code = got["code"]
        assert not got["overlap"] and not got["outside"], (code, got["overlap"], got["outside"])
        assert got["side"] >= 25 and got["font"] >= 7, (code, got["side"], got["font"])
        assert got["turned"] == [0], code
        assert all(a["title"].count("\n") < 3 for a in got["axes"]), code
        assert ["".join(a["title"].split()) for a in got["axes"]] == [
            "".join(p.split()) for p in panels
        ]


def test_counts_stay_on_every_row_when_they_differ(tmp_path):
    rows = _table(LONG_GROUPS, LONG_PANELS)
    rows[0][-1] = ""
    for got in _render(tmp_path, PLAIN, rows)[:1]:
        named = [a for a in got["axes"] if a["xt"]]
        assert any("n = 4" in t for a in named for t in a["xt"])
        assert got["axes"][0]["xt"], "第一格的样本量与下面的格不同，不能省"


def test_names_that_cannot_fit_keep_the_previous_figure(tmp_path, monkeypatch):
    long = "Averylongunbrokencompoundname" * 8
    _, s = _read(tmp_path, PLAIN, _table(("WT", "bx1"), (long + "A", long + "B")))
    actual = _candidates(s)
    monkeypatch.setattr(adf, "analyte_columns", lambda _s: None)
    assert actual == _candidates(s)


def test_model_gets_the_same_examples_and_preview_as_for_other_tables(tmp_path, monkeypatch):
    entry, s = _read(tmp_path, HEAD, measured())

    def payloads():
        return (
            roles.build_request(entry, s, None)[1],
            model.build_request(adf.profile_folder(tmp_path)).user,
            service.file_facts(tmp_path, entry.path),
            overview.overview(tmp_path, entry.path, outbound=True),
        )

    actual = payloads()
    assert "Rinsed" in actual[0] and actual[3]["preview_rows"]
    monkeypatch.setattr(adf, "analyte_columns", lambda _s: None)
    assert actual == payloads()


@pytest.mark.parametrize("sample", ["样品", "样品编号"])
def test_chinese_sample_headings(tmp_path, sample):
    got = _items(
        tmp_path, [sample, "组别", "化合物", "含量"], _table(("甲组", "乙组"), ("丁香酸", "阿魏酸"))
    )
    assert got[0]["facts"]["analytes"]["id_column"] == sample


def test_missing_first_reading_does_not_reorder(tmp_path):
    rows = _table(("Beta", "Alpha"), ("Zinc", "Copper"))
    rows[0][-1] = ""
    for i in range(2, 10, 2):
        rows[i][-1] = rows[i][-1] + 1
    for got in _render(tmp_path, PLAIN, rows):
        assert [a["title"] for a in got["axes"]] == ["Zinc", "Copper"], got["code"]
        labels = [t.split("\n")[0] for t in got["axes"][-1]["xt"]]
        assert labels == ["Beta", "Alpha"], got["code"]


def test_all_zero_and_non_negative_panels_start_at_zero(tmp_path):
    rows = _table(("WT", "bx1"), ("Cu", "Zn"))
    for row in rows:
        if row[2] == "Zn":
            row[-1] = 0
    points = _render(tmp_path, PLAIN, rows)[0]
    zn = points["axes"][1]
    assert zn["title"] == "Zn" and zn["ylim"][0] == 0 and min(zn["yt"]) >= 0
    assert len(zn["points"]) == 10 and not any(clip for _x, _y, clip in zn["points"])


def _proposed(tmp_path, rows, width, code="points_mean", head=PLAIN, fonts=None):
    """走出图接口（带这个栏宽的期刊规范），返回 `code` 那张候选的脚本版面；不走分面比较 / 没给这张 = None。"""
    root = tmp_path / str(width)
    (root / "d").mkdir(parents=True)
    with (root / "d" / "t.csv").open("w", encoding="utf-8", newline="") as out:
        csv.writer(out, lineterminator="\n").writerows([head, *rows])
    spec = None  # 150 mm 是不带期刊规范时的双栏图宽
    if width != 150 or fonts:
        spec = dict(profiles.load(), widths_mm={"single": width, "double": width})
        spec.pop("page_columns", None)
    got = propose.propose(
        root,
        project=str(root),
        folder="d",
        table="t.csv",
        render="lazy",
        understand=False,
        spec=spec,
        font_range=fonts,
    )
    codes = [it["title_code"] for it in got.get("items", [])]
    if codes[:1] != ["points_mean"] or "analytes" not in got["items"][0].get("facts", {}):
        return None
    if code not in codes:
        return None
    chosen = got["items"][codes.index(code)]["id"]
    propose.ensure_thumbnail(str(root), got["session"], chosen)
    session, item = propose.get_item(str(root), got["session"], chosen)
    script = session.dir / "tavotto_figures" / f"cand_{item.thumb.stem}.py"
    run = subprocess.run(
        [sys.executable, "-I", "-c", GEOMETRY, script.stem],
        cwd=script.parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MPLBACKEND": "Agg", "PYTHONIOENCODING": "utf-8"},
        timeout=180,
    )
    assert run.returncode == 0, run.stderr[-1600:]
    (geo,) = [json.loads(ln[4:]) for ln in run.stdout.splitlines() if ln.startswith("GEO ")]
    return geo


@pytest.mark.parametrize("width", [150, 120, 85])
@pytest.mark.parametrize(
    "groups,panels",
    [
        (tuple(f"Supplemented {i}" for i in range(6)), ("DIMBOA", "HMBOA")),
        (tuple(f"Treatment line {i}" for i in range(6)), LONG_PANELS),
        (tuple(f"Phosphorylation {i}" for i in range(5)), ("DIMBOA", "HMBOA", "MBOA", "AMPO")),
        (("WT", "bx1"), ("Phosphatidylethanolamine", "Sphingomyelinphosphodiesterase")),
        (LONG_GROUPS, LONG_PANELS),
        (("窒素欠乏土壌における食害処理グループ", "十分な栄養条件の対照グループ"), ZH_PANELS),
    ],
    ids=["one word", "narrow line", "five long words", "long titles", "long groups", "kana"],
)
def test_words_stay_whole_and_figures_stay_within_the_page(tmp_path, width, groups, panels):
    rows = _table(groups, panels)
    got = _proposed(tmp_path, rows, width)
    if got is None:  # 这个栏宽排不下：保持原来的首图
        assert width < 150, "默认栏宽下这些名称都排得下"
        return
    assert got["height"] <= 230.5 and got["side"] >= 25 and got["font"] >= 7, got
    assert not got["overlap"] and not got["outside"], (got["overlap"], got["outside"])
    assert got["turned"] == [0]
    written = [a["title"] for a in got["axes"]]
    written += [t.split("\n(n = ")[0] for a in got["axes"] for t in a["xt"]]
    for text in written:
        (name,) = [n for n in (*groups, *panels) if "".join(n.split()) == "".join(text.split())]
        at = 0
        for line in text.split("\n")[:-1]:
            at = name.index(line, at) + len(line)
            around = name[at - 1 : at + 1]
            assert not (around.isascii() and around.isalnum()), (width, text)


@pytest.mark.parametrize("width", [150, 120, 85])
@pytest.mark.parametrize(
    "groups",
    [
        LONG_GROUPS,
        (
            "Low phosphorus supply plus drought stress and repeated herbivory",
            "Full nutrient control without any herbivory treatment applied",
        ),
        ("Phosphatidylethanolaminedeficientmutantline", "Glycerophosphoinositoloverexpressorline"),
    ],
    ids=["long", "longer", "unbreakable"],
)
@pytest.mark.parametrize("panels", [("DIMBOA", "HMBOA"), ("DIMBOA", "HMBOA", "MBOA", "AMPO")])
def test_position_scatter_is_readable_or_not_offered(tmp_path, width, groups, panels):
    head = [*PLAIN, "pos_x"]
    rows = [
        [*row, 1.5 * int(row[0][1]) * 5 + 1.5 * int(row[0][-1])] for row in _table(groups, panels)
    ]
    got = _proposed(tmp_path, rows, width, "scatter", head)
    if got is None:  # 这个栏宽放不下位置图：不给这一张
        assert width < 150 or len(groups[0]) > 40
        return
    assert got["height"] <= 230.5 and got["side"] >= 25, got
    assert not got["outside"] and not got["overlap"], (got["outside"], got["overlap"])


def test_journal_font_range_lets_names_shrink_to_its_lower_limit(tmp_path):
    """期刊给了 7–10 pt：正文从 10 pt 起，名称放不下时可以退到 7 pt，不能因为 10 pt 放不下就不给分面比较。"""
    panels = ("DIMBOA", "HMBOA")
    rows = _table(tuple(f"Supplemented {i}" for i in range(6)), panels)
    got = _proposed(tmp_path, rows, 150, fonts={"min_pt": 7, "max_pt": 10})
    assert got, "7 pt 排得下，应当给分面比较"
    assert got["height"] <= 230.5 and got["side"] >= 25 and 7 <= got["font"] < 10, got
    assert not got["overlap"] and not got["outside"], (got["overlap"], got["outside"])
