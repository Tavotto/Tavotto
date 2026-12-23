"""合入后检查的二分（scripts/ci/post_merge_bisect.py 的纯逻辑）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ci"))

import post_merge_bisect as B  # noqa: E402

COMMITS = [f"c{i:02d}" for i in range(20)]


def probe_for(first_bad: int, skipped=(), good="good"):
    def probe(sha: str) -> str:
        if sha == good:
            return B.GOOD
        i = COMMITS.index(sha)
        if i in skipped:
            return B.SKIP
        return B.BAD if i >= first_bad else B.GOOD

    return probe


@pytest.mark.parametrize("first_bad", [0, 7, 19])
def test_converges_on_the_first_bad_commit(first_bad):
    result = B.run_bisect(COMMITS, "good", probe_for(first_bad), 6)
    assert (result.suspects, result.status) == ([COMMITS[first_bad]], "converged")


def test_step_cap_reports_the_remaining_range():
    result = B.run_bisect(COMMITS, "good", probe_for(7), 2)
    assert result.status == "capped" and result.steps == 2
    assert COMMITS[7] in result.suspects and len(result.suspects) > 1


def test_unjudgeable_commits_stay_suspect():
    result = B.run_bisect(COMMITS, "good", probe_for(7, skipped={6}), 8)
    assert result.suspects == [COMMITS[6], COMMITS[7]]
    assert result.status == "exhausted"


@pytest.mark.parametrize(
    "outcomes", [{"c19": B.GOOD}, {"c19": B.SKIP}, {"c19": B.BAD, "good": B.BAD}]
)
def test_premise_must_hold(outcomes):
    result = B.run_bisect(COMMITS, "good", lambda sha: outcomes[sha], 6)
    assert result.status == "premise-failed" and not result.exact


def test_pytest_exit_codes():
    assert [B.outcome_of(c) for c in (0, 1, 2, 4, 5, None)] == [B.GOOD, B.BAD] + [B.SKIP] * 4


def test_resolve_nodeid_takes_the_longest_existing_module():
    exists = {"tests/test_a.py"}.__contains__
    assert (
        B.resolve_nodeid("tests.test_a.TestB", "test_c[1]", exists)
        == "tests/test_a.py::TestB::test_c[1]"
    )
    assert B.resolve_nodeid("tests.gone", "x", exists) is None
