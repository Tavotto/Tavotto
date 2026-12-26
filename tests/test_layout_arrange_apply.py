"""插件侧「直接排」（ADR 0235 第 4 期）：与前端 `applyPlanToDoc` 的黄金对拍、方案 / 写入 / 撤销 / 桌面合并，不拉起真组件与真 worker。

求解（`quicklayout.plan`）与出图用桩：判据是**写进排版文件的结果**、复述摘要闸、基线修订号闸、撤销、`agent_additions` 能不能把这次写入
当成一次 Agent 写入报给桌面三方合并，以及没有授权时一个字都不写。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tavotto.engine import (
    layoutannotate as la,
    layoutarrangeapply as aa,
    layoutdigest as ld,
    license as engine_license,
    quicklayout,
)

GOLDEN = Path(__file__).parent / "golden" / "layout_arrange_apply_vectors.json"
CODEX_MCP = Path(__file__).resolve().parents[1] / "codex-plugin" / "mcp"


def _golden():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", _golden(), ids=lambda c: c["name"])
def test_apply_plan_matches_the_golden_vectors_shared_with_the_frontend(case):
    cv = copy.deepcopy(case["canvas"])
    counter = iter(range(1, 99))

    def fid(taken):
        k = f"t_new{next(counter)}"
        taken.add(k)
        return k

    aa.apply_plan_to_canvas(cv, case["res"], id_for=fid)
    assert cv == case["expected"]


# ------------------------------------------------------------------ 方案 / 写入 / 撤销


def _panel(i, x, y, **kw):
    return {
        "id": f"o_p{i}", "type": "panel", "x": x, "y": y, "w": 80.0, "h": 60.0,
        "fileId": f"F{i}.pdf", "fileKind": "pdf", "nativeW": 80, "nativeH": 60, "script": f"f{i}.py",
        "overrides": [], **kw,
    }  # fmt: skip


def _layout(tmp_path, extra=None):
    doc = {
        "schema": 3,
        "project": {"id": "p_test0001", "name": "t"},
        "canvases": [
            {
                "id": "c_main0001", "name": "图版 1", "page": {"w": 180, "h": 200},
                "objects": [_panel(1, 10, 10), _panel(2, 10, 80), *(extra or [])], "guides": [],
            }
        ],
        "activeCanvasId": "c_main0001",
        "createdAt": 0,
        "updatedAt": 0,
    }  # fmt: skip
    store = tmp_path / "tavottofile"
    store.mkdir()
    (store / "组图.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def _fake_plan_factory(seen: list):
    """求解桩：把两张图并排（p2 在左、p1 在右），页面 180×200（keep 模式：页面就是现在的页面）；记下收到的 intent。"""

    def fake(panels, fixed, **kw):
        seen.append({"keys": [p.key for p in panels], "fixed": fixed, **kw})
        a, b = panels[0].key, panels[1].key
        return {
            "ok": True,
            "page": {"w": 180.0, "h": 200.0},
            "panels": [
                {"key": b, "patches": [], "box": [10.0, 5.0, 80.0, 60.0]},
                {"key": a, "patches": [], "box": [95.0, 5.0, 80.0, 60.0]},
            ],
            "labels": [{"key": b, "x": 11.0, "y": 6.0}, {"key": a, "x": 96.0, "y": 6.0}],
            "notes": [],
            "grid": None,
            "spec_changes": [],
            **({"intent": {"applied": True, "tier": 2}} if kw.get("intent") else {}),
        }

    return fake


@pytest.fixture
def licensed(monkeypatch):
    monkeypatch.setattr(engine_license, "has", lambda _f: True)


def _render_for(panel):
    return panel["fileId"], lambda patches: {"manifest": {}}


def _revision(project):
    return la.open_layout(project, "组图").revision


def test_intent_by_id_checks_and_translates_refs():
    refs = {"P1": "o_p1", "P2": "o_p2"}
    got = aa.intent_by_id(
        {"order": ["P2", "P1"], "compare": [["P1", "P2"]], "rationale": "x"}, refs
    )
    assert got["order"] == ["o_p2", "o_p1"] and got["compare"] == [["o_p1", "o_p2"]]
    for bad in (
        {"order": ["P1"], "rationale": "x"},
        {"order": ["P1", "P9"], "rationale": "x"},
        {"order": ["P1", "P2"]},
    ):
        with pytest.raises(aa.ArrangeApplyError) as e:
            aa.intent_by_id(bad, refs)
        assert e.value.code == "bad_intent"


def test_solve_skips_letters_of_figures_out_of_scope_or_locked(monkeypatch, licensed):
    """插件路径与界面同一条规矩：锁定的图自带的 (a)(b)、范围外的图旁边画布上的 (c) 都算已占用；读不了的不拦排版。"""
    monkeypatch.setattr(
        quicklayout, "own_letters", lambda m: [0, 1] if (m or {}).get("own") else []
    )
    seen: list = []
    monkeypatch.setattr(quicklayout, "plan", _fake_plan_factory(seen))
    mark = {"id": "t1", "type": "text", "text": "(c)", "x": 101, "y": 81, "w": 10, "h": 5}
    canvas = {
        "page": {"w": 200, "h": 300},
        "objects": [
            _panel(1, 10, 10), _panel(2, 10, 80), _panel(3, 100, 10, locked=True),
            _panel(4, 100, 80), _panel(5, 10, 150, locked=True), mark,
        ],
    }  # fmt: skip

    def render_for(panel):
        def render(_patches):
            if panel["id"] == "o_p5":
                raise RuntimeError("boom")
            return {"manifest": {"own": panel["id"] == "o_p3"}}

        return panel["fileId"], render

    aa.solve(canvas, ["o_p1", "o_p2", "o_p3", "o_p5"], None, render_for=render_for)
    assert seen[0]["taken"] == {0, 1, 2}


def test_propose_writes_nothing_and_commit_needs_the_echo_digest(tmp_path, monkeypatch, licensed):
    project = _layout(tmp_path)
    seen: list = []
    monkeypatch.setattr(quicklayout, "plan", _fake_plan_factory(seen))
    path = tmp_path / "tavottofile" / "组图.json"
    before = path.read_bytes()
    intent = {"order": ["o_p2", "o_p1"], "compare": [], "emphasis": None, "rationale": "x"}
    plan = aa.propose(
        project, "组图", intent, render_for=_render_for, base_revision=_revision(project)
    )
    assert plan["ok"] and plan["echo"] and path.read_bytes() == before
    assert seen[0]["intent"] == intent  # 意图（对象 id）原样交给一键排版的求解
    with pytest.raises(la.LayoutError) as e:
        aa.commit(
            project,
            "组图",
            intent,
            render_for=_render_for,
            base_revision=_revision(project),
            echo_digest_seen="deadbeef",
        )
    assert e.value.code == "echo_mismatch" and path.read_bytes() == before  # 摘要对不上不写
    # 摘要里的标签 id 是占位：用 commit 自己的口径算出摘要再带回
    digest = _commit_digest(project, intent)

    def stop():
        raise RuntimeError("stopped")

    with pytest.raises(RuntimeError, match="stopped"):
        aa.commit(
            project,
            "组图",
            intent,
            render_for=_render_for,
            base_revision=_revision(project),
            echo_digest_seen=digest,
            before_write=stop,
        )
    assert path.read_bytes() == before
    out = aa.commit(
        project,
        "组图",
        intent,
        render_for=_render_for,
        base_revision=_revision(project),
        echo_digest_seen=digest,
    )
    assert out["written"] and out["undo_token"] and sorted(out["moved"]) == ["o_p1", "o_p2"]
    doc = la.open_layout(project, "组图").doc
    objs = {o["id"]: o for o in doc["canvases"][0]["objects"]}
    assert (objs["o_p2"]["x"], objs["o_p2"]["y"]) == (10.0, 5.0) and (
        objs["o_p1"]["x"],
        objs["o_p1"]["y"],
    ) == (95.0, 5.0)
    labels = [o for o in doc["canvases"][0]["objects"] if o.get("type") == "text"]
    assert [lab["text"] for lab in labels] == ["(a)", "(b)"] and not any(
        o["id"].startswith("t_arr") for o in labels
    )
    assert doc["canvases"][0]["page"] == {"w": 180.0, "h": 200.0}  # 页面已经够大：不缩小


def _commit_digest(project, intent):
    """与 `commit` 同口径（固定 id 工厂）算出 plan 的摘要。"""
    n = {"n": 0}

    def stable(taken):
        n["n"] += 1
        k = f"t_arr{n['n']:05d}"
        taken.add(k)
        return k

    return aa.propose(
        project,
        "组图",
        intent,
        render_for=_render_for,
        base_revision=_revision(project),
        id_for=stable,
    )["echo_digest"]


def test_commit_refuses_a_stale_base_revision_and_undo_restores_the_exact_bytes(
    tmp_path, monkeypatch, licensed
):
    project = _layout(tmp_path)
    monkeypatch.setattr(quicklayout, "plan", _fake_plan_factory([]))
    base = _revision(project)
    intent = {"order": ["o_p2", "o_p1"], "compare": [], "emphasis": None, "rationale": "x"}
    digest = _commit_digest(project, intent)
    with pytest.raises(la.LayoutError) as e:
        aa.commit(
            project,
            "组图",
            intent,
            render_for=_render_for,
            base_revision="0" * 16,
            echo_digest_seen=digest,
        )
    assert e.value.code == "layout_changed" and _revision(project) == base
    out = aa.commit(
        project, "组图", intent, render_for=_render_for, base_revision=base, echo_digest_seen=digest
    )
    assert _revision(project) == out["revision"] != base
    la.undo(project, "组图", out["undo_token"])  # 撤销复用 annotate_undo 同一条路
    assert _revision(project) == base  # 回到写入之前那一份


def test_the_write_is_reported_to_the_desktop_as_one_agent_write_with_position_fields_only(
    tmp_path, monkeypatch, licensed
):
    project = _layout(tmp_path)
    monkeypatch.setattr(quicklayout, "plan", _fake_plan_factory([]))
    base = _revision(project)
    intent = {"order": ["o_p2", "o_p1"], "compare": [], "emphasis": None, "rationale": "x"}
    aa.commit(
        project,
        "组图",
        intent,
        render_for=_render_for,
        base_revision=base,
        echo_digest_seen=_commit_digest(project, intent),
    )
    diff = la.agent_additions(project, "组图", base)
    assert diff is not None, "桌面拿到的应是一次可三方合并的 Agent 写入"
    canvas = diff["canvases"][0]
    changed = {c["after"]["id"]: (c["before"], c["after"]) for c in canvas["changed"]}
    assert set(changed) == {"o_p1", "o_p2"} and len(canvas["added"]) == 2
    for before, after in changed.values():
        keys = {k for k in before if before.get(k) != after.get(k)}
        assert keys <= {"x", "y", "w", "h", "overrides"}, (
            keys
        )  # 只动位置 / 尺寸 / 覆盖：桌面按字段合并


def test_without_a_licence_nothing_is_written_and_the_result_is_pro_required(tmp_path, monkeypatch):
    project = _layout(tmp_path)
    monkeypatch.setattr(engine_license, "has", lambda _f: False)
    path = tmp_path / "tavottofile" / "组图.json"
    before = path.read_bytes()
    asked: list = []

    def spy(panel):
        asked.append(panel["id"])
        return _render_for(panel)

    with pytest.raises(aa.ArrangeApplyError) as e:
        aa.propose(project, "组图", None, render_for=spy, base_revision=_revision(project))
    assert e.value.code == "not_licensed" and path.read_bytes() == before
    assert asked == []  # 没有授权先拒：一张图都没去渲
    res = aa.pro_required_result("zh")
    assert (
        res["code"] == "pro_required"
        and res["feature"] == "quick-layout"
        and res["learn_more"]["url"]
    )


def test_figures_that_cannot_be_rendered_are_fixed_boxes_and_too_few_is_refused(
    tmp_path, monkeypatch, licensed
):
    project = _layout(tmp_path, [_panel(3, 10, 150, fileKind="raster")])
    seen: list = []
    monkeypatch.setattr(quicklayout, "plan", _fake_plan_factory(seen))
    aa.propose(project, "组图", None, render_for=_render_for, base_revision=_revision(project))
    assert [p for p in seen[0]["keys"]] == ["o_p1", "o_p2"] and [
        f["key"] for f in seen[0]["fixed"]
    ] == ["o_p3"]
    with pytest.raises(aa.ArrangeApplyError) as e:
        aa.propose(
            project, "组图", None, render_for=lambda _p: None, base_revision=_revision(project)
        )
    assert e.value.code == "too_few"


def test_digest_of_the_arranged_canvas_is_what_the_agent_reads_back(
    tmp_path, monkeypatch, licensed
):
    """排完之后再读摘要：图的位置是新的、序号标签进摘要（第 2 期的 `label`）。"""
    project = _layout(tmp_path)
    monkeypatch.setattr(quicklayout, "plan", _fake_plan_factory([]))
    intent = {"order": ["o_p2", "o_p1"], "compare": [], "emphasis": None, "rationale": "x"}
    aa.commit(
        project,
        "组图",
        intent,
        render_for=_render_for,
        base_revision=_revision(project),
        echo_digest_seen=_commit_digest(project, intent),
    )
    from tavotto.engine import layoutarrange as lr

    canvas = lr.check_canvas(la._canvas(la.open_layout(project, "组图").doc, None))
    digest = ld.build(canvas, scope=[o["id"] for o in canvas["objects"] if o["type"] == "panel"])
    assert [f["label"] for f in digest["figures"]] == ["(b)", "(a)"]


def test_a_legend_that_cannot_be_moved_is_named_in_the_agent_failure_text():
    """图例挪不开（`QuickLayoutError.why`）：Agent 读到的不是「减少张数」那句通用话。"""
    from tavotto.engine import quicklayout

    assert "图例" in aa.failure_text("not_converged", "legend_overlap")
    assert aa.failure_text("not_converged") == aa.FAILURE_TEXT["not_converged"]
    exc = aa.ArrangeApplyError("not_converged", "x", "legend_overlap")
    assert exc.why == "legend_overlap"
    assert (
        quicklayout.QuickLayoutError("not_converged", why="legend_overlap").why == "legend_overlap"
    )
