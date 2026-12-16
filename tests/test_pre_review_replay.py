"""`scripts/dev/pre_review_replay.py`：历史盲测的纯函数部分（清洗、首轮评审挑选、根因合并、截断、汇总）。

不调网络与模型：reviews / comments 用合成数据。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "dev" / "pre_review_replay.py"


def _mod():
    spec = importlib.util.spec_from_file_location("tavotto_pre_review_replay", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


R = _mod()
BOT = "chatgpt-codex-connector[bot]"


# ---------------------------------------------------------------- 清洗


def test_sanitize_drops_case_lines_and_ids():
    raw = (
        "改共享判据前列全消费点（#2875 的教训）。\n"
        "例子: 漏了 standalone colorbar（L-140 #2750）\n"
        "- 看护: 只靠人记\n"
        "自查：谁还在读这个字段？参见 TVD-3HE6 与 L-188，提交 79af678ee4abcdef。"
    )
    out = R.sanitize_pattern_text(raw)
    assert R.find_leaks(out) == []
    assert "例子" not in out and "看护" not in out and "colorbar" not in out
    assert "改共享判据前列全消费点" in out and "谁还在读这个字段" in out


def test_assert_clean_fails_closed():
    R.assert_clean("通用规则：先列全消费点")
    for bad in ("见 #2875", "L-140", "TVM-ABCD", "PR 1234", "deadbeefcafe"):
        with pytest.raises(ValueError):
            R.assert_clean(bad)


def test_sanitize_packet_cleans_patterns_only():
    packet = {
        "risks": [
            {
                "id": "M",
                "patterns": [
                    {"id": "M-17", "rule": "列全消费点（#2875）", "check": "谁还在读？L-140"}
                ],
                "signals": [{"file": "a.py", "text": "# see #123"}],
            }
        ],
        "pairs": [{"label": "A ↔ B（#2846 修订）"}],
    }
    out = R.sanitize_packet(packet)
    pat = out["risks"][0]["patterns"][0]
    assert R.find_leaks(pat["rule"] + pat["check"]) == []
    assert out["risks"][0]["signals"][0]["text"] == "# see #123"  # diff 里的内容原样
    assert R.find_leaks(out["pairs"][0]["label"]) == []
    assert "#2875" in packet["risks"][0]["patterns"][0]["rule"]  # 不改入参


def test_sanitize_pr_text_drops_review_mentions():
    t, b, flags = R.sanitize_pr_text(
        "fix(prep): 修恢复路径（#1152 补评 P1）",
        "## 背景\n\n#1044 合入前未经 Codex 评审。卡上继续会重跑用户脚本。\n\n## 改动\n- 别的",
    )
    assert "补评" not in t and "P1" not in t and flags["title_changed"]
    assert "Codex" not in b and "#1044" not in b
    assert "卡上继续会重跑用户脚本" in b


# ---------------------------------------------------------------- 首轮评审


def _review(i, t, sha, body="### 💡 Codex Review\n..."):
    return {"id": i, "user": {"login": BOT}, "submitted_at": t, "commit_id": sha, "body": body}


def test_first_review_is_earliest_code_review_not_security_or_human():
    reviews = [
        _review(3, "2026-10-18T05:50:00Z", "c3"),
        _review(1, "2026-10-18T05:31:00Z", "c1"),
        _review(2, "2026-10-18T05:40:00Z", "cx", body="### 🛡️ Codex Security Review"),
        {
            "id": 9,
            "user": {"login": "erwanjun"},
            "submitted_at": "2026-10-18T05:00:00Z",
            "commit_id": "h",
            "body": "",
        },
    ]
    ev = R.codex_review_events(reviews, [])
    assert [e["sha"] for e in ev] == ["c1", "c3"]
    assert R.pick_first_review(ev)["sha"] == "c1"


def test_clean_comment_counts_as_first_review_with_prefix_sha():
    comments = [
        {
            "id": 7,
            "user": {"login": "chatgpt-codex-connector"},
            "created_at": "2026-10-18T05:33:00Z",
            "body": "<!-- x -->\n\nCodex Review: Didn't find any major issues.\n\n**Reviewed commit:** `a0b26fdc9a`",
        },
        {
            "id": 8,
            "user": {"login": "chatgpt-codex-connector"},
            "created_at": "2026-10-18T05:32:00Z",
            "body": "### 🛡️ Codex Security Review · _Automatically triggered_\n**Reviewed commit:** `deadbeef00`",
        },
    ]
    ev = R.codex_review_events([], comments)
    assert len(ev) == 1 and ev[0]["kind"] == "clean" and ev[0]["sha_is_prefix"]
    assert R.pick_first_review([]) is None


def test_first_review_p1_items_filter_by_review_id_and_badge():
    p1 = "**<sub><sub>![P1 Badge](https://img.shields.io/badge/P1-orange?style=flat)</sub></sub>  Use a supported query**\n\n正文"
    p2 = "**<sub><sub>![P2 Badge](https://img.shields.io/badge/P2-yellow?style=flat)</sub></sub>  Other**"
    cs = [
        {
            "id": 10,
            "pull_request_review_id": 1,
            "user": {"login": BOT},
            "path": "a.py",
            "line": 5,
            "body": p1,
        },
        {
            "id": 11,
            "pull_request_review_id": 1,
            "user": {"login": BOT},
            "path": "a.py",
            "line": 9,
            "body": p2,
        },
        {
            "id": 12,
            "pull_request_review_id": 2,
            "user": {"login": BOT},
            "path": "b.py",
            "line": 1,
            "body": p1,
        },  # 第二轮才引入
        {
            "id": 13,
            "pull_request_review_id": 1,
            "user": {"login": "erwanjun"},
            "path": "a.py",
            "line": 5,
            "body": p1,
        },
    ]
    items = R.first_review_p1_items(cs, 1)
    assert [i["id"] for i in items] == [10]
    assert items[0]["title"] == "Use a supported query"


# ---------------------------------------------------------------- 根因合并 / 类


def test_merge_root_causes_groups_by_label_and_keeps_solo():
    items = [
        {"id": 1, "path": "a.py", "title": "t1"},
        {"id": 2, "path": "b.py", "title": "t2"},
        {"id": 3, "path": "a.py", "title": "t3"},
    ]
    rcs = R.merge_root_causes(items, ["g0", "g0", None])
    assert [r["item_ids"] for r in rcs] == [[1, 2], [3]]
    assert rcs[0]["paths"] == ["a.py", "b.py"] and rcs[0]["rc_id"] == "R1"
    assert len(R.merge_root_causes(items, [])) == 3  # 没有标签 = 条目级


def test_class_for_item_matches_title_else_other():
    entries = [[5, "F 失败/部分失败路径", "Keep the old value"], [5, "C 竞态", "Another"]]
    assert R.class_for_item(5, "xx Keep the old value yy", entries) == "F"
    assert R.class_for_item(5, "unrelated", entries) == "O"
    assert R.class_for_item(6, "Keep the old value", entries) == "O"


# ---------------------------------------------------------------- diff 截断


def _blk(path, n):
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n" + "+x\n" * n


def test_truncate_diff_order_caps_and_records():
    diff = (
        _blk("docs/a.md", 5)
        + _blk("tests/test_a.py", 5)
        + _blk("src/a.py", 5)
        + _blk("pnpm-lock.yaml", 5)
        + _blk("src/big.py", 5000)
    )
    text, rec = R.truncate_diff(diff, total_cap=250, file_cap=300)
    assert "pnpm-lock.yaml" in rec["noise_skipped"]
    assert text.index("src/a.py") < text.index("tests/test_a.py")  # 源码先于测试
    assert "src/big.py" in rec["shortened"] or "src/big.py" in rec["omitted"]
    assert rec["omitted"], "总量封顶后要记录被略去的文件"
    assert "总量封顶未列出" in text
    t2, r2 = R.truncate_diff(diff, total_cap=250, file_cap=300)
    assert (t2, r2) == (text, rec)  # B / C 同一规则同一结果


# ---------------------------------------------------------------- 汇总


def _rec(pr, kind, rcs, b=(), c=(), mega=False, in_patterns=False):
    return {
        "pr": pr,
        "kind": kind,
        "replayable": True,
        "mega": mega,
        "in_patterns": in_patterns,
        "rcs": rcs,
        "items": [{"rc": r["rc_id"], "cls": r["cls"]} for r in rcs],
        "b": {"findings": list(b), "cost": 0.1},
        "c": {"findings": list(c), "cost": 0.3},
        "judge_cost": 0.2,
        "other_cost": 0.0,
    }


def _rc(i, cls, B, C, a=False):
    return {"rc_id": i, "cls": cls, "B": B, "C": C, "a_class_hit": a, "a_file_hit": False}


def test_summarize_recall_incremental_and_precision():
    f = lambda v, m=None: {"verdict": v, "matches_rc": m}  # noqa: E731
    recs = [
        _rec(
            1,
            "p1",
            [_rc("R1", "F", "hit", "hit", True), _rc("R2", "C", "miss", "hit")],
            b=[f("成立", "R1")],
            c=[f("成立", "R1"), f("成立", "R2"), f("不成立")],
        ),
        _rec(2, "p1", [_rc("R1", "F", "miss", "miss")], b=[f("拿不准")], c=[]),
        _rec(3, "p1", [_rc("R1", "M", "hit", "hit")] * 3, mega=True),
        _rec(4, "control", [], b=[f("成立"), f("不成立")], c=[f("成立")]),
    ]
    s = R.summarize(recs)
    assert s["n"] == {"p1_main": 2, "mega": 1, "controls": 1, "scored": 3}
    all_ = s["recall_main"]["ALL"]
    assert (all_["n"], all_["B_hit"], all_["C_hit"], all_["only_C"], all_["only_B"]) == (
        3,
        1,
        2,
        1,
        0,
    )
    assert s["recall_main"]["F"]["A_class"] == 1
    assert s["recall_mega"]["ALL"]["n"] == 3  # 超大 PR 单独算，不进主汇总
    assert s["incremental"]["C_minus_B_recall"] == pytest.approx(1 / 3)
    ext_c = s["precision_main"]["c"]["extras"]
    assert (ext_c["n"], ext_c["成立"], ext_c["不成立"]) == (1, 0, 1)
    assert s["precision_main"]["c"]["all"]["precision"] == pytest.approx(2 / 3)
    assert s["precision_control"]["b"]["all"]["precision"] == pytest.approx(0.5)
    assert s["cost"]["C"] == pytest.approx(1.2)
    assert s["incremental"]["delta_cost"] == pytest.approx(0.8)


def test_summarize_empty_inputs_do_not_crash():
    s = R.summarize([])
    assert s["recall_main"]["ALL"]["n"] == 0 and s["incremental"]["C_minus_B_recall"] is None


def test_parse_json_tolerates_fences_and_prose():
    assert R.parse_json('好的：\n```json\n{"findings": []}\n```') == {"findings": []}
    assert R.parse_json("没有 JSON") is None


def test_cost_usd_uses_price_table():
    assert R.cost_usd(
        "claude-opus-5-5", {"input_tokens": 1_000_000, "output_tokens": 100_000}
    ) == pytest.approx(6.0)
