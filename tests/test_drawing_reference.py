"""文献题签和离线计分器自检，不访问网络，不调模型。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "_drawing_replay", ROOT / "scripts" / "eval" / "drawing_relations" / "replay.py"
)
replay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(replay)
CASES = json.loads(replay.CASES.read_text(encoding="utf-8"))
PAGE = {"w": 180, "h": 120}


def test_every_case_can_be_traced_to_a_figure_and_body_paragraph():
    assert len({c["journal"] for c in CASES}) >= 12
    assert len({c["key"] for c in CASES}) == len(CASES)
    symbols = set()
    for case in CASES:
        assert case["doi"].startswith("10.") and "/" in case["doi"]
        assert case["figure"].startswith("Fig. ")
        assert case["figure_page"] > 0 and case["paragraph_page"] > 0
        assert case["brief"] and case["check"] and case["visual"] and case["review"]
        assert len(case["groups"]) == len(set(case["groups"]))
        edges = replay.expected(case)
        assert len(case["links"]) == len(edges)
        symbols.update(e[1] for e in edges.values())
    assert symbols == {"→", "↔", "⇌", "—", "⊣"}
    assert any(not c["links"] for c in CASES)


def test_reference_controls_detect_mutated_geometry_and_do_not_count_empty_cases():
    rows = replay.run(CASES, None, PAGE)
    expected = sum(len(c["links"]) for c in CASES)
    assert len(rows) == 2 * expected
    assert sum(k["expect"] is None for k in rows) == expected
    assert all(k["status"] == "matched" for k in rows)


@pytest.fixture
def example():
    case = next(c for c in CASES if c["key"] == "selenium-relaxation")
    body = replay._arrow(58) + replay._arrow(62, True)
    return case, replay._single_edge(case["links"][0], body)


def test_complete_list_still_needs_human_review(example):
    case, svg = example
    result = replay.inspect(case, svg, PAGE)
    assert result["status"] == "review"
    assert result["human_review"] == case["check"]
    assert result["objects"] == 6 and result["listed"] == result["expected"] == 1
    assert result["gaps"] == []
    assert not result["missing_groups"]


@pytest.mark.parametrize(
    ("old", "new", "code"),
    [
        ("↔", "—", "other_relation"),
        ("1 |", "2 |", "unexpected"),
        ("1 |", "x |", "not_listed"),
        ("State2plus ↔ StatePlus", "StatePlus ↔ State2plus", "other_relation"),
        ("预测的载流子俘获通道", "", "no_explanation"),
        ("data-link", "data-absent", "missing"),
    ],
)
def test_different_relations_do_not_get_credit_for_just_matching_the_count(example, old, new, code):
    case, svg = example
    result = replay.inspect(case, svg.replace(old, new), PAGE)
    assert result["status"] == "mismatch"
    assert code in {k["code"] for k in result["gaps"]}


def test_a_lost_editable_group_is_identified_by_name(example):
    case, svg = example
    result = replay.inspect(case, svg.replace(" id='StatePlus'", ""), PAGE)
    assert result["missing_groups"] == ["StatePlus"] and result["status"] == "mismatch"


def test_unreadable_and_absent_outputs_are_separate(tmp_path, example):
    case, svg = example
    path = tmp_path / (case["key"] + ".svg")
    assert replay.run([case], tmp_path, PAGE)[0]["status"] == "missing_file"
    path.write_text("not a drawing", encoding="utf-8")
    assert replay.run([case], tmp_path, PAGE)[0]["status"] == "unreadable"
    path.write_text(svg, encoding="utf-8")
    assert replay.run([case], tmp_path, PAGE)[0]["status"] == "review"
