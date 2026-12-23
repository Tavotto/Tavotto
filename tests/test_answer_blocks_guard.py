"""ADR 0245「看护」：每周结构块评测连续两周超线才建议暂停；网络类失败多的一周不判、也不打断连续计数。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "ab_harness", Path(__file__).resolve().parents[1] / "scripts/eval/answer_blocks/harness.py"
)
harness = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(harness)


def _report(n=108, infra=0, **fails):
    ok = {"1 屏幕缺字 = 0": True, "3 退回 ≤ 5%": True, "5 四类命中 ≥ 80%": True}
    ok.update({k: False for k in fails.get("bad", ())})
    return {"file": "w.jsonl", "splits": {"all": {"n": n, "infra_errors": infra, "pass": ok}}}


def test_one_bad_week_only_records_it():
    v = harness.guard_verdict(_report(bad=["3 退回 ≤ 5%"]), None)
    assert v["over"] == ["3 退回 ≤ 5%"] and v["two_weeks"] == [] and v["pause"] is False


def test_the_same_criterion_two_weeks_running_asks_to_pause():
    w1 = harness.guard_verdict(_report(bad=["3 退回 ≤ 5%"]), None)
    w2 = harness.guard_verdict(_report(bad=["3 退回 ≤ 5%", "1 屏幕缺字 = 0"]), w1)
    assert w2["two_weeks"] == ["3 退回 ≤ 5%"] and w2["pause"] is True


def test_different_criteria_in_two_weeks_do_not_add_up():
    w1 = harness.guard_verdict(_report(bad=["3 退回 ≤ 5%"]), None)
    w2 = harness.guard_verdict(_report(bad=["5 四类命中 ≥ 80%"]), w1)
    assert w2["pause"] is False


def test_a_good_week_resets_the_count():
    w1 = harness.guard_verdict(_report(bad=["3 退回 ≤ 5%"]), None)
    w2 = harness.guard_verdict(_report(), w1)
    w3 = harness.guard_verdict(_report(bad=["3 退回 ≤ 5%"]), w2)
    assert w2["over"] == [] and w3["pause"] is False


def test_a_week_lost_to_the_network_neither_counts_nor_breaks_the_streak():
    w1 = harness.guard_verdict(_report(bad=["3 退回 ≤ 5%"]), None)
    w2 = harness.guard_verdict(_report(infra=20, bad=["3 退回 ≤ 5%"]), w1)  # 20/108 > 10%
    assert w2["incomplete"] is True and w2["pause"] is False and w2["over"] == w1["over"]
    w3 = harness.guard_verdict(_report(bad=["3 退回 ≤ 5%"]), w2)
    assert w3["pause"] is True
