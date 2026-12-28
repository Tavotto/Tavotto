# ruff: noqa: F811 - project 是测试夹具
"""选区内既有原值又有汇总时，按原始条件逐段核验。不能按稀疏的日期分组或把标定行算作观测。"""

from __future__ import annotations

import ast
import statistics

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_layout as layout,
    ai_data_propose as proposal,
)
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read

VALUE = "Sigma (mN/m)"
HEAD = ["Date", "ID", "Rate", VALUE, "σ avg (mN/m)", "σ  std (mN/m) ", "N"]
AREAS = ("B4:I10", "B13:I25", "B28:I34")
ALL = "B4:I34"


def group(level, base):
    data = [v + base for v in (18, 23, 17, 26, 24, 20)]
    stats = [statistics.mean(data), statistics.stdev(data), len(data)]
    return [
        [
            None,
            level if i == 0 else None,
            "2019-01-01" if not i else "2019-01-02" if i == 3 else None,
            i + 1,
            3 + i / 7,
            x,
            *(stats if not i else []),
        ]
        for i, x in enumerate(data)
    ]


def observations():
    return [
        [None, "Calibration", 104, "Pa"],
        [],
        [],
        [None, "Condition", *HEAD],
        *group("Control", 130),
        [],
        [],
        [None, "Drug (µM)", *HEAD],
        *group(0.25, 50),
        *group(0.5, 20),
        [],
        [],
        [None, "Salt (mM)", *HEAD],
        *group(0.25, 0),
    ]


def test_joint_range_preserves_the_three_separate_choices_and_omits_calibration(tmp_path):
    p = book(tmp_path, observations())
    choices = {b["region"]: b for b in layout.data_blocks(p, "Raw")}
    assert set(choices) == {ALL, *AREAS}
    assert [choices[a]["columns"][0] for a in AREAS] == ["Condition", "Drug (µM)", "Salt (mM)"]
    assert choices[ALL]["rows"] == 24
    assert VALUE in choices[ALL]["title"]
    assert not layout.table_layout(p, "Raw")["reading"]["ok"]


@pytest.mark.parametrize(("area", "levels"), [(ALL, 4), (AREAS[1], 2)])
def test_summary_statistics_come_from_the_exact_rows_in_the_selection(project, area, levels):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    p = book(folder, observations())
    before = p.read_bytes()
    s = read(p, region=area)
    assert s.sections == "treatment_rows" and s.section_details[0] == VALUE
    labels = [row[0] for row in s.rows]
    if area == ALL:
        assert labels[::6] == ["Control", "Drug (µM) = 0.25", "Drug (µM) = 0.5", "Salt (mM) = 0.25"]
    else:
        assert labels == ["0.25"] * 6 + ["0.5"] * 6
    assert [float(row[-4]) for row in s.rows] == [observations()[n - 1][5] for n in s.row_numbers]
    out = propose(
        client, table=p.name, sheet="Raw", region=area, render="lazy", understand=False
    ).get_json()
    first = out["items"][0]
    assert first["title_code"] == "points_mean" and first["error"] == "sd"
    assert first["values"]["x"] == s.columns[0] and first["values"]["y"] == [VALUE]
    assert first["facts"]["drawn"] == 6 * levels and first["facts"]["groups"] == levels
    assert all("Date" not in (v["values"]["x"], v["values"]["group"]) for v in out["items"])
    result = commit(client, out["session"], first["id"]).get_json()
    assert result["task"]["outcome"] == "completed" and result["data_check"] != "mismatch"
    assert before == p.read_bytes()


@pytest.mark.parametrize(("area", "label"), [(AREAS[0], "Control"), (AREAS[2], "Salt (mM) = 0.25")])
def test_one_condition_keeps_the_label_and_raw_samples(tmp_path, area, label):
    p = book(tmp_path, observations())
    out = proposal.propose(
        tmp_path,
        project="p",
        folder=None,
        table=p.name,
        sheet="Raw",
        region=area,
        render="lazy",
        understand=False,
    )
    try:
        item = out["items"][0]
        assert item["title_code"] == "box_points_single"
        assert out["roles"]["options"]
        assert item["values"]["y"] == [VALUE] and item["values"]["x"] is None
        assert [v["mark"] for v in item["values"]["layers"]] == ["box", "jitter"]
        session, got = proposal.get_item("p", out["session"], item["id"])
        path = session.dir / "tavotto_figures" / (got.stem + ".py")
        labels = {
            line.targets[0].id: ast.literal_eval(line.value)
            for line in ast.parse(path.read_text(encoding="utf8")).body
            if isinstance(line, ast.Assign)
            and isinstance(line.targets[0], ast.Name)
            and line.targets[0].id in {"XLABEL", "YLABEL"}
        }
        assert labels == {"XLABEL": label, "YLABEL": VALUE}
    finally:
        if session_id := out.get("session"):
            proposal.discard("p", session_id)


@pytest.mark.parametrize("x", ["Rate", "Drug (µM)"])
def test_axis_override_can_use_the_original_numeric_column(tmp_path, x):
    path = book(tmp_path, observations())
    out = _proposed_items(
        tmp_path,
        table=path.name,
        sheet="Raw",
        region=AREAS[1],
        answers={"x": x, "y": VALUE, "group": "none"},
    )
    assert out[0]["values"]["x"] == x and out[0]["values"]["y"] == [VALUE]
    if x == "Drug (µM)":
        assert out[0]["title_code"] == "scatter" and out[0]["facts"]["drawn"] == 12
        assert all(v["title_code"] != "scatter_fit" for v in out)


@pytest.mark.parametrize(
    "i,j,change",
    [
        (3, 6, "ρ avg (mN/m)"),
        (3, 7, "σ std (MN/m)"),
        (3, 7, "σ sem (mN/m)"),
        (3, 5, "Stress (mN/m)"),
        (4, 6, 17),
        (4, 7, -2),
        (4, 8, 5),
        (5, 8, 6),
        (5, 1, "Next"),
        (5, 5, "n.d."),
        (5, 5, 500),
    ],
)
def test_conflicts_do_not_propagate_sparse_conditions(tmp_path, i, j, change):
    rows = observations()
    rows[i] += [None] * (9 - len(rows[i]))
    rows[i][j] = change
    path = book(tmp_path, rows)
    assert ALL not in {q["region"] for q in layout.data_blocks(path, "Raw")}
    try:
        s = read(path, region=AREAS[0])
    except adf.DataSourceError:
        return
    assert s.sections not in ("one_treatment", "treatment_rows")
    assert s.rows[1][0] != "Control"


def test_readback_revalidates_the_statistics_and_the_single_condition(tmp_path, monkeypatch):
    p = book(tmp_path, observations())
    mod = runtime(tmp_path, monkeypatch)
    for area in (AREAS[0], AREAS[1], ALL):
        s = read(p, region=area)
        assert s.sections in ("one_treatment", "treatment_rows")
        assert mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, area) == (
            s.columns,
            s.rows,
        )
    s = read(p, region=AREAS[0])
    for j, changed in [(1, "Treated"), (5, 91), (8, 5)]:
        rows = observations()
        rows[4][j] = changed
        p = book(tmp_path, rows)
        with pytest.raises(ValueError, match="data_header_invalid"):
            mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, AREAS[0])


@pytest.mark.parametrize("change", ["gap", "duplicate", "empty", "mixed"])
def test_only_unambiguous_and_complete_dose_groups_are_accepted(tmp_path, change):
    data = observations()
    if change == "gap":
        data.insert(15, [])
    else:
        data[19][1] = {"duplicate": "0.250", "empty": "NaN", "mixed": "treated"}[change]
    p = book(tmp_path, data)
    region = "B13:I26" if change == "gap" else AREAS[1]
    s = read(p, region=region)
    assert s.sections not in ("treatment_rows", "one_treatment")
    assert "Drug (µM)" not in s.groups


@pytest.mark.parametrize("stem", ["Velocity", "Resistance"])
def test_full_quantity_name_with_or_without_summary_units(stem):
    assert adf.treatment_headings([stem + " (Ω)", stem + " avg", stem + " std"])
    assert adf.treatment_headings([stem + " (Ω)", stem + " avg (Ω)", stem + " std (Ω)"])
    assert not adf.treatment_headings([stem + " (Ω)", stem + " avg (kΩ)", stem + " std (kΩ)"])


def test_spread_label_matches_the_marks_and_long_treatment_labels_wrap(tmp_path):
    p = book(tmp_path, observations())
    out = proposal.propose(
        tmp_path,
        project="p",
        folder=None,
        table=p.name,
        sheet="Raw",
        region=ALL,
        render="lazy",
        understand=False,
    )
    try:
        codes = set()
        for item in out["items"]:
            if item["title_code"] not in {"points_mean", "bar_error", "box_points"}:
                continue
            codes.add(item["title_code"])
            session, got = proposal.get_item("p", out["session"], item["id"])
            path = session.dir / "tavotto_figures" / (got.stem + ".py")
            code = ast.parse(path.read_text(encoding="utf8"))
            (ylabel,) = (
                ast.literal_eval(line.value)
                for line in code.body
                if isinstance(line, ast.Assign)
                and isinstance(line.targets[0], ast.Name)
                and line.targets[0].id == "YLABEL"
            )
            assert ylabel == (VALUE + " (mean ± SD)" if item.get("error") == "sd" else VALUE)
            assert any(
                isinstance(node, ast.keyword) and node.arg == "wrap" for node in ast.walk(code)
            )
        assert codes == {"points_mean", "bar_error", "box_points"}
    finally:
        proposal.discard("p", out["session"])
