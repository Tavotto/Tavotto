"""A passing worksheet decision requires the right range, roles, units and outcome for that request."""

from __future__ import annotations

import pytest

from scripts.eval.scientific_charts import panel_context as audit


def case(key):
    return audit.cases([key])[1][0]


def test_cases_separate_whole_sheets_regions_and_text_requests():
    books, cases = audit.cases()
    assert len(cases) == 23 and len(books) == 7
    assert {q["file"] for q in cases} == set(books)
    assert len({(q["file"], q["sheet"], q["region"], q.get("hint")) for q in cases}) == len(cases)
    assert all(audit.digest(audit.DATA / name) == expected for name, expected in books.items())
    with pytest.raises(ValueError):
        audit.cases(["unknown"])


def test_labels_are_read_without_running_the_script():
    text = "raise AssertionError()\nXLABEL = 'α'\nYLABELS = ['x', 'y']\n"
    assert audit.script_labels(text) == {"XLABEL": "α", "YLABELS": ["x", "y"]}
    with pytest.raises(ValueError):
        audit.script_labels("YLABEL = str(3)")


def test_summary_needs_a_refusal_and_no_menu_entry():
    q = case("C03")
    nothing = dict(kind="nothing", reasons=["too_few_points"], items=[])
    assert audit.matches(q, nothing)
    assert not audit.matches(q, dict(nothing, kind="data_header_invalid"))
    assert not audit.matches(q, dict(nothing, menu="Mean"))
    assert not audit.matches(q, dict(nothing, menu=None, listed=True))
    assert not audit.matches(q, dict(nothing, items=[{}]))


def test_two_rows_require_confirmation_and_the_right_neighbour():
    q = case("C15")
    chart = dict(
        title_code="points_mean",
        values=dict(
            y=["UI", "STM"], stack=["UI", "STM"], layers=[dict(mark="jitter", summary="none")]
        ),
        labels={"YLABEL": "Sirt1"},
    )
    data = dict(
        kind="candidates",
        confirmed=True,
        menu="D · Sirt1",
        items=[chart],
        numeric=dict(UI=2, STM=2),
    )
    assert audit.matches(q, data)
    assert not audit.matches(q, dict(data, confirmed=False))
    assert not audit.matches(q, dict(data, menu="C · Sirt1"))
    assert not audit.matches(q, dict(data, menu=None))
    assert not audit.matches(q, dict(data, numeric=dict(UI=3, STM=1)))
    chart["labels"]["YLABEL"] = "Sirt3"
    assert not audit.matches(q, data)


def test_source_and_exact_missing_column_matter_even_when_counts_match():
    q = case("C10")
    chart = dict(
        title_code="scatter",
        values=dict(x=q["x"], y=q["y"], group="Source", layers=audit.POINTS),
        labels=dict(XLABEL=q["labels"][0], YLABEL=q["labels"][1]),
        facts=dict(drawn=164),
    )
    data = dict(
        kind="candidates",
        confirmed=False,
        menu=q["menu"],
        items=[chart],
        sources=q["sources"],
        skipped=q["omitted"],
    )
    assert audit.matches(q, data)
    assert not audit.matches(q, dict(data, sources=["all"]))
    assert not audit.matches(
        q,
        dict(data, skipped=[*q["omitted"][:-1], dict(row=181, column="B/Ca", reason="y_missing")]),
    )
    chart["values"]["group"] = "Species"
    assert not audit.matches(q, data)


def test_correct_role_with_an_unformatted_or_transposed_axis_is_not_enough():
    q = case("C20")
    chart = dict(
        title_code="scatter_fit",
        values=dict(x="δ18O", y=["δ2H"]),
        labels=dict(XLABEL="δ$^{18}$O", YLABEL="δ$^{2}$H"),
    )
    data = dict(kind="candidates", confirmed=False, items=[chart])
    assert audit.matches(q, data)
    chart["labels"] = dict(XLABEL="δ18O", YLABEL="δ2H")
    assert not audit.matches(q, data)
    chart["labels"] = dict(XLABEL="δ$^{2}$H", YLABEL="δ$^{18}$O")
    assert not audit.matches(q, data)


def test_three_of_five_samples_or_one_missing_intensity_fails():
    q = case("C21")
    labels = dict(XLABEL=q["labels"][0], YLABEL=q["labels"][1], YLABELS=q["labels"][2:])
    chart = dict(title_code="line_points", values=dict(x=q["x"], y=q["y"]), labels=labels)
    offset = dict(chart, title_code="offset_lines")
    data = dict(
        kind="candidates",
        confirmed=False,
        items=[chart, offset],
        numeric=dict.fromkeys([q["x"], *q["y"]], 1392),
    )
    assert audit.matches(q, data)
    assert not audit.matches(q, dict(data, items=[chart]))
    data["numeric"][q["y"][-1]] = 1391
    assert not audit.matches(q, data)
    data["numeric"][q["y"][-1]] = 1392
    chart["values"] = dict(x=q["x"], y=q["y"][:3])
    assert not audit.matches(q, data)


def test_results_with_equal_counts_still_surface_a_regression():
    yes, no = dict(matched=True), dict(matched=False)
    before = dict(manifest="same", results=dict(a=yes, b=no))
    now = dict(manifest="same", results=dict(a=no, b=yes))
    assert audit.compare(now, before) == dict(gained=["b"], lost=["a"])
    with pytest.raises(ValueError):
        audit.compare(dict(now, manifest="other"), before)


def test_each_clock_is_checked_by_column_and_time_count():
    q = case("C17")
    items = []
    counts = {}
    for series in q["series"]:
        ys = [series["name"] + " · " + col for col in series["columns"]]
        counts.update(dict.fromkeys(ys, series["count"]))
        items.append(
            dict(
                title_code="scatter",
                quantity=series["name"],
                values=dict(x="time h", y=ys, layers=audit.POINTS),
                labels=dict(XLABEL="time (h)", YLABEL=series["name"], YLABELS=series["columns"]),
            )
        )
    data = dict(kind="candidates", confirmed=False, menu="Figure 1h", items=items, numeric=counts)
    assert audit.matches(q, data)
    assert not audit.matches(q, dict(data, items=items[:1]))
    counts["eGFP.OR3 · L"] -= 1
    counts["ddPCR 2-LTR · P"] += 1
    assert not audit.matches(q, data)


def test_same_length_error_columns_are_not_interchangeable():
    q = case("C19")
    chart = dict(
        title_code="points_err",
        values=dict(x="Age", y=q["y"]),
        labels=dict(XLABEL=q["labels"][0], YLABEL=q["labels"][1]),
        error_source="column",
        error_column="δ18Osw-uncertainty",
    )
    first = dict(
        title_code="points_err",
        values=dict(x="Age", y=["BWT"]),
        labels=dict(XLABEL="Age (ka BP)", YLABEL="BWT (℃)"),
        error_source="column",
        error_column="BWT-uncertainty",
    )
    data = dict(kind="candidates", confirmed=False, items=[first, chart])
    assert audit.matches(q, data)
    chart["error_column"] = "BWT-uncertainty"
    assert not audit.matches(q, data)
