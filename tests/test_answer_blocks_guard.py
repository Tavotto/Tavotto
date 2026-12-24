"""ADR 0245「看护」：每周结构块评测连续两周超线才建议暂停；网络类失败多的一周不判、也不打断连续计数。"""

from __future__ import annotations

import argparse
import importlib.util
import json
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


def test_lost_words_are_seen_whatever_shape_the_body_has():
    """主体写成一段话 / 一串条目时也要量得到缺字；改按普通段落显示的（`main:`）不算编造的配色 id。"""
    assert harness._visible({"lead": "a", "main": "一段话"}) == ["a", "一段话"]
    assert harness._visible({"main": ["一条", {"label": "字号"}]}) == ["一条", "字号"]
    assert harness._raw_answer({"raw": {"answer": "一段话"}}) == {"main": "一段话"}
    assert harness._raw_items({"raw": {"answer": {"main": "一段话"}}}) == []


def test_report_counts_loose_bodies_apart_from_invented_ids(tmp_path, capsys):
    task = harness._tasks(None, None)[0]["id"]
    row = {
        "id": task,
        "rep": 0,
        "ok": True,
        "intent": "question",
        "raw": {"answer": "一段话"},
        "answer": {"lead": "", "main": {"kind": "text", "text": "别的字"}},
        "reply": "别的字",
        "dropped": ["main:str"],
        "sec": 1.0,
    }
    f = tmp_path / "r.jsonl"
    f.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    harness.report(argparse.Namespace(file=str(f), plain=None, out=None, features=""))
    s = json.loads(capsys.readouterr().out)["splits"]["all"]
    assert s["missing_text"] == 1 and s["loose_body"] == 1 and s["dropped_ids"] == "0/0"
