"""用完方案轮数的「交付最好的一版」+ 会话级「回到开始」（ADR 0223 §3.4 / §3.5）。

账本这一层（候选排序 / 链 / 简化）是纯函数式的单测；工具层走插件的真 `call_tool` + 真排版文件（无子图，不起 Chrome）：
轮数用完 → 拒绝回包里带的 best_version **原样**交给现有的 edit_apply 就能写进去；回退按 undo 链逐步退并核修订号。"""

from __future__ import annotations

import pytest

import test_layout_render as _lr
from tavotto.engine import drawingsession as ds
from test_layout_render import _items

project = _lr.project  # 夹具复用（同一份最小排版、同一个插件 call_tool）
tool = _lr.tool

K = ds.key_of("/p", "组图", "c1")


@pytest.fixture(autouse=True)
def _clean():
    ds.reset()
    yield
    ds.reset()


def _plan(rev="r1", digest="d1", ok=True, unverified=(), echo=("一句",), similarity=None):
    return {
        "ok": ok,
        "base_revision": rev,
        "echo_digest": digest,
        "echo": list(echo),
        "unverified": list(unverified),
        **({"similarity": similarity} if similarity is not None else {}),
    }


def _round(key, tool_, payload, plan):
    ds.charge(key, "rounds")
    ds.record_plan(key, tool_, payload, plan)


# ------------------------------------------------------------------ 账本：候选与排序


def test_only_checked_plans_become_candidates_and_the_best_is_verified_then_similar_then_latest():
    _round(K, "edit", ["a"], _plan(digest="A", unverified=[1]))  # 核过但有项没能确认
    _round(K, "edit", ["b"], _plan(digest="B", ok=False))  # 没核过：写不进去，不当候选
    _round(K, "edit", ["c"], _plan(digest="C"))  # 全过（第 3 轮）
    _round(K, "edit", ["d"], _plan(digest="D"))  # 全过（第 4 轮，更靠后）
    assert ds.pick_best(K)["echo_digest"] == "D"  # 核对全过 > 轮次靠后；有未确认项的 A 排不上
    _round(K, "edit", ["e"], _plan(digest="E", unverified=[1]))
    assert ds.pick_best(K)["echo_digest"] == "D"  # 更靠后但有未确认项，仍排在全过的后面
    _round(K, "edit", ["f"], _plan(digest="F", similarity=0.9))
    _round(K, "edit", ["g"], _plan(digest="G", similarity=0.4))
    _round(K, "edit", ["h"], _plan(digest="H"))  # 无相似度按 0：比 0.9 / 0.4 都低
    assert ds.pick_best(K)["echo_digest"] == "F"  # 相似度 > 轮次靠后


def test_candidates_are_capped_dropping_the_worst_and_never_hold_screenshots():
    for n in range(ds.MAX_CANDIDATES + 3):
        _round(K, "annotate", [n], _plan(digest=f"D{n}", unverified=[1] if n == 0 else []))
    led = next(iter(ds._ledgers.values()))  # noqa: SLF001
    assert len(led.candidates) == ds.MAX_CANDIDATES
    assert all("D0" != c["echo_digest"] for c in led.candidates)  # 最差（有未确认项）的先丢
    assert not any("png" in k or "image" in k for c in led.candidates for k in c)


def test_a_failed_plan_without_a_digest_or_base_is_never_a_candidate_but_a_simplifiable_input_is_kept():
    keep = [{"kind": "text", "name": "t"}]
    ds.charge(K, "rounds")
    ds.record_plan(K, "annotate", keep, {})
    ds.record_plan(
        K, "annotate", [{"kind": "text", "name": "u"}], {"ok": True}
    )  # 缺摘要 / 基线：写不了
    assert ds.pick_best(K) is None
    assert len(ds.last_attempts(K)) == 2
    for n in range(5):
        ds.record_plan(K, "annotate", [{"kind": "arrow", "name": f"a{n}"}], {})
    assert len(ds.last_attempts(K)) == ds.MAX_ATTEMPTS
    # 乱写的输入（削不出东西）不进来，也就不会把真有内容的那次挤掉
    before = ds.last_attempts(K)
    ds.record_plan(K, "edit", [{"op": "nope"}], {})
    ds.record_plan(K, "annotate", [{"kind": "shape"}], {})
    assert ds.last_attempts(K) == before


def test_a_real_write_invalidates_the_candidates_and_records_the_undo_chain():
    _round(K, "edit", ["a"], _plan())
    ds.charge(K, "writes")
    ds.record_write(K, "u1", "rev1")
    assert ds.pick_best(K) is None  # 基线已经变了
    ds.charge(K, "writes")
    ds.record_write(K, "u2", "rev2")
    assert [c["undo_token"] for c in ds.undo_chain(K)] == ["u2", "u1"]  # 由新到旧
    st = ds.forget_undone(K, "u2")
    assert st["writes_left"] == 1 and [c["undo_token"] for c in ds.undo_chain(K)] == ["u1"]
    assert ds.forget_undone(K, "u2")["writes_left"] == 1  # 不在链里的不重复还额度
    assert ds.forget_undone(K, "u1")["writes_left"] == 2


def test_simplify_keeps_only_frames_text_and_arrows_and_drops_edits_of_existing_objects():
    items = [
        {"kind": "frame", "name": "f"},
        {"kind": "shape", "name": "s"},
        {"kind": "text", "name": "t"},
        {"kind": "mechanism", "name": "m"},
        {"kind": "arrow", "name": "a"},
        "junk",
    ]
    assert [i["name"] for i in ds.simplify("annotate", items)] == ["f", "t", "a"]
    ops = [
        {"op": "set", "target": "x", "fields": {}},
        {"op": "add", "items": items[:5]},
        {"op": "add", "items": [{"kind": "glyph"}]},
    ]
    out = ds.simplify("edit", ops)
    assert len(out) == 1 and [i["name"] for i in out[0]["items"]] == ["f", "t", "a"]
    assert (
        ds.simplify("edit", [{"op": "set"}]) is None
        and ds.simplify("annotate", [{"kind": "shape"}]) is None
    )
    assert ds.simplify("edit", "nope") is None


def test_best_next_step_names_the_apply_tool_or_says_to_write_nothing():
    cand = {"source": "candidate", "apply_tool": "tavotto_layout_edit_apply", "ops": []}
    assert "tavotto_layout_edit_apply" in ds.best_next_step(
        cand
    ) and "echo_digest" in ds.best_next_step(cand)
    simp = {"source": "simplified", "apply_tool": "tavotto_layout_annotate_apply", "items": []}
    assert "简化版" in ds.best_next_step(simp) and "items" in ds.best_next_step(simp)
    assert "什么都不要写入" in ds.best_next_step(None)


# ------------------------------------------------------------------ 工具层：超限 → best_version → 现有 apply 写入


def _scene(tool):
    return tool("tavotto_layout_scene")["structuredContent"]


def _edit_plan(tool, ops):
    return tool("tavotto_layout_edit_plan", ops=ops, base_revision=_scene(tool)["base_revision"])


def _burn_rounds(tool, bad):
    for _ in range(ds.ROUNDS_MAX - 1):
        _edit_plan(tool, bad)


def test_rounds_exhausted_hands_back_the_best_checked_plan_and_the_existing_apply_writes_it(
    tool, project
):
    good = [{"op": "add", "items": _items("丙", (5, 45))}]
    first = _edit_plan(tool, good)
    assert first["structuredContent"]["ok"]
    _burn_rounds(tool, [{"op": "nope"}])
    out = _edit_plan(tool, [{"op": "nope"}])
    sc = out["structuredContent"]
    assert (
        out.get("isError") is True
        and sc["code"] == "drawing_budget_exhausted"
        and sc["kind"] == "rounds"
    )
    bv = sc["best_version"]
    assert (
        bv["source"] == "candidate"
        and bv["round"] == 1
        and (bv["apply_tool"], bv["mode"]) == ("tavotto_layout_edit", "apply")
    )
    assert (
        bv["ops"] == good
        and "tavotto_layout_edit mode=apply" in sc["next_step"]
        and "把 X 改成 Y" in bv["note_draft"]
    )
    assert "属性栏" in bv["note_draft"]
    # 原样交给现有 apply：写进去、算一次写入、仍重算重核
    done = tool(
        "tavotto_layout_edit_apply",
        ops=bv["ops"],
        base_revision=bv["base_revision"],
        echo_digest=bv["echo_digest"],
    )
    assert done["structuredContent"]["written"] is True
    assert done["structuredContent"]["drawing"]["writes_left"] == ds.WRITES_MAX - 1
    # 写过之后：已写入的那版就是交付版，不再给 best_version
    again = _edit_plan(tool, [{"op": "nope"}])
    assert again.get("isError") is True and "best_version" not in again["structuredContent"]
    assert "交付版" in again["structuredContent"]["next_step"]


def test_a_stale_candidate_is_not_offered_when_the_layout_changed_underneath(tool, project):
    _edit_plan(tool, [{"op": "add", "items": _items("丙", (5, 45))}])
    _burn_rounds(tool, [{"op": "nope"}])
    _external_edit(project)  # 用户 / 桌面在这期间改了排版
    sc = _edit_plan_raw(tool)["structuredContent"]
    # 候选作废了；垃圾输入也削不出简化版：不给 best_version，但退路名额还在，Agent 可以自己出一次
    assert (
        "best_version" not in sc
        and sc["drawing"]["fallback_left"] is True
        and "一次" in sc["next_step"]
    )


def _external_edit(project):
    """用户 / 桌面在 Agent 不知道的时候改了排版（经同一条写盘路径，修订号照常前进）。"""
    from tavotto.engine import layoutannotate as la

    lay = la.open_layout(project, "组图")
    la.write_canvas(project, "组图", lay, None, lambda c: c["page"].update(w=c["page"]["w"] + 1))


def _page_w(project):
    from tavotto.engine import layoutannotate as la

    return la.open_layout(project, "组图").doc["canvases"][0]["page"]["w"]


def _revision(project):
    from tavotto.engine import layoutannotate as la

    return la.open_layout(project, "组图").revision


def _edit_plan_raw(tool, ops=None):
    scene = _scene(tool)
    return tool(
        "tavotto_layout_edit_plan",
        ops=ops or [{"op": "nope"}],
        base_revision=scene["base_revision"],
    )


def test_no_checked_plan_falls_back_to_a_frame_text_arrow_version_that_checks_out_and_apply_writes_it(
    tool, project
):
    bad_items = _items("丙", (5, 45))
    bad_items[1]["at"] = {
        "anchor": {"item": {"name": "frm", "point": "nw"}},
        "offset_mm": [500, 10],
    }  # 图元落在页外：核对不过
    bad_items[2]["at"] = {
        "anchor": {"item": {"name": "frm", "point": "nw"}},
        "offset_mm": [3, 3],
    }  # 文字锚在示意图框上
    ops = [{"op": "add", "items": bad_items}]
    first = _edit_plan(tool, ops)
    assert not first["structuredContent"]["ok"]  # 核对没过：不是候选
    _burn_rounds(tool, [{"op": "nope"}])
    out = _edit_plan_raw(tool)
    sc = out["structuredContent"]
    bv = sc["best_version"]
    assert bv["source"] == "simplified" and "简化版" in bv["note_draft"]
    kinds = {i["kind"] for op in bv["ops"] for i in op["items"]}
    assert kinds <= set(ds.FALLBACK_KINDS) and "shape" not in kinds and {"frame", "text"} <= kinds
    done = tool(
        "tavotto_layout_edit_apply",
        ops=bv["ops"],
        base_revision=bv["base_revision"],
        echo_digest=bv["echo_digest"],
    )
    assert done["structuredContent"]["written"] is True


def test_a_simplified_version_that_still_fails_checks_is_not_offered(tool, project):
    items = _items("丙", (5, 45))
    items[0]["at_mm"] = [500, 500]  # 示意图框本身就在页外：简化版保留它，核对仍不过
    ops = [{"op": "add", "items": items}]
    assert not _edit_plan(tool, ops)["structuredContent"]["ok"]
    _burn_rounds(tool, [{"op": "nope"}])
    sc = _edit_plan_raw(tool)["structuredContent"]
    assert "best_version" not in sc and sc["drawing"]["written"] is False  # 没给，也什么都没写
    assert (
        sc["drawing"]["fallback_left"] is True
    )  # 引擎的简化版没核过 → 没用掉名额，Agent 还能自己出一次


def test_the_engine_made_simplified_version_uses_up_the_single_fallback_slot(tool, project):
    bad_items = _items("丙", (5, 45))
    bad_items[1]["at"] = {
        "anchor": {"item": {"name": "frm", "point": "nw"}},
        "offset_mm": [500, 10],
    }
    bad_items[2]["at"] = {"anchor": {"item": {"name": "frm", "point": "nw"}}, "offset_mm": [3, 3]}
    _edit_plan(tool, [{"op": "add", "items": bad_items}])
    _burn_rounds(tool, [{"op": "nope"}])
    sc = _edit_plan_raw(tool)["structuredContent"]
    assert sc["best_version"]["source"] == "simplified" and sc["drawing"]["fallback_left"] is False
    # 名额被引擎的简化版占了：Agent 再自己出一次退路方案就被拒（同一个名额，不是两个）
    again = _edit_plan_raw(tool, [{"op": "add", "items": [_items("丁", (60, 5))[0]]}])
    assert again.get("isError") is True and "best_version" not in again["structuredContent"]
    assert "什么都不要写入" in again["structuredContent"]["next_step"]


@pytest.fixture
def ann_tool(tmp_path, monkeypatch):
    """带一张子图的排版（标注条目要锚在子图上；只用子图外框做锚，不需要量图）。"""
    from tavotto.engine import atomicio
    from test_layoutannotate import _doc

    (tmp_path / "tavottofile").mkdir()
    atomicio.write_json(tmp_path / "tavottofile" / "组图.json", _doc(), indent=1)
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(tmp_path))
    from tavotto_mcp import server

    return lambda name, **a: server.call_tool(
        name, {"project_path": str(tmp_path), "layout": "组图", **a}
    )


def test_the_annotate_path_hands_back_items_for_annotate_apply(ann_tool):
    items = [
        {
            "kind": "arrow",
            "name": "red",
            "from": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [20, 10]},
            "to": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [40, 10]},
        }
    ]
    rev = ann_tool("tavotto_layout_scene")["structuredContent"]["base_revision"]
    plan = ann_tool("tavotto_layout_annotate_plan", items=items, base_revision=rev)
    assert plan["structuredContent"]["ok"], plan["structuredContent"].get("errors")
    for _ in range(ds.ROUNDS_MAX - 1):
        ann_tool("tavotto_layout_annotate_plan", items=[{"kind": "bad"}], base_revision=rev)
    out = ann_tool("tavotto_layout_annotate_plan", items=[{"kind": "bad"}], base_revision=rev)
    bv = out["structuredContent"]["best_version"]
    assert (
        (bv["apply_tool"], bv["mode"]) == ("tavotto_layout_annotate", "apply")
        and bv["items"] == items
        and "ops" not in bv
    )
    done = ann_tool(
        "tavotto_layout_annotate_apply",
        items=bv["items"],
        base_revision=bv["base_revision"],
        echo_digest=bv["echo_digest"],
    )
    assert done["structuredContent"]["written"] is True


# ------------------------------------------------------------------ 会话级「回到开始」


def _write_frame(tool, title, at):
    ops = [{"op": "add", "items": _items(title, at)}]
    plan = _edit_plan(tool, ops)
    return tool(
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=plan["structuredContent"]["base_revision"],
        echo_digest=plan["structuredContent"]["echo_digest"],
    )


def test_rewind_undoes_every_write_of_the_session_newest_first_and_restores_the_budget(
    tool, project
):
    original = _revision(project)
    _write_frame(tool, "丙", (5, 45))
    _write_frame(tool, "丁", (60, 5))
    assert _revision(project) != original
    out = tool("tavotto_layout_annotate_undo", session=True)
    sc = out["structuredContent"]
    assert (
        "isError" not in out
        and len(sc["undone"]) == 2
        and sc["stopped"] is None
        and sc["remaining"] == 0
    )
    assert _revision(project) == original  # 逐字节回到开始（修订号 = 内容哈希）
    assert sc["drawing"]["writes_left"] == ds.WRITES_MAX and sc["drawing"]["written"] is False
    assert "回到这次绘图开始前" in out["content"][0]["text"]
    # 退完之后会话继续可用：能再写
    assert _write_frame(tool, "戊", (5, 45))["structuredContent"]["written"] is True


def test_rewind_stops_where_someone_else_changed_the_layout_and_says_so(tool, project):
    _write_frame(tool, "丙", (5, 45))
    _external_edit(project)  # 用户在两次写入之间改了
    w0 = _page_w(project)
    _write_frame(tool, "丁", (60, 5))
    out = tool("tavotto_layout_annotate_undo", session=True)
    sc = out["structuredContent"]
    assert "isError" not in out and len(sc["undone"]) == 1 and sc["remaining"] == 1
    assert sc["stopped"]["code"] == "undo_stale"
    assert _page_w(project) == w0  # 用户的改动还在，没被盖掉
    assert (
        "只退了 1 步就停下了" in out["content"][0]["text"]
        and "如实告诉用户" in out["content"][0]["text"]
    )
    assert sc["drawing"]["writes_left"] == ds.WRITES_MAX - 1  # 只还回真退掉的那一次


def test_rewind_with_nothing_written_is_a_named_refusal_and_the_token_form_still_works(
    tool, project
):
    out = tool("tavotto_layout_annotate_undo", session=True)
    assert out.get("isError") is True and out["structuredContent"]["code"] == "nothing_to_rewind"
    neither = tool("tavotto_layout_annotate_undo")
    assert (
        neither.get("isError") is True
        and neither["structuredContent"]["code"] == "undo_token_required"
    )
    w = _write_frame(tool, "丙", (5, 45))
    back = tool("tavotto_layout_annotate_undo", undo_token=w["structuredContent"]["undo_token"])
    assert "isError" not in back  # 老用法（按令牌撤一次）不变


def test_rewind_tolerates_a_token_that_was_already_undone_by_hand(tool, project):
    w1 = _write_frame(tool, "丙", (5, 45))
    _write_frame(tool, "丁", (60, 5))
    tool("tavotto_layout_annotate_undo", undo_token=_last_token(tool))  # Agent 先手动撤了最新那次
    out = tool("tavotto_layout_annotate_undo", session=True)
    sc = out["structuredContent"]
    assert "isError" not in out and sc["stopped"] is None and sc["remaining"] == 0
    assert w1["structuredContent"]["written"]


def test_rewind_stops_and_keeps_the_ledger_when_the_undo_backup_is_gone_but_the_write_is_still_on_disk(
    tool, project
):
    """备份被清理 / 读不到时 `undo()` 也报 undo_unknown——这不能证明已经撤掉：停下，不删账本条目、不还额度。"""
    from tavotto.engine import layoutannotate as la

    original = _revision(project)
    _write_frame(tool, "丙", (5, 45))
    written = _revision(project)
    token = _last_token(tool)
    (la._undo_dir(project, "组图") / f"{token}.json").unlink()  # noqa: SLF001 — 备份被清理
    out = tool("tavotto_layout_annotate_undo", session=True)
    sc = out["structuredContent"]
    assert "isError" not in out and sc["undone"] == [] and sc["remaining"] == 1
    assert (
        sc["stopped"]["code"] == "undo_backup_unavailable" and sc["stopped"]["undo_token"] == token
    )
    assert (
        sc["drawing"]["writes_left"] == ds.WRITES_MAX - 1 and sc["drawing"]["written"] is True
    )  # 额度没还
    assert [c["undo_token"] for c in ds.undo_chain(next(iter(ds._ledgers)))] == [token]  # noqa: SLF001 — 账本链保留
    assert _revision(project) == written != original  # 文档确实没恢复
    text = out["content"][0]["text"]
    assert "撤销备份已经不可用" in text and "⌘Z" in text and "把 X 改成 Y" in text
    assert "回到这次绘图开始前" not in text  # 不能谎称退完了


def test_rewind_counts_a_vanished_backup_as_done_only_when_the_document_is_back_before_that_write(
    tool, project
):
    """手动撤过（备份随之删掉）+ 当前修订号等于那次写入之前：正面证明已退，仍当退完。"""
    from tavotto.engine import layoutannotate as la

    _write_frame(tool, "丙", (5, 45))
    token = _last_token(tool)
    la.undo(project, "组图", token)  # 绕过 Agent 工具，在引擎里直接撤（用户 / 桌面撤销）
    out = tool("tavotto_layout_annotate_undo", session=True)
    sc = out["structuredContent"]
    assert sc["stopped"] is None and sc["remaining"] == 0
    assert sc["drawing"]["writes_left"] == ds.WRITES_MAX  # 证明了已撤：还额度


def _last_token(tool):
    from tavotto.engine import drawingsession as d

    return d.undo_chain(next(iter(d._ledgers)))[0]["undo_token"]  # noqa: SLF001
