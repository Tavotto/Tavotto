"""每周评测循环工具（`scripts/eval/vector_edit/loop.py`，ADR 0244）：留出题稳定、配对比较的判定、记录只写汇总与失败。不调模型。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "vector_edit"
_spec = importlib.util.spec_from_file_location("_vedit_eval_loop", EVAL / "loop.py")
loop = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = loop
_spec.loader.exec_module(loop)


def _rows(counts: dict[str, int], reps: int = 3, kind: str = "edit") -> list[dict]:
    return [
        {"id": t, "rep": r + 1, "kind": kind, "success": r < k, "stuck": None if r < k else "x"}
        for t, k in counts.items()
        for r in range(reps)
    ]


def test_split_is_stable_and_about_a_quarter():
    ids = [f"task-{i}" for i in range(400)]
    first = [loop.split_of(t) for t in ids]
    assert first == [loop.split_of(t) for t in ids]
    share = first.count("holdout") / len(first)
    assert 0.18 < share < 0.32
    corpus = json.loads((EVAL / "corpus.json").read_text(encoding="utf-8"))["tasks"]
    assert {loop.split_of(t["id"]) for t in corpus} == {"dev", "holdout"}


def test_compare_improved_needs_more_than_one_task():
    names = [f"t{i}" for i in range(10)]
    old = {t: 2 for t in names}
    # 只有一题 +1：不显著
    one = dict(old, t0=3)
    assert loop.compare(_rows(old), _rows(one))["verdict"] == "no_change"
    # 六题各 +1：单侧 p = 1/64
    six = {t: (3 if i < 6 else 2) for i, t in enumerate(names)}
    got = loop.compare(_rows(old), _rows(six))
    assert got["verdict"] == "improved" and got["diff"] == 6 and got["p_improved"] < 0.05
    assert set(got["changed"]) == set(names[:6])


def test_compare_flags_a_big_single_task_drop_and_mixed_changes():
    names = [f"t{i}" for i in range(10)]
    old = {t: 3 for t in names}
    # 一题从 3/3 掉到 1/3：单题大掉也算变差
    assert loop.compare(_rows(old), _rows(dict(old, t0=1)))["verdict"] == "regressed"
    # 有涨有跌、总和为零：不算改进
    mixed = dict({t: 2 for t in names}, t0=3, t1=1)
    assert loop.compare(_rows({t: 2 for t in names}), _rows(mixed))["verdict"] == "no_change"


def test_compare_only_counts_shared_tasks_and_respects_split():
    old = _rows({"a": 1})
    new = _rows({"a": 1, "brand-new": 3})
    got = loop.compare(old, new)
    assert got["tasks_compared"] == 1 and got["new"] == [1, 3]
    ids = [f"x{i}" for i in range(40)]
    dev = loop.compare(_rows({t: 1 for t in ids}), _rows({t: 1 for t in ids}), "dev")
    assert dev["tasks_compared"] == sum(loop.split_of(t) == "dev" for t in ids)


def test_accept_is_vetoed_by_a_holdout_drop():
    ids = [f"y{i}" for i in range(60)]
    hold = [t for t in ids if loop.split_of(t) == "holdout"]
    dev = [t for t in ids if loop.split_of(t) == "dev"]
    old = {t: 2 for t in ids}
    up = dict(old, **{t: 3 for t in dev})
    assert loop.compare(_rows(old), _rows(up))["accept"] is True
    vetoed = dict(up, **{hold[0]: 1})
    got = loop.compare(_rows(old), _rows(vetoed))
    assert got["holdout_diff"] < 0 and got["accept"] is False


def test_unequal_repetition_counts_are_not_compared_and_block_accept():
    """Codex #3041 P2：旧 1/1、新 2/3 的题不能因原始次数 +1 算成改进；次数不齐的题列出来、否决 accept。"""
    names = [f"z{i}" for i in range(6)]
    got = loop.compare(_rows({t: 1 for t in names}, reps=1), _rows({t: 2 for t in names}))
    assert got["rep_mismatch"] == sorted(names) and got["tasks_compared"] == 0
    assert got["verdict"] == "no_change" and got["accept"] is False
    # 只要有一题次数不齐，其余题再显著也不 accept（重跑补齐再比）
    ids = [f"w{i}" for i in range(60)]
    old = _rows({t: 2 for t in ids})
    new = _rows({t: 3 for t in ids})
    assert loop.compare(old, new)["accept"] is True
    short = [r for r in new if not (r["id"] == ids[0] and r["rep"] == 3)]
    got = loop.compare(old, short)
    assert got["rep_mismatch"] == [ids[0]] and got["accept"] is False


def test_accept_ignores_split_so_a_dev_view_keeps_the_holdout_veto():
    """Codex #3041 P2（M-07）：`--split dev` 时 holdout 没被量过，不能当「没变差」——accept 永远按全部题算。"""
    ids = [f"y{i}" for i in range(60)]
    hold = [t for t in ids if loop.split_of(t) == "holdout"]
    dev = [t for t in ids if loop.split_of(t) == "dev"]
    old = {t: 3 for t in ids}
    new = dict({t: 2 for t in dev}, **{t: 3 for t in hold})
    old = dict(old, **{t: 2 for t in dev})
    new = dict(new, **{t: 3 for t in dev})
    new[hold[0]] = 0
    got = loop.compare(_rows(old), _rows(new), "dev")
    assert got["verdict"] == "improved"
    assert got["holdout_diff"] < 0 and got["accept"] is False


def test_record_writes_summary_failures_and_history(tmp_path):
    run = tmp_path / "run"
    (run / "traces" / "A").mkdir(parents=True)
    rows = _rows({"ok": 3, "bad": 1})
    (run / "A.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (run / "commit.txt").write_text("abc123\n", encoding="utf-8")
    for r in rows:
        (run / "traces" / "A" / f"{r['id']}-r{r['rep']}.json").write_text("[]", encoding="utf-8")
    res = tmp_path / "weekly"
    res.mkdir()
    out = loop.record(run, "2026-12-21", res)
    s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert s["commit"] == "abc123" and s["totals"]["all"] == [4, 6]
    assert s["per_task"] == {"bad": [1, 3], "ok": [3, 3]}
    # 只留失败的那两次的轨迹
    assert sorted(p.name for p in (out / "traces").iterdir()) == ["bad-r2.json", "bad-r3.json"]
    assert len((out / "failures.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    # 已入库的汇总能直接拿来和下一次比
    back = loop.load_any(out / "summary.json")
    assert loop.per_task(back) == {"bad": (1, 3), "ok": (3, 3)}
    hist = [json.loads(x) for x in (res / "history.jsonl").read_text(encoding="utf-8").splitlines()]
    assert hist == [
        {
            "label": "2026-12-21",
            "commit": "abc123",
            "models": [],
            "pass": [4, 6],
            "calls": 0,
            "input_tokens": 0,
        }
    ]
