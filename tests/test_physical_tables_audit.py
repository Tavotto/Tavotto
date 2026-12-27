"""Independent source and scoring checks. These tests do not download the optional corpus."""

import hashlib

import pytest

from scripts.eval.scientific_charts import physical_tables as audit


def test_input_must_be_cached_and_match_the_publication(tmp_path, monkeypatch):
    raw = b"x,y\n1,3\n"
    digest = hashlib.sha256(raw).hexdigest()
    cases = tmp_path / "sample.tsv"
    cases.write_text(f"# heading\nXU-01\t1\t1\tmain:1\t{digest}\tinput.csv\n", encoding="utf-8")
    monkeypatch.setattr(audit, "CASES", cases)
    with pytest.raises(SystemExit, match="Missing"):
        list(audit.sources(tmp_path, False, None))
    folder = tmp_path / "XU"
    folder.mkdir()
    path = folder / "input.csv"
    path.write_bytes(raw)
    assert list(audit.sources(tmp_path, False, None)) == [("XU-01", path, digest, 1, 1, "main:1")]
    path.write_bytes(raw + b"2,5\n")
    with pytest.raises(SystemExit, match="Wrong file"):
        list(audit.sources(tmp_path, False, None))


def test_measurements_and_residuals_counted_from_the_actual_coordinates(tmp_path):
    path = tmp_path / "raw.csv"
    path.write_text(
        "# description\nx[0],y[0],x[1],y[1]\n1,5,2,0\n2,3,3,-1\n3,2,nan,nan\n", encoding="utf-8"
    )
    ref = audit.read_xy(path, 2, 3, "main:1 residual:1")
    values = {
        "pairs": [["x[0]", "y[0]"], ["x[1]", "y[1]"]],
        "layers": [{"mark": "points", "summary": "none"}],
    }
    views = [{"values": values, "drawn": 5}]
    assert audit.assess_xy(ref, views) == "mixed quantities"
    values["panels"] = [0, 1]
    assert audit.assess_xy(ref, views) is None
    values["panel_scales"] = ["linear", "log_y"]
    assert audit.assess_xy(ref, views) == "nonpositive value on logarithmic axis"
    values["panel_scales"].reverse()
    assert audit.assess_xy(ref, views) is None
    views[0]["drawn"] -= 1
    assert audit.assess_xy(ref, views) == "point count"
    values["pairs"][1][0] = "x[0]"
    assert audit.assess_xy(ref, views) == "wrong coordinates"


def test_error_sources_and_signed_columns_are_not_interchangeable():
    header = ["x", "x LOW", "x HIGH", "y", "s +", "s -", "t +", "t -"]
    values = {
        "x": "x",
        "y": ["y"],
        "bin_bounds": ["x LOW", "x HIGH"],
        "layers": [{"mark": "points", "summary": "none"}],
    }
    charts = [
        {"values": values, "drawn": 5, "plus": source + " +", "minus": source + " -"}
        for source in ["s", "t"]
    ]
    assert audit.assess_bins(header, 5, charts) is None
    assert audit.assess_bins(header, 5, charts[1:]) == "missing or mismatched uncertainties"
    charts[0]["minus"] = "t -"
    assert audit.assess_bins(header, 5, charts) == "missing or mismatched uncertainties"


def test_comparison_detects_individual_losses_and_refuses_different_sources():
    a = {"a": {"sha256": "one", "issue": "mismatch"}, "b": {"sha256": "two", "issue": None}}
    b = {"a": {"sha256": "one", "issue": None}, "b": {"sha256": "two", "issue": "no chart"}}
    assert audit.differences(a, b) == (["a"], ["b"])
    b["a"]["sha256"] = "other"
    with pytest.raises(ValueError, match="differ"):
        audit.differences(a, b)


def test_fixed_level_across_separate_measurements_does_not_define_a_trend(tmp_path):
    path = tmp_path / "distinct.csv"
    text = (
        "#: series,green\nEnergy,Signal,stat +,stat -\n30,1.1,0.1,-0.2\n"
        "#: series,blue\nEnergy,Signal,stat +,stat -\n30,1.2,0.1,-0.1\n"
    )
    path.write_text(text, encoding="utf-8")
    values = {
        "x": "series (Energy = 30)",
        "y": ["Signal"],
        "orient": "h",
        "layers": [{"mark": "points", "summary": "none"}],
    }
    chart = {"values": values, "drawn": 2, "plus": "stat +", "minus": "stat -"}
    assert audit.assess_qualified(path, 2, 2, [chart]) is None
    assert audit.assess_qualified(path, 2, 2, []) == "missing or mismatched uncertainties"
    values["layers"][0]["summary"] = "mean"
    assert audit.assess_qualified(path, 2, 2, [chart]) == "qualified estimate count or aggregation"
    values["x"] = "Energy"
    assert audit.assess_qualified(path, 2, 2, [chart]) == "wrong condition or response"
    path.write_text(text.replace("blue", "green"), encoding="utf-8")
    with pytest.raises(ValueError, match="qualifiers"):
        audit.assess_qualified(path, 2, 2, [chart])
    path.write_text(text.replace("30,1.2", "35,1.2"), encoding="utf-8")
    with pytest.raises(ValueError, match="levels"):
        audit.assess_qualified(path, 2, 2, [chart])
