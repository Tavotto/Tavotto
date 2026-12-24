"""表头已经写明怎么排的宽表（ADR 0178 修订 2026-12-24，`docs/rules/backend/ai-data-figure.md`）。

看护的判据：处理条件各占一列、同一个量各组一列、编了号的个体各占一列、每两列一组 x / y、样本量与 P 值不当数据；
名字证据不全（有一列说的是时间 / 波长、下层不是同一个量）就照旧，不猜。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_conventions as C, ai_data_figure as adf, ai_data_recipe as R

COUNTS = "-drug,uninfected,-VSV-G,5 µM EFV,20 µM AZT\n" + "".join(
    f"{8 - i % 5},0,0,{i % 2},{i % 3}\n" for i in range(12)
)
DOSED = "Time,250nM GDI -Ypt10,250nM GDI +Ypt10,0nM GDI +Ypt10\n" + "".join(
    f"30,{0.9 + i / 50},{1.4 + i / 9},{0.97 - i / 70}\n" for i in range(3)
)


def summary(tmp_path, text):
    p = tmp_path / "t.csv"
    p.write_text(text, encoding="utf-8")
    return adf.inspect_data_source(p, v2=True)


@pytest.mark.parametrize(
    ("cols", "want"),
    [
        (["-drug", "uninfected", "5 µM EFV"], True),
        (["control", "+Ypt10", "-Ypt10"], True),
        (["10 mg/kg DrugA", "20 mg/kg DrugA", "vehicle"], True),
        (["-drug", "+drug"], False),  # 两列也可能是同一批样品的两种测法
        (["Time", "5 µM EFV", "20 µM EFV"], False),
        (["wavelength", "+Ypt10", "-Ypt10"], False),
        (["control", "uninfected", "5 µM EFV"], False),  # 只有一列写明加了什么
        (["5 µM", "10 µM", "20 µM"], False),  # 只有数和单位：可能是一组曲线
        (["0 min", "5 min", "10 min"], False),
        (["-1", "-2", "-3"], False),
    ],
)
def test_all_conditions_needs_every_name_to_be_a_treatment(cols, want):
    assert C.all_conditions(cols) is want


def test_count_columns_with_all_zero_groups_are_still_groups(tmp_path):
    s = summary(tmp_path, COUNTS)
    assert R.named_groups(s) == tuple(s.columns)


def test_a_constant_time_column_is_not_a_group(tmp_path):
    s = summary(tmp_path, DOSED)
    assert R.named_groups(s) == tuple(s.columns[1:])


def test_a_time_column_that_moves_keeps_its_curves(tmp_path):
    text = DOSED.replace("30,", "10,", 1).replace("\n30,", "\n20,", 1)
    s = summary(tmp_path, text)
    assert R.named_groups(s) is None


@pytest.mark.parametrize("name", ["BWT-uncertainty", "BWT uncertainty", "uncertainty BWT"])
def test_uncertainty_is_the_error_of_its_measurement(name):
    assert adf.error_match(name, ["Age", "BWT"]) == ("unknown", ["BWT"])


def top(tmp_path, text):
    p = tmp_path / "t.csv"
    p.write_text(text, encoding="utf-8")
    values = adf.inspect_data_source(p, v2=True)
    out = R.default_candidates(adf.profile_folder(tmp_path), confirmed=R.Confirmed(), values=values)
    assert isinstance(out, R.Candidates), out
    return out.items[0].recipe


def table(header, rows):
    return ",".join(header) + "\n" + "".join(",".join(map(str, r)) + "\n" for r in rows)


VELOCITY = table(
    [f"{g} · Recoil velocity (µm/s)" for g in ("WtX", "RokX", "MbsX")],
    [(1 + i * 37 % 61 / 70, 0.7 + i * 23 % 53 / 80, 1.5 - i * 29 % 47 / 90) for i in range(12)],
)
ANIMALS = table(
    ["wt · Time (h)", *(f"Animal{k} · Curvature (1/µm)" for k in (1, 2, 4))],
    [(i, (i - 5) / 90, (4 - i) / 80, i / 300) for i in range(10)],
)
SPECTRA = table(
    ["A · Wavenumbers (cm-1)", "A · Absorbance", "B · Wavenumbers (cm-1)", "B · Absorbance"],
    [(1000 + 4 * i, 0.1 + i % 7 / 50, 1002 + 4 * i, 0.2 + i % 5 / 40) for i in range(40)],
)


def test_one_quantity_per_group_is_compared_not_joined(tmp_path):
    rec = top(tmp_path, VELOCITY)
    assert rec.family == "comparison"
    assert rec.stack_labels == ("WtX", "RokX", "MbsX")


def test_numbered_animals_are_repeats_of_one_condition(tmp_path):
    rec = top(tmp_path, ANIMALS)
    assert rec.x == "wt · Time (h)" and len(rec.stack) == 3
    assert len(set(rec.stack_labels)) == 1


def test_samples_with_numbers_are_not_merged(tmp_path):
    rec = top(tmp_path, ANIMALS.replace("Animal", "Alloy"))
    assert not rec.stack


def test_named_pairs_each_keep_their_own_x_and_the_infrared_direction(tmp_path):
    rec = top(tmp_path, SPECTRA)
    assert rec.stack_xs == ("A · Wavenumbers (cm-1)", "B · Wavenumbers (cm-1)")
    assert rec.stack_labels == ("A", "B")
    assert rec.convention == "reversed_x"


@pytest.mark.parametrize(
    "cols",
    [
        ["A · Time (s)", "A · Force (N)", "B · Force (N)", "B · Time (s)"],
        ["A · Time (s)", "A · Force (N)", "A · Time (s)", "A · Force (N)"],
        ["A · Time (s)", "A · Force (N)", "B · Time (s)", "B · Strain"],
        ["A · Force (N)", "A · Strain", "B · Force (N)", "B · Strain"],
        ["time_1", "force_1", "time_2", "force_2"],
        ["A · Time (s)", "A · Force (N)"],
    ],
)
def test_pairs_without_full_evidence_are_left_alone(cols):
    assert C.named_pairs(cols) is None


@pytest.mark.parametrize(
    "cols",
    [
        ["A · Time (s)", "B · Time (s)", "C · Time (s)"],
        ["1 · Force (N)", "2 · Force (N)", "3 · Force (N)"],
        ["A · Force (N)", "B · Force (N)"],
        ["A · Force (N)", "B · Force (N)", "C · Strain (%)"],
        ["A · yes", "B · yes", "C · yes"],
    ],
)
def test_groups_need_one_measured_quantity_with_a_unit(cols):
    assert not C.one_quantity_groups(cols)


def test_sample_size_and_p_value_are_not_the_measurement(tmp_path):
    header = ["Stage", "Mean volume", "sd", "n(cells)", "P value*"]
    rows = [(f"st{i}", 130 + 30 * i, 5 + i, 40 - i, 0.01 * i) for i in range(6)]
    assert R.sample_size_columns(summary(tmp_path, table(header, rows))) == header[3:]
    rec = top(tmp_path, table(header, rows))
    assert rec.y == ("Mean volume",) and rec.err == "sd"


def test_n_is_set_aside_when_the_error_column_is_mostly_dashes(tmp_path):
    rows = [(f"st{i % 3}", 130 + 7 * i, "-" if i % 2 else 5 + i, 1 + i % 4) for i in range(12)]
    rec = top(tmp_path, table(["Stage", "mean volume", "sd", "n"], rows))
    assert rec.y == ("mean volume",)


def test_n_alone_stays_an_ordinary_column(tmp_path):
    s = summary(tmp_path, table(["time", "n"], [(i, i * i + 3) for i in range(8)]))
    assert R.sample_size_columns(s) == []


MANY = table(
    [f"{d} nM GDI {sign}Ypt10" for d in (0, 5, 10, 25, 50, 100) for sign in "+-"],
    [[round(1 + (i * 7 + k * 3) % 11 / 20, 3) for k in range(12)] for i in range(4)],
)
TWO_HALVES = table(
    [
        "WT · Time (h)",
        *(f"Animal{k} · Depth (µm) ({c})" for k, c in enumerate("BCD", 1)),
        "KO · Time (h)",
        *(f"Animal{k} · Depth (µm) ({c})" for k, c in enumerate("FGHI", 1)),
    ],
    [
        (i, *(i + k / 5 for k in range(3)), i + 0.5, *(i / 2 + k / 7 for k in range(4)))
        for i in range(9)
    ],
)


def test_named_conditions_are_not_cut_off_at_the_colour_limit(tmp_path):
    rec = top(tmp_path, MANY)
    assert rec.family == "comparison" and len(rec.stack) == 12
    assert rec.group is None  # 各组只占轴上一格，不靠颜色


def test_unnamed_columns_keep_the_old_limit(tmp_path):
    s = summary(
        tmp_path,
        table([f"v{k}" for k in range(12)], [[k + i for k in range(12)] for i in range(5)]),
    )
    assert not R.stack_ok(s, s.columns)


def test_each_half_keeps_its_own_time_column(tmp_path):
    rec = top(tmp_path, TWO_HALVES)
    assert rec.family == "trend" and rec.x == "Time (h)"
    assert rec.stack_labels == ("WT",) * 3 + ("KO",) * 4
    assert set(rec.stack_xs) == {"WT · Time (h)", "KO · Time (h)"}


@pytest.mark.parametrize(
    ("x2", "y2", "drawn"), [("s", "µm", True), ("min", "µm", False), ("s", "mm", False)]
)
def test_halves_measured_in_different_units_are_never_put_on_one_axis(tmp_path, x2, y2, drawn):
    """单位写在单位行里：两半的时间一个是 s、一个是 min，合画不会换算，时间位置就错了。"""
    names = ["WT · Time", *(f"Animal{k} · Depth ({c})" for k, c in enumerate("BCD", 1))]
    names += ["KO · Time", *(f"Animal{k} · Depth ({c})" for k, c in enumerate("FGHI", 1))]
    units = ["s", *["µm"] * 3, x2, *[y2] * 4]
    lines = [",".join(names), ",".join(units), *TWO_HALVES.strip().splitlines()[1:]]
    (tmp_path / "t.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    s = adf.inspect_data_source(tmp_path / "t.csv", v2=True)
    assert s.col_units[names[4]] == x2
    assert (R.xy_pairs(s) is not None) is drawn


@pytest.mark.parametrize(
    "cols",
    [
        ["A · Time (h)", "Animal1 · D (µm)", "Animal2 · D (µm)", "Animal3 · D (µm)"],
        ["A · Time (h)", *(f"Alloy{k} · D (µm)" for k in (1, 2, 3)), "B · Time (h)"]
        + [f"Alloy{k} · D (µm) (X)" for k in (1, 2, 3)],
        ["A · Time (h)", *(f"Animal{k} · D (µm)" for k in (1, 2, 3)), "B · Time (h)"]
        + [f"Animal{k} · Speed (m/s)" for k in (1, 2, 3)],
        ["A · Time (h)", *(f"Animal{k} · D (µm)" for k in (1, 2, 3)), "A · Time (h) (F)"]
        + [f"Animal{k} · D (µm) (G)" for k in (1, 2, 3)],
    ],
    ids=["one-condition", "samples", "two-quantities", "same-name"],
)
def test_halves_need_names_quantity_and_subjects(cols):
    assert C.named_segments(cols) is None


# ---- #3452 评审：计数列、写成大写字母的单位、单位行里的单位


@pytest.mark.parametrize(
    "cols, leaf",
    [
        (["A · Force (N)", "B · Force (N)"], "Force (N)"),
        (["A · 温度 (K)", "B · 温度 (K)", "C · 温度 (K)"], "温度 (K)"),
        (["A · Time (h) (B)", "B · Time (h) (D)"], "Time (h)"),
    ],
)
def test_unit_letters_are_not_column_marks(cols, leaf):
    assert C.same_leaf(cols)[0] == leaf


def test_leaves_with_different_units_are_different():
    assert C.same_leaf(["A · Load (N)", "B · Load (K)"]) is None
    assert C.unmarked(["Load (N)", "Speed"]) == ["Load (N)", "Speed"]
    assert C.unmarked(["Load (A)", "Load (C)"]) == ["Load", "Load"]


def test_counts_with_their_own_error_stay_measurements(tmp_path):
    rows = [[i, 5 + i % 3, 20 + i * 7 % 9, 1 + i % 2] for i in range(8)]
    s = summary(tmp_path, table(["Stage", "Mean mass", "count", "count_sd"], rows))
    assert "count" not in R.sample_size_columns(s)
    # 没有自己的误差列：照旧是样本量
    s = summary(tmp_path, table(["Stage", "Mean mass", "SEM", "count"], rows))
    assert R.sample_size_columns(s) == ["count"]


def test_shared_unit_in_the_units_row_reaches_the_axis(tmp_path):
    from types import SimpleNamespace

    from tavotto.engine import ai_data_template as T

    cols = tuple(f"Animal{i} · Curvature" for i in (1, 2, 3))
    rec = SimpleNamespace(stack=cols)
    units = SimpleNamespace(col_units=dict.fromkeys(cols, "1/µm"))
    assert T._value_label(rec, units) == "Curvature (1/µm)"
    mixed = SimpleNamespace(col_units=dict(zip(cols, ("1/µm", "1/µm", "mm"))))
    assert T._value_label(rec, mixed) == "Curvature"
