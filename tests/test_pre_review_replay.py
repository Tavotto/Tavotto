"""`scripts/dev/pre_review_replay.py`：历史盲测的纯函数部分（清洗、首轮评审挑选、根因合并、截断、汇总）。

不调网络与模型：reviews / comments 用合成数据。
"""

from __future__ import annotations

import importlib.util
import re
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
    # 增量成本只算计分样本（主样本 + 对照，3 个 × 0.2）；超大 PR 的费用只进总费用
    assert s["incremental"]["delta_cost"] == pytest.approx(0.6)


def test_summarize_empty_inputs_do_not_crash():
    s = R.summarize([])
    assert s["recall_main"]["ALL"]["n"] == 0 and s["incremental"]["C_minus_B_recall"] is None


def test_parse_json_tolerates_fences_and_prose():
    assert R.parse_json('好的：\n```json\n{"findings": []}\n```') == {"findings": []}
    assert R.parse_json("没有 JSON") is None


def test_cost_usd_uses_price_table():
    assert R.cost_usd(
        "claude-sonnet-5-5", {"input_tokens": 1_000_000, "output_tokens": 100_000}
    ) == pytest.approx(3.0)


# ---------------------------------------------------------------- agentic：只读快照与工具循环


def _snap(tmp_path):
    root = tmp_path / "snap"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("x = 1\ndef f():\n    return x\n", encoding="utf-8")
    (root / "README.md").write_text("hello\n", encoding="utf-8")
    return root, R.Snapshot(root)


def test_snapshot_reads_inside_root(tmp_path):
    _root, s = _snap(tmp_path)
    assert "2: def f():" in s.dispatch("read_file", {"path": "src/a.py", "start": 2, "end": 3})
    assert "src/a.py:3:" in s.dispatch("grep", {"pattern": "return", "path_glob": "*.py"})
    assert "src/" in s.dispatch("list_dir", {})
    assert s.dispatch("grep", {"pattern": "zzzz"}) == "（无匹配）"


@pytest.mark.parametrize(
    "bad",
    ["../x", "src/../../x", "/etc/passwd", "C:/Windows", "C:\\x", "~/x", "src\\..\\..\\x", "a\0b"],
)
def test_snapshot_rejects_escaping_paths(tmp_path, bad):
    _root, s = _snap(tmp_path)
    for tool, args in (
        ("read_file", {"path": bad}),
        ("list_dir", {"path": bad}),
        ("grep", {"pattern": "x", "path_glob": bad}),
    ):
        out = s.dispatch(tool, args)
        assert out.startswith("错误"), (tool, bad, out)


def test_snapshot_rejects_symlink_escape(tmp_path):
    root, s = _snap(tmp_path)
    secret = tmp_path / "outside"
    secret.mkdir()
    (secret / "key.txt").write_text("TOPSECRET\n", encoding="utf-8")
    try:
        (root / "link_dir").symlink_to(secret, target_is_directory=True)
        (root / "link_file").symlink_to(secret / "key.txt")
    except (OSError, NotImplementedError):
        pytest.skip("本机不能建符号链接")
    assert s.dispatch("read_file", {"path": "link_file"}).startswith("错误")
    assert s.dispatch("read_file", {"path": "link_dir/key.txt"}).startswith("错误")
    assert s.dispatch("list_dir", {"path": "link_dir"}).startswith("错误")
    # grep 不跟符号链接：外面的内容搜不到
    assert "TOPSECRET" not in s.dispatch("grep", {"pattern": "TOPSECRET"})


def test_snapshot_tool_errors_are_text_and_caps_apply(tmp_path):
    root, s = _snap(tmp_path)
    (root / "big.txt").write_text("\n".join("line %d" % i for i in range(5000)), encoding="utf-8")
    assert s.dispatch("nope", {}).startswith("错误")
    assert s.dispatch("read_file", {"path": "missing"}).startswith("错误")
    assert s.dispatch("grep", {"pattern": "("}).startswith("错误")
    assert s.dispatch("read_file", "not-a-dict").startswith("错误")
    out = s.dispatch("read_file", {"path": "big.txt"})
    assert out.count("\n") <= R.READ_MAX_LINES + 1 and "共 5000 行" in out
    many = s.dispatch("grep", {"pattern": "line"})
    assert many.count("\n") <= R.GREP_MAX_MATCHES + 1 and "上限" in many


def test_make_snapshot_has_no_git_history_and_is_removed():
    with R.make_snapshot("HEAD") as snap:
        root = snap.root
        assert (root / "scripts" / "dev" / "pre_review_replay.py").is_file()
        assert not (root / ".git").exists()
        assert snap.dispatch("list_dir", {"path": ".git"}).startswith("错误")
    assert not root.exists()


def test_tools_are_exactly_three_read_only_ones():
    assert [t["name"] for t in R.TOOLS] == ["read_file", "grep", "list_dir"]
    assert "git log" in R.AGENTIC_FINDER_SYSTEM or "没有 git 历史" in R.AGENTIC_FINDER_SYSTEM


class _Blk:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _FakeClient:
    """按脚本回放响应；记下每次请求的参数。"""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.messages = self

    def create(self, **kw):
        self.requests.append(kw)
        return self.script.pop(0) if len(self.script) > 1 else self.script[0]


def _resp(kind, n=0):
    usage = _Blk(
        input_tokens=1000,
        output_tokens=100,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=0,
    )
    if kind == "tool":
        return _Blk(
            content=[_Blk(type="tool_use", id=f"t{n}", name="grep", input={"pattern": "x"})],
            stop_reason="tool_use",
            usage=usage,
        )
    return _Blk(
        content=[_Blk(type="text", text='{"findings":[]}')], stop_reason="end_turn", usage=usage
    )


def test_agent_loop_stops_at_tool_limit_and_answers(tmp_path, monkeypatch):
    _root, s = _snap(tmp_path)
    monkeypatch.setattr(R, "AGENT_MAX_TOOL_CALLS", 3)
    # 前 5 轮一直要工具，之后给答案：第 3 次之后的调用必须被拒绝
    client = _FakeClient([_resp("tool", i) for i in range(5)] + [_resp("end")])
    out = R.run_agent(client, R.MODEL_FINDER, "sys", "user", s, "high")
    assert out["tool_calls"] == 3 and out["limit_hit"] and out["error"] is None
    assert out["text"] == '{"findings":[]}'
    last = client.requests[-1]["messages"][-1]["content"]
    assert any(b.get("type") == "text" and "已用完" in b["text"] for b in last)
    assert len(out["tool_log"]) == 3


def test_agent_loop_gives_up_if_model_ignores_limit(tmp_path, monkeypatch):
    _root, s = _snap(tmp_path)
    monkeypatch.setattr(R, "AGENT_MAX_TOOL_CALLS", 1)
    client = _FakeClient([_resp("tool", 0)])  # 永远要工具
    out = R.run_agent(client, R.MODEL_FINDER, "sys", "user", s, "high")
    assert out["tool_calls"] == 1 and out["error"] == "limit_no_answer"
    assert len(client.requests) <= 1 + 1 + R.AGENT_WRAP_ROUNDS + 1


def test_agent_loop_context_limit_triggers_wrap_up(tmp_path, monkeypatch):
    _root, s = _snap(tmp_path)
    monkeypatch.setattr(R, "AGENT_MAX_CONTEXT_TOKENS", 500)  # 每轮 1000 > 500
    client = _FakeClient([_resp("tool", 0), _resp("end")])
    out = R.run_agent(client, R.MODEL_FINDER, "sys", "user", s, "high")
    assert out["tool_calls"] == 1 and out["limit_hit"] and out["error"] is None


def test_agent_request_shape_follows_sonnet_5_5_rules(tmp_path):
    _root, s = _snap(tmp_path)
    client = _FakeClient([_resp("end")])
    R.run_agent(client, R.MODEL_FINDER, "sys", "user", s, "high")
    kw = client.requests[0]
    assert kw["model"] == "claude-sonnet-5-5" and kw["output_config"] == {"effort": "high"}
    for banned in ("thinking", "tool_choice", "temperature"):
        assert banned not in kw


def test_cost_counts_cache_tokens():
    u = {
        "input_tokens": 1_000_000,
        "cache_creation_input_tokens": 1_000_000,
        "cache_read_input_tokens": 1_000_000,
        "output_tokens": 0,
    }
    assert R.cost_usd("claude-sonnet-5-5", u) == pytest.approx(2.0 + 2.5 + 0.2)


def test_only_sonnet_5_5_is_ever_named():
    """维护者限定：任何环节只许 claude-sonnet-5-5（含裁判）。脚本里不得出现别的模型名。"""
    text = SCRIPT.read_text(encoding="utf-8")
    assert R.MODEL_FINDER == R.MODEL_JUDGE == "claude-sonnet-5-5"
    assert set(R.PRICES) == {"claude-sonnet-5-5"}
    assert "opus" not in text.lower()
    assert set(re.findall(r"claude-[a-z0-9.-]*\d[a-z0-9.-]*", text)) == {"claude-sonnet-5-5"}


def test_rejudge_clears_old_verdicts_and_uses_new_judge(monkeypatch):
    rec = {
        "pr": 1,
        "kind": "p1",
        "commit": "c",
        "merge_base": "m",
        "input": {"title": "t"},
        "judge_map": {"X": "b", "Y": "c"},
        "answer": {"items": [{"id": 9, "path": "a.py", "line": 1, "body": "P1 正文"}]},
        "rcs": [{"rc_id": "R1", "item_ids": [9], "title": "x", "cls": "T", "B": "hit", "C": "hit"}],
        "b": {"findings": [{"file": "a.py", "verdict": "成立", "matches_rc": "R1"}], "cost": 0.1},
        "c": {"findings": [], "cost": 0.2},
        "other_cost": 0,
    }
    seen = {}

    class J:
        def call(self, model, system, user, effort="medium", tag=""):
            seen.update(model=model, effort=effort, user=user)
            js = (
                '{"root_causes":[{"rc":"R1","X":{"verdict":"miss"},"Y":{"verdict":"partial"}}],'
                '"findings":{"X":[{"idx":0,"verdict":"不成立"}],"Y":[]}}'
            )
            return {"text": js, "cost": 0.05}

    monkeypatch.setattr(R, "git_text", lambda *a: "")
    monkeypatch.setattr(R, "snippet", lambda *a, **k: "")
    out = R.rejudge_record(rec, J())
    assert seen["model"] == "claude-sonnet-5-5" and seen["effort"] == "high"
    assert "成立" not in seen["user"] and "matches_rc" not in seen["user"]
    assert out["rcs"][0]["B"] == "miss" and out["rcs"][0]["C"] == "partial"
    assert out["b"]["findings"][0]["verdict"] == "不成立"
    assert out["b"]["findings"][0]["matches_rc"] is None
    assert rec["rcs"][0]["B"] == "hit"  # 原记录不被改动
    assert out["cost"] == pytest.approx(0.1 + 0.2 + 0.05)


# ---------------------------------------------------------------- 裁判失败不当 miss（M-07）/ 增量成本 / compare n/a


def _judged(pr, raw, error=None, kind="p1", n_b=1, n_c=1, **kw):
    """带裁判记录的样本：X=b、Y=c；根因 R1，B/C 各 n 条发现。"""
    r = _rec(pr, kind, [_rc("R1", "F", "hit", "hit")] if kind == "p1" else [], **kw)
    r["b"]["findings"] = [{"verdict": "成立", "matches_rc": None}] * n_b
    r["c"]["findings"] = [{"verdict": "成立", "matches_rc": None}] * n_c
    r["judge_map"] = {"X": "b", "Y": "c"}
    r["judge"] = {"raw": raw, "error": error}
    return r


_FULL = {
    "root_causes": [{"rc": "R1", "X": {"verdict": "hit"}, "Y": {"verdict": "miss"}}],
    "findings": {"X": [{"idx": 0, "verdict": "成立"}], "Y": [{"idx": 0, "verdict": "不成立"}]},
}


def test_judge_failures_detects_each_root_cause():
    assert R.judge_failures(_judged(1, _FULL)) == {}
    both = R.judge_failures(_judged(1, _FULL, error="max_tokens"))
    assert set(both) == {"b", "c"} and "max_tokens" in both["b"]
    assert set(R.judge_failures(_judged(1, {}))) == {"b", "c"}  # JSON 无效 / 空
    # 缺 Y 的根因判决 -> 只有 c 组失败
    no_y = {**_FULL, "root_causes": [{"rc": "R1", "X": {"verdict": "hit"}}]}
    assert set(R.judge_failures(_judged(1, no_y))) == {"c"}
    # 缺一个发现的判决 -> 该组失败
    short = {**_FULL, "findings": {"X": [], "Y": _FULL["findings"]["Y"]}}
    assert set(R.judge_failures(_judged(1, short))) == {"b"}
    # 判决里的 verdict 值非法也算不完整
    bad = {**_FULL, "root_causes": [{"rc": "R1", "X": {"verdict": "ok"}, "Y": {"verdict": "miss"}}]}
    assert set(R.judge_failures(_judged(1, bad))) == {"b"}


def test_summarize_excludes_judge_failed_from_recall_and_counts_them():
    good = _judged(1, _FULL)
    good["rcs"] = [_rc("R1", "F", "hit", "miss")]
    bad = _judged(2, {}, error="max_tokens")  # 假 miss 不得进分母
    bad["rcs"] = [_rc("R1", "F", "miss", "miss")]
    s = R.summarize([good, bad])
    assert s["recall_main"]["ALL"]["n"] == 1 and s["recall_main"]["ALL"]["B_hit"] == 1
    assert s["judge_failed"] == {"samples": 1, "b": 1, "c": 1, "prs": [2]}
    assert s["precision_main"]["b"]["all"]["n"] == 1  # 失败样本的发现也不计精度
    assert s["cost"]["B"] == pytest.approx(0.2)  # 费用仍全计
    # 已存的 judge_failed 字段优先于现场校验
    stored = _judged(3, _FULL)
    stored["judge_failed"] = {"c": "x"}
    assert R.summarize([stored])["judge_failed"]["samples"] == 1


def test_apply_judge_marks_failed_and_resume_does_not_reuse(monkeypatch, tmp_path):
    rec = {
        "pr": 1,
        "kind": "p1",
        "commit": "c",
        "input": {"title": "t"},
        "judge_map": {"X": "b", "Y": "c"},
        "answer": {"items": [{"id": 9, "path": "a.py", "line": 1, "body": "P1"}]},
        "rcs": [{"rc_id": "R1", "item_ids": [9], "title": "x", "cls": "T"}],
        "b": {"findings": [{"file": "a.py"}], "cost": 0.1},
        "c": {"findings": [{"file": "b.py"}], "cost": 0.2},
    }

    class J:
        def call(self, *a, **k):  # 只给 X 的判决：Y（c 组）不完整
            js = '{"root_causes":[{"rc":"R1","X":{"verdict":"hit"}}],"findings":{"X":[{"idx":0,"verdict":"成立"}]}}'
            return {"text": js, "cost": 0.05}

    monkeypatch.setattr(R, "snippet", lambda *a, **k: "")
    R.apply_judge(rec, J(), "")
    assert set(rec["judge_failed"]) == {"c"}
    assert rec["rcs"][0]["B"] == "hit" and rec["rcs"][0]["C"] == "judge_failed"  # 不是 miss
    assert rec["c"]["findings"][0]["verdict"] == "judge_failed"
    # 续跑：已存的失败记录不复用
    f = tmp_path / "samples" / "1.json"
    f.parent.mkdir()
    import json

    f.write_text(json.dumps(rec), encoding="utf-8")
    assert R._failed_groups(json.loads(f.read_text(encoding="utf-8")))


def test_incremental_cost_uses_only_scored_samples():
    mega = _rec(3, "p1", [_rc("R1", "M", "hit", "hit")], mega=True)
    mega["b"]["cost"], mega["c"]["cost"] = 5.0, 50.0  # 超大 PR 费用悬殊
    main = _rec(1, "p1", [_rc("R1", "F", "miss", "hit")])
    s = R.summarize([main, mega])
    assert s["incremental"]["delta_cost"] == pytest.approx(0.2)  # 只有主样本 0.3 - 0.1
    assert s["cost"]["C"] == pytest.approx(50.3)  # 总费用单列


def test_render_compare_handles_missing_numbers():
    # --controls 0：对照组没有样本，per_pr 为 None；也不能崩
    col = [_judged(1, _FULL)]
    col[0]["rcs"] = [_rc("R1", "F", "hit", "hit")]
    out = R.render_compare([("甲", col), ("乙", col)])
    assert "n/a / n/a" in out
    assert "None" not in out
    # 两次运行没有共同样本
    other = [_judged(2, _FULL)]
    other[0]["rcs"] = [_rc("R1", "F", "hit", "hit")]
    assert "共同样本 0" in R.render_compare([("甲", col), ("乙", other)])
