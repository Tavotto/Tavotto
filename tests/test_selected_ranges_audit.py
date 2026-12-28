"""The range scorer must notice wrong units, missing individuals and per-case regressions."""

import re

import pytest

from scripts.eval.scientific_charts import selected_ranges as audit


def item(x, ys):
    return dict(
        title_code="line_units",
        values=dict(
            x=x,
            y=ys,
            layers=[dict(mark=k, summary="none") for k in ("line", "points")],
        ),
        unplotted=dict(count=0),
    )


def test_manifest_has_unique_ranges_and_known_sources():
    rows = audit.cases()
    assert audit.cases(None) == rows
    assert len(rows) == len({(c["source"], c["sheet"], c["region"]) for c in rows}) == 237
    assert {c["source"] for c in rows} == audit.BOOKS.keys()
    assert all(re.fullmatch(r"R\d{3}", c["id"]) for c in rows)
    with pytest.raises(ValueError):
        audit.cases(["missing"])


def test_series_per_individual_not_a_pooled_total():
    case = dict(check="subjects", plot="line_units", x="Time", y="A|B", counts="3,0,0,3,1,2")
    figures = []
    for q, ids, ns in [("A", [1, 3], [3, 1]), ("B", [2, 3], [3, 2])]:
        y = [f"Animal{i} · {q}" for i in ids]
        it = item("Time", y)
        it.update(quantity=q, series_facts=dict(series=[dict(y=c, n=n) for c, n in zip(y, ns)]))
        figures.append(it)
    assert audit.matches(case, figures)
    assert not audit.matches(case, figures[:1])
    a, b = figures[0]["series_facts"]["series"]
    a["n"], b["n"] = 1, 3
    assert not audit.matches(case, figures)


def test_same_number_of_standard_errors_with_wrong_heading_or_kind_fails():
    case = dict(
        check="reports", plot="line_err", x="Hour", y="Value|Error", counts="3,3", panels="A|B"
    )
    figures = []
    for head in ("A", "B"):
        it = item(f"{head} · Hour", [f"{head} · Value"])
        it.update(
            title_code="line_err",
            quantity=head,
            error="sem",
            error_column=f"{head} · Error",
            error_source="column",
            error_stated=True,
            facts={"drawn": 3},
        )
        figures.append(it)
    assert audit.matches(case, figures)
    figures[0]["error_column"] = "B · Error"
    assert not audit.matches(case, figures)
    figures[0].update(error_column="A · Error", error="sd")
    assert not audit.matches(case, figures)


def test_equal_scores_do_not_cancel_a_regression():
    before = {"manifest": "m", "results": {"a": {"matched": True}, "b": {"matched": False}}}
    now = {"manifest": "m", "results": {"a": {"matched": False}, "b": {"matched": True}}}
    assert audit.compare(now, before) == {"lost": ["a"], "gained": ["b"]}
    with pytest.raises(ValueError):
        audit.compare({**now, "manifest": "other"}, before)
    with pytest.raises(ValueError):
        audit.compare({**now, "results": {}}, before)
