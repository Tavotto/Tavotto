"""要求清单与自报（ADR 0243 第一期 PR 7）：本地识别、五种状态、自报容错、清单驱动的接力、override 不催、接力未打开时与今天一致。
永不调模型：Agent / 渲染都是 `test_changeplan_script` 里的假件，manifest 是手写的。"""

# ruff: noqa: F811
from __future__ import annotations

import pytest

from tavotto.engine import changeplan as cp, planchecklist as pc
from tests.test_changeplan_endpoints import wait
from tests.test_changeplan_script import NEW, _script_post, plan_env, sc  # noqa: F401

NEW2 = NEW + "\n# round 2\n"
NEW3 = NEW2 + "\n# round 3\n"
FONT = "所有字体改为 7pt，图例与注释框换位"
LEFT = pc.LEFTOVER_HEADER.strip()


def _fonts(**sizes):
    return {
        "elements": [
            {"gid": g, "role": "text", "editable": [{"prop": "fontsize", "value": v}]}
            for g, v in sizes.items()
        ]
    }


EVEN = {"fig": _fonts(a=7, b=7)}
UNEVEN = {"fig": _fonts(a=7, b=5.6, c=5.6)}


def _facts(by_marker):
    """候选字节里含哪个标记就给哪份 manifest：`{标记: (脚本 manifest, 预览 manifest)}`。"""

    def facts_for(data: bytes):
        for marker, (script, preview) in by_marker.items():
            if marker.encode() in data:
                return {"script_manifests": script, "preview_manifests": preview}
        return {"script_manifests": None, "preview_manifests": None}

    return facts_for


def _round(new: bytes, **kw) -> dict:
    out = {
        "status": "done",
        "error": None,
        "outcome": "completed",
        "unmet": [],
        "new_bytes": new,
        "partial_bytes": new,
        "overreach": {},
        "spent_micro": 10_000,
        "spent_unknown": False,
        "request_budget_micro": 1_000_000,
        "reply": "",
    }
    out.update(kw)
    return out


def _go(sc, monkeypatch, seq, facts_for=None, instruction=FONT):
    m, client, figs, state = sc
    state["facts_for"] = facts_for
    calls = {"n": 0}

    def outcome(sid, project):
        out = dict(seq[min(calls["n"], len(seq) - 1)])
        out["base_bytes"] = (figs / "fig.py").read_bytes()
        calls["n"] += 1
        return out

    monkeypatch.setattr(m.engine_ai, "plan_outcome", outcome)
    resp = _script_post(client, instruction=instruction)
    assert resp.status_code == 202, resp.get_json()
    return wait(client, resp.get_json()["plan_id"]), state


def _items(out) -> dict:
    return {r["id"]: r for r in out["plan"]["requirements"]}


# --------------------------------------------------------------------------- 本地识别（不起模型）
def test_build_splits_font_requirements_from_the_rest():
    items = pc.build(FONT)
    assert [(i["id"], i["kind"], i["text"], i["state"]) for i in items] == [
        ("r1", "font_size", "所有字体改为 7pt", "unknown"),
        ("r2", "other", "图例与注释框换位", "unknown"),
    ]
    assert pc.build(FONT) == items, "标识稳定：同一句话每次一样"
    fam = pc.build("所有字体改为 Times New Roman，7pt")
    assert [i["kind"] for i in fam] == ["font_size", "font_family"]
    assert "Times New Roman" in fam[1]["text"]


def test_a_composite_sentence_with_an_exception_is_one_unchecked_item():
    # 已知限制：「全部 7 pt，标题 9 pt」fontuniform 整句不认（宁可漏核），清单只有一项 other、没有本地核对
    items = pc.build("所有字体全部 7 pt，标题 9 pt")
    assert [(i["kind"], i["text"]) for i in items] == [("other", "所有字体全部 7 pt，标题 9 pt")]
    assert pc.build("   ") == [] and pc.build(None) == []


# --------------------------------------------------------------------------- 自报解析与容错
def _two():
    return pc.build(FONT)


def test_report_is_parsed_and_local_still_wins():
    items = _two()
    pc.apply_local(items, UNEVEN, UNEVEN, 7.0, None)
    pc.apply_report(items, "改好了\n- r1 | 已做 | 全改了\n`r2 | 未做 | 没找到图例`", usable=True)
    a, b = items
    assert (a["state"], a["claim"], a["check"]) == ("pending", "done", "uneven"), (
        "谎报：本地不齐盖过自报"
    )
    assert (b["state"], b["claim"], b["reason"]) == ("pending", "todo", "没找到图例")
    pc.apply_local(items, EVEN, EVEN, 7.0, None)
    assert a["state"] == "verified" and a["claim"] == "done"


@pytest.mark.parametrize(
    "reply",
    [
        None,
        "",
        "我都做完了。",  # 没按格式
        "r1 已做；r2 已做",  # 格式损坏（缺分隔符）
        "r1 | 做完了 | x",  # 状态词不认
        "r1 | 已",  # 截断在状态词中间
    ],
)
def test_missing_or_corrupt_report_leaves_everything_unknown(reply):
    items = _two()
    pc.apply_report(items, reply, usable=True)
    assert [i["state"] for i in items] == ["unknown", "unknown"] and len(items) == 2


def test_truncated_run_is_not_trusted_even_if_some_lines_parse():
    items = _two()
    pc.apply_report(items, "r1 | 已做 | x\nr2 | 已做 | y", usable=False)
    assert [i["state"] for i in items] == ["unknown", "unknown"]


def test_dropped_item_stays_in_the_list_as_unknown_and_unknown_ids_are_ignored():
    items = _two()
    pc.apply_report(items, "r1 | 已做 | x\nr9 | 已做 | 凭空多出来的一项", usable=True)
    assert [(i["id"], i["state"]) for i in items] == [("r1", "reported_done"), ("r2", "unknown")]


def test_contradicting_lines_for_one_item_are_unknown_and_blocked_is_kept():
    items = _two()
    pc.apply_report(
        items, "r1 | 已做 | x\nr1 | 未做 | y\nr2 | 无法做 | 图里没有注释框", usable=True
    )
    assert [i["state"] for i in items] == ["unknown", "blocked"]


def test_override_masked_difference_is_verified_not_pending():
    items = _two()
    pc.apply_local(items, EVEN, UNEVEN, 7.0, None)
    assert items[0]["state"] == "verified" and items[0]["masked"] is True


# --------------------------------------------------------------------------- 接力未打开：与今天一致
@pytest.mark.parametrize("budget", [None, 0])
def test_relay_off_runs_once_with_the_users_words_and_only_adds_the_checklist(
    sc, monkeypatch, budget
):
    out, state = _go(
        sc,
        monkeypatch,
        [_round(NEW.encode(), request_budget_micro=budget)],
        _facts({"": (UNEVEN, UNEVEN)}),
    )
    assert out["state"] == "ready", out
    assert len(state["runs"]) == 1 and state["runs"][0][2] == FONT, "原话原样、不加字"
    assert "incomplete" not in out["plan"]
    r = _items(out)
    assert r["r1"]["state"] == "pending" and r["r2"]["state"] == "unknown"
    assert len(state["render_calls"]) == 1, "只渲染一次"


# --------------------------------------------------------------------------- 漏项触发接力
def test_a_missed_font_item_triggers_one_relay_round_with_the_leftover_and_report_format(
    sc, monkeypatch
):
    facts = _facts({"round 2": (EVEN, EVEN), "": (UNEVEN, UNEVEN)})
    out, state = _go(
        sc,
        monkeypatch,
        [
            _round(NEW.encode()),
            _round(NEW2.encode(), reply="r1 | 已做 | 全改了\nr2 | 已做 | 换了位"),
        ],
        facts,
    )
    assert out["state"] == "ready", out
    runs = state["runs"]
    assert len(runs) == 2
    assert runs[0][2] == FONT
    second = runs[1][2]
    assert second.startswith(FONT + "\n\n" + LEFT) and "- r1：所有字体改为 7pt" in second
    assert "font_size_not_uniform" in second and "5.6 pt" in second, (
        "不齐清单（fontuniform.report 同形状）"
    )
    assert pc.REPORT_HEADER.strip() in second and "- r2：图例与注释框换位" in second
    assert "r2：图例与注释框换位" not in second.split(pc.REPORT_HEADER.strip())[0], (
        "已不在未完成清单里的不重复催"
    )
    assert runs[1][3]["plan_start"] == NEW.encode(), "从上一轮候选接着做"
    r = _items(out)
    assert r["r1"]["state"] == "verified" and r["r2"]["state"] == "reported_done"
    assert len(state["render_calls"]) == 2, "第二轮的候选在核对时已渲染，出卡复用、不重复渲染"


def test_a_false_done_report_does_not_hide_the_uneven_text_and_stops_without_progress(
    sc, monkeypatch
):
    out, state = _go(
        sc,
        monkeypatch,
        [_round(NEW.encode()), _round(NEW2.encode(), reply="r1 | 已做 | 都改了\nr2 | 已做 | ok")],
        _facts({"": (UNEVEN, UNEVEN)}),
    )
    assert len(state["runs"]) == 2, "核对没有改善：不再付第三轮"
    r = _items(out)
    assert (r["r1"]["state"], r["r1"]["claim"]) == ("pending", "done")
    assert r["r2"]["state"] == "reported_done"


def test_a_round_that_changes_nothing_is_not_relayed_again(sc, monkeypatch):
    out, state = _go(sc, monkeypatch, [_round(NEW.encode())], _facts({"": (UNEVEN, UNEVEN)}))
    assert len(state["runs"]) == 2, "第一轮换来一次接力；第二轮字节没变就停"
    assert _items(out)["r1"]["state"] == "pending"


def test_agent_dropping_an_item_from_the_report_keeps_it_as_unknown(sc, monkeypatch):
    out, _state = _go(
        sc,
        monkeypatch,
        [_round(NEW.encode()), _round(NEW2.encode(), reply="r1 | 已做 | 改了")],
        _facts({"round 2": (EVEN, EVEN), "": (UNEVEN, UNEVEN)}),
    )
    r = _items(out)
    assert (
        set(r) == {"r1", "r2"} and r["r2"]["state"] == "unknown" and r["r1"]["state"] == "verified"
    )


def test_corrupt_report_makes_items_unknown_but_local_verified_stays(sc, monkeypatch):
    out, _state = _go(
        sc,
        monkeypatch,
        [_round(NEW.encode()), _round(NEW2.encode(), reply="r1 | 已")],
        _facts({"round 2": (EVEN, EVEN), "": (UNEVEN, UNEVEN)}),
    )
    r = _items(out)
    assert r["r1"]["state"] == "verified" and r["r2"]["state"] == "unknown"


# --------------------------------------------------------------------------- unknown 不接力；自报「未做」接力；「无法做」不接力
def test_only_missing_self_report_does_not_trigger_a_relay(sc, monkeypatch):
    out, state = _go(
        sc,
        monkeypatch,
        [_round(NEW.encode())],
        _facts({"": (EVEN, EVEN)}),
    )
    assert len(state["runs"]) == 1, "没有证据说明有活没干：不白花一轮"
    r = _items(out)
    assert r["r1"]["state"] == "verified" and r["r2"]["state"] == "unknown"


def test_self_reported_todo_relays_and_cannot_does_not(sc, monkeypatch):
    facts = _facts({"round": (EVEN, EVEN), "": (UNEVEN, UNEVEN)})
    # 第 1 轮字号不齐 → 接力；第 2 轮字号齐了但自报 r2 未做 → 再接力；第 3 轮自报做了
    out, state = _go(
        sc,
        monkeypatch,
        [
            _round(NEW.encode()),
            _round(NEW2.encode(), reply="r1 | 已做 | x\nr2 | 未做 | 还没换位"),
            _round(NEW3.encode(), reply="r1 | 已做 | x\nr2 | 已做 | 换好了"),
        ],
        facts,
    )
    assert len(state["runs"]) == 3
    assert "- r2：图例与注释框换位" in state["runs"][2][2].split(pc.REPORT_HEADER.strip())[0]
    assert _items(out)["r2"]["state"] == "reported_done"
    before = len(state["runs"])
    out2, state2 = _go(
        sc,
        monkeypatch,
        [
            _round(NEW.encode()),
            _round(NEW2.encode(), reply="r1 | 已做 | x\nr2 | 无法做 | 图里没有注释框"),
        ],
        facts,
    )
    assert len(state2["runs"]) - before == 2 and _items(out2)["r2"]["state"] == "blocked"


# --------------------------------------------------------------------------- override 盖住的差异不催
def test_a_difference_only_in_the_override_preview_does_not_trigger_a_relay(sc, monkeypatch):
    out, state = _go(sc, monkeypatch, [_round(NEW.encode())], _facts({"": (EVEN, UNEVEN)}))
    assert len(state["runs"]) == 1
    r1 = _items(out)["r1"]
    assert r1["state"] == "verified" and r1["masked"] is True


# --------------------------------------------------------------------------- 额度类接力不依赖清单
def test_budget_relay_prompt_is_unchanged_by_the_checklist(sc, monkeypatch):
    cut = {
        "status": "failed",
        "outcome": "failed",
        "error": "agent_budget",
        "new_bytes": None,
        "partial_bytes": b"# half\n" + NEW.encode(),
        "spent_micro": 100_000,
    }
    out, state = _go(
        sc,
        monkeypatch,
        [_round(NEW.encode(), **cut), _round(NEW2.encode())],
        _facts({"": (EVEN, EVEN)}),
    )
    assert out["state"] == "ready" and len(state["runs"]) == 2
    assert state["runs"][1][2] == FONT, "额度接力：原话原样，不附清单文字"


# --------------------------------------------------------------------------- 非助手来源 / 无字号要求
def test_no_checklist_for_non_assistant_sources_and_empty_plans_carry_no_key():
    plan = cp.build_script_plan(
        plan_id="p",
        target="t",
        base_fingerprint="f",
        comments=[],
        script_rel="a.py",
        base_bytes=b"a\n",
        new_bytes=b"b\n",
        requirements=[],
    )
    assert "requirements" not in plan


WORSE = {"fig": _fonts(a=5.6, b=5.6, c=5.6)}


def _published(sc, out) -> bytes:
    m = sc[0]
    return (cp.plan_dir(m.current_ctx().id, out["plan"]["id"]) / cp.CANDIDATE_FILE).read_bytes()


def test_a_checklist_relay_that_makes_things_worse_falls_back_to_the_checked_candidate(
    sc, monkeypatch
):
    # Codex P1（#3103）：接力后那一轮不齐的元素更多 → 不发布它，退回接力前已核对的候选
    out, state = _go(
        sc,
        monkeypatch,
        [_round(NEW.encode()), _round(NEW2.encode(), reply="r1 | 已做 | x\nr2 | 已做 | y")],
        _facts({"round 2": (WORSE, WORSE), "": (UNEVEN, UNEVEN)}),
    )
    assert out["state"] == "ready", out
    assert len(state["runs"]) == 2
    assert _published(sc, out) == NEW.encode()
    r = _items(out)
    assert r["r1"]["state"] == "pending" and r["r1"]["claim"] is None, "清单也退回接力前的样子"


def test_a_checklist_relay_round_that_fails_keeps_the_checked_candidate(sc, monkeypatch):
    out, state = _go(
        sc,
        monkeypatch,
        [
            _round(NEW.encode()),
            _round(None, status="failed", error="agent_failed", outcome=None, partial_bytes=None),
        ],
        _facts({"": (UNEVEN, UNEVEN)}),
    )
    assert out["state"] == "ready", out
    assert len(state["runs"]) == 2
    assert _published(sc, out) == NEW.encode()
