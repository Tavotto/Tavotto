"""从零画图：先清单、再分块画、程序拼装、照清单核对（ADR 0223 修订 2026-12-23）。模型一律是桩。"""

from __future__ import annotations

import copy
import json
import math
import re
import threading
import time

import pytest

from tavotto.engine import (
    changeplan as cp,
    drawingreview as dr,
    drawplan as dp,
    vectoredit as ve,
    vectorplan as vp,
)
from test_vector_edit_plan import env  # noqa: F401

PAGE = {"w": 180, "h": 120}
ASK = "画一幅示意图：弯曲的膜上有受体，配体结合后激活胞内的下游蛋白"
PLAN = {
    "title": "受体激活",
    "at_mm": [10, 10],
    "size_mm": [160, 100],
    "blocks": [{"name": "场景", "box": [0, 0, 160, 100]}],
    "parts": [
        {
            "name": "膜",
            "block": "场景",
            "box": [10, 42, 140, 16],
            "draw": "弯曲的双层膜",
            "role": "membrane",
            "label": "磷脂双分子层",
        },
        {
            "name": "受体",
            "block": "场景",
            "box": [74, 36, 12, 28],
            "draw": "穿过膜",
            "role": "membrane_protein",
            "label": "受体",
        },
        {
            "name": "配体",
            "block": "场景",
            "box": [76, 14, 8, 8],
            "draw": "小圆",
            "role": "soluble",
            "label": "配体",
        },
        {
            "name": "下游蛋白",
            "block": "场景",
            "box": [70, 78, 20, 12],
            "draw": "椭圆",
            "role": "organelle",
            "label": "下游蛋白",
        },
    ],
    "links": [
        {"from": "配体", "to": "受体", "meaning": "flow", "label": "结合"},
        {"from": "受体", "to": "下游蛋白", "meaning": "drive", "label": "激活"},
    ],
    "notes": [{"text": "胞外", "at": [18, 20]}, {"text": "胞内", "at": [18, 80]}],
}
DRAWN = {
    "膜": [
        {
            "kind": "curve",
            "closed": True,
            "points": [
                [10, 46, "corner"], [45, 42], [80, 46], [115, 50], [150, 46, "corner"],
                [150, 54, "corner"], [115, 58], [80, 54], [45, 50], [10, 54, "corner"],
            ],
        },
        {
            "kind": "curve",
            "name": "中线",
            "points": [[12, 49.7], [45, 46], [80, 50], [115, 54], [148, 50.3]],
            "stroke": False,
        },
        {
            "kind": "shape",
            "shape": "ellipse",
            "size_mm": 2.4,
            "repeat": {"along": "中线", "count": 40, "side_mm": 4},
        },
        {
            "kind": "shape",
            "shape": "ellipse",
            "size_mm": 2.4,
            "repeat": {"along": "中线", "count": 40, "side_mm": -4},
        },
    ],
    "受体": [{"kind": "shape", "shape": "ellipse", "at": [80, 50], "size_mm": [11, 27]}],
    "配体": [{"kind": "shape", "shape": "ellipse", "at": [80, 18], "size_mm": 7}],
    "下游蛋白": [{"kind": "shape", "shape": "ellipse", "at": [80, 84], "size_mm": [20, 12]}],
}  # fmt: skip


def _canvas(objects=()):
    return {"id": "c_1", "page": PAGE, "objects": list(objects)}


def _plan(**over):
    return dp.check_plan({**copy.deepcopy(PLAN), **over}, PAGE)


def _bench(canvas=None):
    return dp.Bench(canvas or _canvas(), {"instruction": ASK, "confirmed": [], "locale": "zh"})


def _flaws(found):
    """画法上的毛病；「没写是什么」另有专门的测试，这里的小例子多半没写。"""
    return [f for f in found if f["kind"] != "unnamed"]


def _drawn(plan, raw=DRAWN):
    return dp.check_block({"parts": raw}, plan, [p["name"] for p in plan["parts"]], _bench())


def _made(plan, drawn):
    made = dp.assemble(plan, drawn, _bench())
    return made, ve.propose_memory(_canvas(), made["ops"], context={"instruction": ASK})


class Model:
    """假的模型：第一问回清单，分块问回对应部件；`tamper(names, 第几次, 回包)` 可以改回包或回失败原因。"""

    def __init__(self, monkeypatch, plan=PLAN, drawn=DRAWN, tamper=None):
        self.asked: list[list[str]] = []
        self.users: list[str] = []
        self.plan, self.drawn, self.tamper = plan, drawn, tamper
        self.lock = threading.Lock()
        monkeypatch.setattr(
            cp, "_RESOLVE", lambda *a, **k: ({"model": "m", "auth": "key"}, None, "")
        )
        monkeypatch.setattr(cp, "_CALL", self)

    def __call__(self, *, system, user, validate, **kw):
        m = re.search(r"<draw>\n(.*)\n</draw>", user)
        with self.lock:
            self.users.append(user)
            if m is None:
                reply = {"plan": self.plan, "ops": [], "unhandled": []}
            else:
                names = json.loads(m.group(1))
                self.asked.append(names)
                reply = {"parts": {n: self.drawn[n] for n in names if n in self.drawn}}
                if self.tamper:
                    reply = self.tamper(names, len(self.asked), reply)
        if isinstance(reply, str):
            return cp.ai_structured.StructuredResult(ok=False, reason=reply)
        try:
            return cp.ai_structured.StructuredResult(ok=True, value=validate(copy.deepcopy(reply)))
        except ValueError:
            return cp.ai_structured.StructuredResult(ok=False, reason="invalid_output")


# ------------------------------------------------------------------ 清单
def test_plan_is_cleaned_not_refused():
    plan = dp.check_plan(
        {
            "size_mm": [999, 999],
            "blocks": [
                {"name": "A", "box": [0, 0, 60, 60]},
                {"name": "空", "box": [0, 70, 50, 40]},
            ],
            "parts": [
                {
                    "name": "x",
                    "block": "没有这块",
                    "box": [5, 5, 10, 10],
                    "role": "乱写",
                    "count": 12,
                },
                {"name": "x", "box": [20, 5, 900, 10], "label": "第二个"},
                {"name": "坏框", "box": [1, 2, 0, 4]},
                "不是对象",
            ],
            "links": [
                {"from": "x", "to": "第二个", "meaning": "没见过"},
                {"from": "x", "to": "不存在"},
                {"from": "x", "to": "x"},
            ],
        },
        PAGE,
    )
    assert plan["size"] == [180, 120] and plan["at"] == [0, 0]
    assert [p["name"] for p in plan["parts"]] == ["x", "x-2"]
    assert {p["block"] for p in plan["parts"]} == {"A"} and [b["name"] for b in plan["blocks"]] == [
        "A"
    ]
    assert plan["parts"][0]["role"] == "soluble" and plan["parts"][1]["box"][2] == 160  # 夹回图框
    assert [(k["from"], k["to"], k["meaning"]) for k in plan["links"]] == [("x", "x-2", "flow")]
    assert {"from": "x", "to": "不存在"} in plan["lost_links"]


@pytest.mark.parametrize("raw", [None, [], {}, {"parts": []}, {"parts": [{"name": "a"}]}])
def test_plan_without_a_usable_part_is_refused(raw):
    with pytest.raises(ValueError):
        dp.check_plan(raw, PAGE)


# ------------------------------------------------------------------ 拼装：标签、关系照清单来
def test_everything_on_the_list_lands_and_reads_near_its_part():
    plan = _plan()
    drawn, bad = _drawn(plan)
    assert bad == {}
    made, res = _made(plan, drawn)
    assert _flaws(made["found"]) == [] and made["lost"] == []
    assert res["failed"] == []  # 没有字压在图形上
    texts = {o["text"] for o in res["changed"] if o["type"] == "text"}
    assert texts == {"磷脂双分子层", "受体", "配体", "下游蛋白", "结合", "激活", "胞外", "胞内"}
    assert len(res["item_ids"]["膜·3"]) == 40


def test_links_follow_the_part_when_it_moves():
    plan = _plan()
    made, res = _made(plan, _drawn(plan)[0])
    after = {**_canvas(), "objects": res["objects"]}
    ids = res["item_ids"]
    [arrow] = ids["受体→下游蛋白·drive"]
    was = next(o for o in res["objects"] if o["id"] == arrow)
    moved = ve.propose_memory(after, [{"op": "move", "id": ids["下游蛋白"][0], "by_mm": [15, 0]}])
    now = next(o for o in moved["objects"] if o["id"] == arrow)
    assert now["w"] > was["w"] + 5


def test_blank_space_is_trimmed():
    plan = _plan(
        parts=[{"name": "a", "box": [60, 40, 20, 10]}, {"name": "b", "box": [100, 40, 20, 10]}],
        links=[],
        notes=[],
    )
    frame, _items = dp.build(plan, {})
    assert frame["size_mm"] == [70, 20]
    # 收紧之后仍在原来那块地方的中间
    assert frame["at_mm"] == [10 + 45, 10 + 40]


def test_steps_are_joined_by_arrows_in_the_gap_between_blocks():
    plan = _plan(
        blocks=[
            {"name": "一", "box": [0, 0, 60, 60], "heading": "① 内陷"},
            {"name": "二", "box": [80, 0, 60, 60], "heading": "② 脱离"},
        ],
        parts=[
            {"name": "a", "block": "一", "box": [10, 20, 40, 30]},
            {"name": "b", "block": "二", "box": [90, 20, 40, 30]},
        ],
        links=[{"from": "一", "to": "二", "meaning": "become"}],
        notes=[],
    )
    made, res = _made(plan, {})
    by_id = {o["id"]: o for o in res["objects"]}
    [arrow] = [by_id[i] for i in res["item_ids"]["一→二·become"]]
    frame = by_id[res["item_ids"][f"{dp.FRAME}__box"][0]]
    left = plan["at"][0] + 60 - (0 if frame["w"] else 0)
    assert 6 <= arrow["w"] <= 14 and arrow["h"] <= 8.5 and arrow["x"] >= left - 0.1
    heads = {o["text"]: o for o in res["objects"] if o["type"] == "text"}
    assert set(heads) == {"① 内陷", "② 脱离"}


@pytest.mark.parametrize(
    "a, b, want",
    [
        ([0, 0, 10, 10], [30, 0, 10, 10], ("e", "w")),
        ([30, 0, 10, 10], [0, 0, 10, 10], ("w", "e")),
        ([0, 0, 10, 10], [2, 40, 10, 10], ("s", "n")),
        ([0, 0, 40, 40], [28, 15, 8, 8], ("e", "e")),  # 从外缘进到里面的东西
        ([28, 15, 8, 8], [0, 0, 40, 40], ("e", "e")),
    ],
)
def test_link_sides(a, b, want):
    assert dp._sides(a, b) == want


def test_a_link_takes_the_side_that_does_not_cross_other_parts():
    receptor, membrane, target = [74, 36, 12, 28], [10, 42, 140, 16], [30, 78, 20, 12]
    assert dp._sides(receptor, target) == ("w", "e")  # 只看相对位置会贴着膜走
    assert dp._route(receptor, target, [membrane])[0] == "s"
    assert dp._route(receptor, target, []) == ("w", "e")


def test_a_crowded_figure_is_still_one_step():
    parts = [
        {"name": f"p{k}", "box": [2 + 9 * (k % 17), 2 + 9 * (k // 17), 6, 6]} for k in range(100)
    ]
    plan = _plan(parts=parts, notes=[], links=[{"from": "p0", "to": "p99", "meaning": "link"}])
    made, res = _made(plan, {p["name"]: dp._stand_in(p) for p in plan["parts"]})
    assert _flaws(made["found"]) == [] and res["failed"] == []
    assert len(res["item_ids"]) == 102


# ------------------------------------------------------------------ 写错的只丢那一条
def test_one_bad_item_costs_only_itself():
    plan = _plan()
    raw = {
        **DRAWN,
        "受体": [
            *DRAWN["受体"],
            {"kind": "shape", "shape": "没有这种", "at": [80, 40], "size_mm": 3},
        ],
    }
    drawn, bad = _drawn(plan, raw)
    assert set(bad) == {"受体"} and len(drawn["受体"]) == 1
    assert _flaws(_made(plan, drawn)[0]["found"]) == []


def test_dropped_main_item_hands_its_name_to_the_next():
    plan = _plan()
    raw = {
        **DRAWN,
        "受体": [
            {"kind": "shape", "shape": "没有这种", "at": [80, 40], "size_mm": 3},
            *DRAWN["受体"],
        ],
    }
    drawn, _bad = _drawn(plan, raw)
    assert [it["name"] for it in drawn["受体"]] == ["受体"]
    assert _flaws(_made(plan, drawn)[0]["found"]) == []  # 连线仍接得上


def test_part_drawn_in_the_wrong_place_is_reported():
    raw = {**DRAWN, "配体": [{"kind": "shape", "shape": "ellipse", "at": [20, 80], "size_mm": 7}]}
    drawn, bad = _drawn(_plan(), raw)
    assert "位置或大小不对" in bad["配体"][0] and "配体" in drawn


def test_missing_part_is_held_by_a_simple_shape_and_said():
    plan = _plan()
    drawn, bad = _drawn(plan, {k: v for k, v in DRAWN.items() if k != "下游蛋白"})
    assert bad == {"下游蛋白": ["没有画"]}
    made, res = _made(plan, drawn)
    assert [(f["kind"], f["item"]) for f in _flaws(made["found"])] == [("part", "下游蛋白")]
    assert res["item_ids"]["受体→下游蛋白·drive"]
    assert dp.unhandled(plan, made["found"], "zh-CN") == [
        {"reason": "「下游蛋白」暂以简单形状代替"}
    ]
    assert dp.unhandled(plan, made["found"], "ja")[0]["reason"].endswith("for now")


def test_wrong_count_is_a_finding():
    plan = _plan(parts=[{"name": "颗粒", "box": [10, 10, 60, 40], "count": 30}], links=[], notes=[])
    dots = {"kind": "shape", "shape": "ellipse", "at": [40, 30], "size_mm": 2}
    few, _bad = _drawn(plan, {"颗粒": [{**dots, "repeat": {"cols": 4, "rows": 2, "gap_mm": 10}}]})
    assert [f["kind"] for f in _flaws(_made(plan, few)[0]["found"])] == ["count"]
    many, _bad = _drawn(plan, {"颗粒": [{**dots, "repeat": {"cols": 6, "rows": 5, "gap_mm": 6}}]})
    assert _flaws(_made(plan, many)[0]["found"]) == []


# ------------------------------------------------------------------ 与模型的往返
def test_whole_figure_goes_plan_then_blocks(monkeypatch):
    model = Model(monkeypatch)
    out = cp.ask_vector_edits(ASK, _canvas())
    assert model.asked == [["膜", "受体", "配体", "下游蛋白"]] and len(model.users) == 2
    assert out["unhandled"] == [] and _flaws(out["drawing"]["found"]) == []
    assert vp.plan(_canvas(), out["ops"], context={"instruction": ASK})["ok"]


def test_small_edits_still_answer_with_ops_in_one_call(fake_ops):
    out = cp.ask_vector_edits("把字号改成 10", vp.check_canvas(_canvas()))
    assert out["ops"] == [] and "drawing" not in out and len(fake_ops) == 1


@pytest.fixture
def fake_ops(monkeypatch):
    seen = []

    def call(*, user, validate, **kw):
        seen.append(user)
        return cp.ai_structured.StructuredResult(
            ok=True, value=validate({"ops": [], "unhandled": []})
        )

    monkeypatch.setattr(cp, "_RESOLVE", lambda *a, **k: ({"model": "m", "auth": "key"}, None, ""))
    monkeypatch.setattr(cp, "_CALL", call)
    return seen


def test_too_long_for_one_answer_is_split_in_half(monkeypatch):
    model = Model(monkeypatch, tamper=lambda who, n, r: "over_budget" if len(who) > 2 else r)
    out = cp.ask_vector_edits(ASK, _canvas())
    assert model.asked == [["膜", "受体", "配体", "下游蛋白"], ["膜", "受体"], ["配体", "下游蛋白"]]
    assert _flaws(out["drawing"]["found"]) == []


def test_a_dropped_connection_is_tried_again(monkeypatch):
    model = Model(monkeypatch, tamper=lambda who, n, r: "transport" if n == 1 else r)
    assert _flaws(cp.ask_vector_edits(ASK, _canvas())["drawing"]["found"]) == []
    assert len(model.asked) == 2


def test_out_of_quota_is_not_tried_again(monkeypatch):
    model = Model(monkeypatch, tamper=lambda who, n, r: "quota")
    with pytest.raises(cp.PlanFailure) as err:
        cp.ask_vector_edits(ASK, _canvas())
    assert err.value.code == "change_plan_model_quota" and len(model.asked) == 1


def test_only_the_bad_part_is_asked_again(monkeypatch):
    def tamper(who, n, reply):
        if n == 1:
            reply["parts"]["受体"] = [
                {"kind": "shape", "shape": "没有这种", "at": [80, 50], "size_mm": 5}
            ]
        return reply

    model = Model(monkeypatch, tamper=tamper)
    out = cp.ask_vector_edits(ASK, _canvas())
    assert model.asked[1] == ["受体"] and "原写法" not in model.users[1]
    assert _flaws(out["drawing"]["found"]) == []


def test_one_failed_block_does_not_sink_the_others(monkeypatch):
    plan = copy.deepcopy(PLAN)
    plan["blocks"] = [
        {"name": "上", "box": [0, 0, 160, 65]},
        {"name": "下", "box": [0, 66, 160, 34]},
    ]
    for p in plan["parts"]:
        p["block"] = "下" if p["name"] == "下游蛋白" else "上"
    Model(monkeypatch, plan=plan, tamper=lambda who, n, r: "timeout" if "下游蛋白" in who else r)
    out = cp.ask_vector_edits(ASK, _canvas(), locale="zh-CN")
    assert out["ops"] and out["unhandled"] == [{"reason": "「下游蛋白」暂以简单形状代替"}]


def test_cancelled_run_stops_asking(monkeypatch):
    model = Model(monkeypatch)
    with pytest.raises(cp.PlanFailure):
        cp.ask_vector_edits(ASK, _canvas(), stopped=lambda: len(model.users) >= 1)
    assert model.asked == []


# ------------------------------------------------------------------ 看图修正只重画点名的部件
def _revised(monkeypatch, reply):
    Model(monkeypatch)
    first = cp.ask_vector_edits(ASK, _canvas())
    monkeypatch.setattr(
        cp,
        "_CALL",
        lambda *, validate, **kw: cp.ai_structured.StructuredResult(ok=True, value=validate(reply)),
    )
    return first, cp.revise_drawing(first["drawing"], first, ASK, _canvas())


def test_revision_redraws_named_parts_and_relays_labels(monkeypatch):
    new = [{"kind": "shape", "shape": "rect", "at": [40, 84], "size_mm": [20, 12]}]
    first, got = _revised(
        monkeypatch, {"parts": {"下游蛋白": new}, "boxes": {"下游蛋白": [30, 78, 20, 12]}}
    )
    assert got["ops"] != first["ops"] and _flaws(got["drawing"]["found"]) == []
    assert got["drawing"]["drawn"]["膜"] == first["drawing"]["drawn"]["膜"]


@pytest.mark.parametrize(
    "reply",
    [
        {"parts": {}},
        {"parts": {}, "boxes": {"没有这个": [0, 0, 12, 28]}},
        {"parts": {"受体": [{"kind": "shape", "shape": "没有这种", "at": [1, 1], "size_mm": 3}]}},
    ],
)
def test_revision_with_nothing_usable_keeps_the_first_version(monkeypatch, reply):
    first, got = _revised(monkeypatch, reply)
    assert got is first


# ------------------------------------------------------------------ 错误没点名条目时也只丢那一条
@pytest.mark.parametrize(
    "wrong",
    [
        {"role": "没有这个角色"},
        {"fill": "不是颜色"},
        {"style": {"fill": {"ref": "没有这个变量"}}},
        {"strokePt": 900},
    ],
)
def test_unnamed_errors_are_traced_to_the_item(wrong):
    plan = _plan()
    spot = {"kind": "shape", "shape": "rect", "at": [80, 40], "size_mm": 3}
    raw = {
        **DRAWN,
        "受体": [*DRAWN["受体"], {**spot, **wrong}, {**spot, "dash": "dashed", "fillOpacity": 0.5}],
    }
    drawn, bad = _drawn(plan, raw)
    assert [it["name"] for it in drawn["受体"]] == ["受体", "受体·3"] and set(bad) == {"受体"}


# ------------------------------------------------------------------ 从接口走一遍：清单 → 分块画 → 看图修正
def test_endpoint_draws_looks_and_redraws_one_part(env, monkeypatch):  # noqa: F811
    client = env[1]
    calls: list[tuple[str, int]] = []
    new = [{"kind": "shape", "shape": "rect", "at": [80, 84], "size_mm": [20, 12]}]

    def call(*, user, validate, images=None, **kw):
        if "<revise>" in user:
            step, reply = "look", {"parts": {"下游蛋白": new}}
        elif "<draw>" in user:
            step, reply = "draw", {"parts": DRAWN}
        else:
            step, reply = "plan", {"plan": PLAN, "ops": []}
        calls.append((step, len(images or [])))
        return cp.ai_structured.StructuredResult(ok=True, value=validate(copy.deepcopy(reply)))

    monkeypatch.setattr(cp, "_RESOLVE", lambda *a, **k: ({"model": "m", "auth": "key"}, None, ""))
    monkeypatch.setattr(cp, "_CALL", call)
    monkeypatch.setattr(dr, "unfaithful_reason", lambda _objs: None)
    r = client.post("/api/vector-edit/plan", json={"canvas": _canvas(), "instruction": ASK})
    pid = r.get_json()["plan_id"]
    for _ in range(400):
        out = client.get(f"/api/vector-edit/plan/{pid}").get_json()
        if out["state"] != "running":
            break
        time.sleep(0.05)
    assert out["state"] == "ready", out
    plan = out["plan"]
    assert [c[0] for c in calls] == ["plan", "draw", "look"] and plan["ok"]
    assert plan["review"]["version"] == "revised" and plan["unhandled"] == []
    assert "drawing" not in plan and "item_ids" not in plan  # 内部的清单不外传
    assert any(o.get("shape") == "rect" and o["w"] == 20 for o in plan["objects"])
    # 卡上重算用的是同一份补丁：原样发回去仍然落得下
    again = client.post(
        "/api/vector-edit/plan",
        json={"canvas": _canvas(), "ops": plan["ops"], "instruction_text": ASK},
    ).get_json()
    assert again["ok"] and [o["id"] for o in again["objects"]] == [o["id"] for o in plan["objects"]]


def test_a_label_for_a_batch_may_sit_inside_the_container_around_it():
    plan = _plan(
        parts=[
            {"name": "溶酶体", "box": [40, 20, 60, 50], "role": "organelle"},
            {"name": "酶", "box": [58, 36, 24, 16], "role": "accent", "label": "水解酶"},
        ],
        links=[],
        notes=[],
    )
    dots = {"kind": "shape", "shape": "ellipse", "at": [70, 44], "size_mm": 3}
    drawn, bad = _drawn(
        plan,
        {
            "溶酶体": [{"kind": "shape", "shape": "ellipse", "at": [70, 45], "size_mm": [60, 50]}],
            "酶": [{**dots, "repeat": {"cols": 4, "rows": 3, "gap_mm": 4}}],
        },
    )
    made, res = _made(plan, drawn)
    assert bad == {} and _flaws(made["found"]) == [] and res["failed"] == []


def test_a_membrane_label_stays_next_to_the_line():
    line = [{"kind": "curve", "points": [[10, 40], [40, 60], [70, 40]]}]
    part = {"name": "膜", "box": [10, 40, 60, 20]}
    assert dp._label_sides(part, line, set())[:3] == ["in", "n", "s"]
    assert dp._label_sides(part, line, {"n"})[1] == "s"
    assert dp._label_sides({"name": "a", "box": [0, 0, 10, 10]}, [], {"e"})[1] == "n"


# ------------------------------------------------------------------ 真模型试画（2026-12-23）里看到的
def test_only_directed_links_between_touching_parts_are_drawn():
    parts = [
        {"name": "壳", "box": [40, 40, 20, 20], "role": "color1"},
        {"name": "芯", "box": [46, 46, 8, 8], "role": "accent"},
        {"name": "板", "box": [60, 40, 20, 20], "role": "color3"},
    ]
    links = [
        {"from": "壳", "to": "芯", "meaning": "flow", "label": "包着"},  # 在里面：位置已经说明
        {"from": "壳", "to": "板", "meaning": "link"},  # 贴着、没有方向：同上
    ]
    plan = _plan(parts=parts, links=links, notes=[])
    made, res = _made(plan, {p["name"]: dp._stand_in(p) for p in plan["parts"]})
    assert _flaws(made["found"]) == [] and not [
        o for o in res["objects"] if o["type"] in ("arrow", "text")
    ]
    heat = {"from": "壳", "to": "板", "meaning": "flow", "label": "热"}
    plan = _plan(parts=parts, links=[*links[:1], heat], notes=[])
    _, res = _made(plan, {p["name"]: dp._stand_in(p) for p in plan["parts"]})
    [arrow] = [o for o in res["objects"] if o["type"] == "arrow"]
    assert arrow["w"] > 10  # 跨过交界，两头各伸进去一截


def test_a_note_written_inside_a_part_is_not_an_overlap():
    plan = _plan(
        parts=[{"name": "细胞", "box": [20, 10, 100, 70], "role": "organelle"}],
        links=[],
        notes=[{"text": "胞内", "at": [90, 55]}],
    )
    made, res = _made(plan, {"细胞": dp._stand_in(plan["parts"][0])})
    assert _flaws(made["found"]) == [] and res["failed"] == []


def test_parts_that_fell_outside_the_parts_key_are_still_read():
    plan = _plan()
    raw = {"parts": {"膜": DRAWN["膜"]}, **{k: v for k, v in DRAWN.items() if k != "膜"}}
    drawn, bad = dp.check_block(raw, plan, [p["name"] for p in plan["parts"]], _bench())
    assert bad == {} and set(drawn) == set(DRAWN)


def test_revision_is_asked_again_after_a_dropped_connection(monkeypatch):
    Model(monkeypatch)
    first = cp.ask_vector_edits(ASK, _canvas())
    n = []

    def call(*, validate, **kw):
        n.append(1)
        if len(n) == 1:
            return cp.ai_structured.StructuredResult(ok=False, reason="transport")
        return cp.ai_structured.StructuredResult(ok=True, value=validate({"parts": {}}))

    monkeypatch.setattr(cp, "_CALL", call)
    assert cp.revise_drawing(first["drawing"], first, ASK, _canvas()) is first and len(n) == 2


# ------------------------------------------------------------------ 通用绘图能力：不偏向任何一个学科（2026-12-23 维护者）
def _scene(parts, **over):
    raw = {"at_mm": [8, 8], "size_mm": [160, 100], "blocks": [], "parts": parts, **over}
    return dp.check_plan(raw, PAGE)


def _rect_item(x, y, w, h, **over):
    at = [x + w / 2, y + h / 2]
    return {"kind": "shape", "shape": "rect", "at": at, "size_mm": [w, h], **over}


def test_the_prompts_do_not_teach_one_field():
    said = dp.offer_block() + dp.block_system()
    for word in ("膜", "磷脂", "受体", "细胞", "蛋白", "囊泡", "membrane", "organelle", "soluble"):
        assert word not in said, word
    plan = _plan()
    assert "membrane" not in dp.block_prompt(plan, ["膜"], ASK)


def test_hatching_stays_inside_the_outline():
    part = {"name": "座", "box": [20, 20, 40, 20], "role": "membrane"}
    [body, *lines] = dp._part_items(
        part, [{**_rect_item(20, 20, 40, 20), "hatch": {"angle_deg": 45, "gap_mm": 2}}]
    )
    assert "hatch" not in body and len(lines) > 10
    for it in lines:
        (ax, ay), (bx, by) = it["points"]
        assert all(19.99 <= x <= 60.01 for x in (ax, bx))
        assert all(19.99 <= y <= 40.01 for y in (ay, by))
        assert (bx - ax) == pytest.approx(ay - by, abs=0.01)  # 45°，往右上
    dense = dp._hatched(body, {"gap_mm": 0.01}, 1)
    assert len(dense) <= dp.MAX_HATCH
    assert dp._hatched(body, "45", 1) == []


def test_a_section_with_dimensions_lands_whole():
    plan = _scene(
        [
            {"name": "座", "box": [40, 20, 60, 20], "role": "color1", "label": "轴承座"},
            {"name": "轴", "box": [30, 40, 80, 16], "role": "color4", "label": "轴"},
        ],
        dims=[
            {"from": [30, 64], "to": [110, 64], "text": "80 mm"},
            {"from": [118, 40], "to": [118, 56], "text": "⌀16"},
            {"from": [1, 1], "to": [1, 1], "text": "太短"},
        ],
    )
    raw = {
        "座": [_rect_item(40, 20, 60, 20, hatch={"angle_deg": 45, "gap_mm": 2.5})],
        "轴": [_rect_item(30, 40, 80, 16)],
    }
    drawn, bad = _drawn(plan, raw)
    made, res = _made(plan, drawn)
    assert bad == {} and made["lost"] == [] and _flaws(made["found"]) == [] and res["ok"]
    assert {"80 mm", "Ø16"} <= {o.get("text") for o in res["objects"]}


def test_elbow_links_turn_once_and_straight_ones_stay_straight():
    assert dp._elbow([0, 0, 10, 10], [50, 40, 10, 10], []) is not None
    assert dp._elbow([0, 0, 10, 10], [50, 0, 10, 10], []) is None
    way, s, t = dp._elbow([0, 0, 10, 10], [50, 40, 10, 10], [[50, 0, 10, 10]])
    assert (way, s, t) == ("elbow-v", "s", "w")  # 横着先走会穿过右上角那个
    plan = _scene(
        [
            {"name": "塔", "box": [120, 40, 14, 50], "role": "color4"},
            {"name": "机", "box": [60, 10, 18, 12], "role": "accent"},
        ],
        links=[{"from": "塔", "to": "机", "meaning": "flow", "label": "循环", "route": "elbow"}],
    )
    made, res = _made(plan, {p["name"]: dp._stand_in(p) for p in plan["parts"]})
    assert _flaws(made["found"]) == [] and made["lost"] == [] and res["ok"]


def test_arrows_start_at_the_drawn_outline_not_the_middle_of_a_line():
    row = {"kind": "shape", "size_mm": 2, "repeat": {"along": "轨", "count": 9, "side_mm": 4}}
    items = [{"kind": "curve", "name": "轨", "points": [[10, 50], [90, 50]], "stroke": False}, row]
    assert dp._port(items, "s") == [0.0, 5.0] and dp._port(items, "n") == [0.0, -5.0]
    assert dp._port([_rect_item(0, 0, 10, 10)], "n") is None


def test_a_grid_is_pulled_in_from_the_edge_of_its_container():
    plan = _scene([{"name": "罐", "box": [20, 20, 30, 30], "role": "color1"}])
    grid = {
        "kind": "shape",
        "at": [35, 35],
        "size_mm": 2,
        "repeat": {"cols": 6, "rows": 6, "gap_mm": 4},
    }
    items = dp._part_items(plan["parts"][0], [_rect_item(20, 20, 30, 30), grid])
    gap = dp._kept_inside(plan, {"罐": items})["罐"][1]["repeat"]["gap_mm"]
    assert 6 * 2 + 5 * gap[0] <= 30 and gap[0] < 4


def test_long_link_text_wraps_and_small_pale_dots_keep_their_outline():
    assert "\n" in dp._wrapped("经压缩后返回反应器入口继续参与反应", 16.0, 8)
    assert dp._wrapped("heat", 16.0, 8) == "heat"
    part = {"name": "粒", "box": [0, 0, 9, 9], "role": "soluble"}
    [dot] = dp._part_items(part, [{"kind": "shape", "at": [4, 4], "size_mm": 2, "stroke": False}])
    assert "stroke" not in dot


# ------------------------------------------------------------------ 模型说关系，程序算位置；画过一次的东西直接复用
LAYERS = [
    {"name": "上层", "box": [23, 20, 90, 21], "role": "color1", "label": "上层"},
    {"name": "下层", "box": [19, 45, 104, 12], "role": "color2", "label": "下层"},
]
STACK = [
    {"rule": "same_size", "parts": ["上层", "下层"], "axis": "w"},
    {"rule": "align", "parts": ["上层", "下层"], "edge": "centerX"},
    {"rule": "touch", "parts": ["上层", "下层"], "side": "bottom"},
]


def _boxes(plan):
    return {p["name"]: p["box"] for p in plan["parts"]}


def test_relations_correct_sloppy_boxes():
    plan = _scene(LAYERS, layout=STACK, dims=[{"part": "上层", "axis": "w", "text": "2 cm"}])
    boxes = _boxes(plan)
    assert boxes["上层"] == [23, 20, 90, 21] and boxes["下层"] == [23, 41, 90, 12]
    a, b = dp.dim_ends(plan, plan["dims"][0])
    assert (a[0], b[0]) == (23, 113) and a[1] == b[1] and not 20 <= a[1] <= 53


def test_a_wavy_boundary_between_touching_layers_leaves_no_gap():
    plan = _scene(LAYERS, layout=STACK)
    top = [[23, 42.5, "corner"], [45, 41], [68, 44], [90, 41], [113, 42.5, "corner"]]
    wavy = {
        "kind": "curve",
        "closed": True,
        "points": [*top, [113, 53, "corner"], [23, 53, "corner"]],
    }
    drawn, bad = _drawn(plan, {"上层": [_rect_item(23, 20, 90, 21)], "下层": [wavy]})
    full, order = dp.sealed(plan, dp.realized(plan, drawn))
    assert bad == {} and order == ["上层", "下层"]  # 起伏的那层压在上面
    low = max(p[1] for p in dp._outline(full["上层"][0]))
    assert low >= max(dp._profile(full["下层"], "n", 24, 112)) - 0.01
    # 起伏的一层先声明时，叠放顺序换过来
    flipped = _scene(LAYERS[::-1], layout=STACK)
    assert dp.sealed(flipped, dp.realized(flipped, drawn))[1] == ["上层", "下层"]


def test_a_part_that_is_like_another_is_copied_not_asked_for(monkeypatch):
    parts = [
        {"name": "座", "box": [20, 40, 14, 12], "role": "color1", "draw": "三角支座"},
        {"name": "座2", "box": [100, 40, 14, 12], "role": "color1", "like": "座", "mirror": "x"},
        {"name": "簧", "box": [50, 40, 40, 20], "role": "color3", "array": {"cols": 4, "rows": 1}},
    ]
    plan = {"at_mm": [8, 8], "size_mm": [160, 100], "blocks": [], "parts": parts}
    cell = dp.draw_box(dp.check_plan(plan, PAGE)["parts"][2])
    seat = {
        "kind": "curve",
        "closed": True,
        "smooth": False,
        "points": [[20, 40], [34, 52], [20, 52]],
    }
    drawn = {"座": [seat], "簧": [_rect_item(*cell)]}
    model = Model(monkeypatch, plan, drawn)
    got = cp.ask_vector_edits(ASK, _canvas())
    assert model.asked == [["座", "簧"]] and _flaws(got["drawing"]["found"]) == []
    full = dp.realized(got["drawing"]["plan"], got["drawing"]["drawn"])
    assert [p[0] for p in full["座2"][0]["points"]] == pytest.approx([114, 100, 114])
    assert len(full["簧"]) == 4 and len({it["name"] for it in full["簧"]}) == 4


def test_moving_a_part_does_not_need_a_redraw(monkeypatch):
    first, got = _revised(monkeypatch, {"parts": {}, "boxes": {"下游蛋白": [30, 78, 20, 12]}})
    assert got is not first and _flaws(got["drawing"]["found"]) == []
    [it] = got["drawing"]["drawn"]["下游蛋白"]
    assert it["at"] == pytest.approx([40, 84])
    rule = {"rule": "align", "parts": ["受体", "下游蛋白"], "edge": "centerX"}
    _, got = _revised(monkeypatch, {"layout": [rule]})
    assert rule in got["drawing"]["plan"]["layout"]


def test_one_part_too_long_for_an_answer_is_asked_for_more_simply(monkeypatch):
    def tamper(names, n, reply):
        return "over_budget" if "受体" in names and n < 5 else reply

    model = Model(monkeypatch, tamper=tamper)
    got = cp.ask_vector_edits(ASK, _canvas())
    assert "受体" in got["drawing"]["drawn"] or got["unhandled"]
    assert any(dp.SIMPLER in u for u in model.users)


# ------------------------------------------------------------------ 七个领域第一次真模型试画暴露的问题
def _curve(points, **over):
    return {"kind": "curve", "points": points, **over}


def test_a_round_part_touching_a_flat_one_does_not_stretch_it():
    parts = [
        {"name": "圈", "box": [20, 20, 70, 8], "role": "color1"},
        {"name": "珠", "box": [50, 28, 10, 10], "role": "accent"},
    ]
    plan = _scene(parts, layout=[{"rule": "touch", "parts": ["圈", "珠"], "side": "s"}])
    ball = {"kind": "shape", "shape": "ellipse", "at": [55, 33], "size_mm": [10, 10]}
    drawn, _ = _drawn(plan, {"圈": [_rect_item(20, 20, 70, 8)], "珠": [ball]})
    full, _ = dp.sealed(plan, dp.realized(plan, drawn))
    assert dp._extent(full["圈"]) == pytest.approx([20, 20, 70, 8])


def test_two_wavy_faces_leave_no_gap_and_what_is_inside_goes_under_too():
    parts = [*LAYERS, {"name": "晶", "box": [30, 22, 70, 17], "role": "color1"}]
    plan = _scene(parts, layout=STACK)
    up = [
        [23, 20, "corner"],
        [113, 20, "corner"],
        [113, 40, "corner"],
        [90, 41],
        [68, 39.5],
        [45, 41],
    ]
    top = [[23, 42.5, "corner"], [45, 41], [68, 44], [90, 41], [113, 42.5, "corner"]]
    drawn, _ = _drawn(
        plan,
        {
            "上层": [_curve([*up, [23, 40, "corner"]], closed=True)],
            "下层": [_curve([*top, [113, 53, "corner"], [23, 53, "corner"]], closed=True)],
            "晶": [_rect_item(30, 22, 70, 17)],
        },
    )
    full, order = dp.sealed(plan, dp.realized(plan, drawn))
    assert order == ["上层", "晶", "下层"]
    above, below = (dp._profile(full[n], s, 24, 112) for n, s in (("上层", "s"), ("下层", "n")))
    assert min(above) >= max(below) - 0.3


def test_an_array_drawn_whole_is_kept_as_it_is():
    plan = _scene(
        [
            {
                "name": "条纹",
                "box": [40, 20, 6, 40],
                "role": "accent",
                "array": {"cols": 1, "rows": 5},
            }
        ]
    )
    rows = [_rect_item(40, 20 + 9 * k, 6, 4) for k in range(5)]
    drawn, bad = _drawn(plan, {"条纹": rows})
    assert bad == {} and len(dp.realized(plan, drawn)["条纹"]) == 5


def test_a_line_with_a_little_triangle_becomes_an_arrow():
    plan = _scene([{"name": "力", "box": [40, 20, 6, 20], "role": "accent"}])
    tip = _curve([[40, 33], [46, 33], [43, 40]], closed=True, smooth=False, stroke=False)
    drawn, _ = _drawn(plan, {"力": [_curve([[43, 20], [43, 34]]), tip]})
    [arrow] = drawn["力"]
    assert arrow["headEnd"] == "triangle" and arrow["points"][-1] == pytest.approx([43, 40])
    side = _curve([[60, 20], [66, 20], [63, 40]], closed=True, smooth=False)  # 别处的三角不动
    assert len(dp._headed([_curve([[43, 20], [43, 34]]), side])) == 2


def test_an_arrow_goes_straight_through_what_is_sandwiched_between():
    a, mid, b = [20, 10, 40, 10], [20, 20, 40, 6], [20, 26, 40, 10]
    assert dp._route(a, b, [mid]) == ("s", "n")


def test_the_same_direction_is_not_drawn_twice():
    parts = [
        {"name": "源", "box": [10, 20, 20, 10], "role": "color1"},
        {"name": "漏", "box": [90, 20, 20, 10], "role": "color1"},
        {"name": "流", "box": [40, 22, 40, 4], "role": "accent", "label": "电子流"},
    ]
    links = [{"from": "源", "to": "漏", "meaning": "flow", "label": "电子流"}]
    assert dp._drawn_links(_scene(parts, links=links)) == []


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("R_A", "R_{A}"),
        ("支座反力 R_B", "支座反力 R_{B}"),
        ("x^2", "x^{2}"),
        ("my_file_v2", "my_file_v2"),
        ("R_{A}", "R_{A}"),
    ],
)
def test_plain_subscripts_are_typeset(raw, want):
    assert dp._scripts(raw) == want


def test_a_triangle_that_is_the_thing_itself_is_not_taken_for_an_arrowhead():
    plan = _scene([{"name": "支座", "box": [20, 56, 16, 12], "role": "color1"}])
    ground = _rect_item(20, 65, 16, 3, hatch={"angle_deg": 45, "gap_mm": 2})
    body = _curve([[28, 56], [35, 65], [21, 65]], closed=True, smooth=False)
    drawn, _ = _drawn(plan, {"支座": [ground, body]})
    assert any(it.get("closed") for it in drawn["支座"])
    assert not any("headEnd" in it for it in drawn["支座"])


def test_two_balls_in_one_part_keep_their_distance():
    plan = _scene([{"name": "珠", "box": [74, 23, 12, 54], "role": "accent"}])
    balls = [
        {"kind": "shape", "shape": "ellipse", "at": [80, y], "size_mm": [12, 12]} for y in (29, 71)
    ]
    drawn, _ = _drawn(plan, {"珠": balls})
    assert [it["at"] for it in drawn["珠"]] == [pytest.approx([80, 29]), pytest.approx([80, 71])]


def test_borderless_white_shapes_stay_visible():
    plan = _scene([{"name": "纹", "box": [20, 20, 10, 30], "role": "color4"}])
    drawn, _ = _drawn(plan, {"纹": [_rect_item(20, 20, 10, 30, stroke=False)]})
    assert drawn["纹"][0]["style"]["fill"] == {"ref": "nucleic.line"}


def test_a_link_named_like_its_own_end_is_still_drawn():
    parts = [
        {"name": "罐", "box": [10, 20, 20, 20], "role": "color1", "label": "原料"},
        {"name": "泵", "box": [60, 20, 20, 20], "role": "color2", "label": "泵"},
    ]
    links = [{"from": "罐", "to": "泵", "meaning": "flow", "label": "原料"}]
    assert len(dp._drawn_links(_scene(parts, links=links))) == 1


def test_the_frame_grows_to_hold_text_that_sticks_out():
    parts = [
        {"name": "屏", "box": [100, 20, 6, 40], "role": "color1", "label": "明暗相间的干涉条纹示意"}
    ]
    plan = _scene(parts)
    plan["size"] = [112, 80]
    drawn, _ = _drawn(plan, {"屏": [_rect_item(100, 20, 6, 40)]})
    made = dp.assemble(plan, drawn, _bench())
    assert not any("figure__box" in f["item"] for f in made["found"])


def test_an_array_drawn_whole_with_its_own_repeat_is_kept_too():
    part = {
        "name": "柱",
        "box": [32, 22, 100, 30],
        "role": "color1",
        "array": {"cols": 10, "rows": 1},
    }
    plan = _scene([part])
    cell = [[78, 22], [86, 22], [86, 52], [78, 52]]
    rows = [
        _rect_item(82, 22, 100, 30, at=[82, 37]),
        _curve(cell, closed=True, smooth=False, repeat={"cols": 10, "rows": 1, "gap_mm": [2, 0]}),
    ]
    drawn, bad = _drawn(plan, {"柱": rows})
    assert bad == {} and len(dp.realized(plan, drawn)["柱"]) == 2


def test_a_beam_between_two_things_needs_no_arrow_on_it():
    parts = [
        {"name": "源", "box": [10, 40, 20, 12], "role": "color1"},
        {"name": "束", "box": [30, 44, 40, 4], "role": "accent"},
        {"name": "板", "box": [70, 30, 6, 32], "role": "color2"},
    ]
    links = [
        {"from": "源", "to": "束", "meaning": "flow"},
        {"from": "束", "to": "板", "meaning": "flow"},
    ]
    assert dp._drawn_links(_scene(parts, links=links)) == []


def test_a_plan_that_ran_too_long_is_asked_for_once_more(monkeypatch):
    model = Model(monkeypatch)
    real, calls = model.__call__, []

    def call(**kw):
        calls.append(kw["user"])
        if len(calls) == 1:
            return cp.ai_structured.StructuredResult(ok=False, reason="over_budget")
        return real(**kw)

    monkeypatch.setattr(cp, "_CALL", call)
    got = cp.ask_vector_edits(ASK, _canvas())
    assert (
        _flaws(got["drawing"]["found"]) == []
        and dp.BRIEFER in calls[1]
        and dp.BRIEFER not in calls[2]
    )


def test_a_feedback_curve_goes_around_what_is_in_between():
    a, mid, b = [10, 40, 16, 16], [60, 34, 20, 28], [120, 40, 16, 16]
    s, t, bend = dp._bend(b, a, [mid], [0, 0, 160, 100])
    p, q = (
        (r[0] + r[2] * dp._SIDE_AT[v][0], r[1] + r[3] * dp._SIDE_AT[v][1])
        for r, v in ((b, s), (a, t))
    )
    line = dp.scenecurves.flatten(dp.scenecurves.bent(p, q, bend))
    assert not any(dp._inside(z, mid) for z in line)


def test_a_literal_line_width_does_not_clash_with_the_neutral_colour():
    plan = _scene([{"name": "膜", "box": [20, 20, 60, 30], "role": "container"}])
    line = _curve([[20, 20], [50, 50], [80, 20]], strokePt=1.2)
    drawn, bad = _drawn(plan, {"膜": [line]})
    assert bad == {} and drawn["膜"][0]["strokePt"] == 1.2


# ------------------------------------------------------------------ 明暗、堆叠、底板与图例（2026-12-23 参考图）
def _ball(size, role="color2", **rep):
    return {"kind": "shape", "shape": "ellipse", "size_mm": size, "role": role, "repeat": rep}


def test_heaps_on_each_other_fill_the_box_and_keep_their_proportion():
    plan = _scene([{"name": "块", "box": [20, 20, 60, 40], "role": "color2"}])
    low = {**_ball(2, "gray", stack=[12, 12, 3]), "name": "底"}
    drawn, bad = _drawn(plan, {"块": [low, _ball(4, stack=[6, 6, 1], on="底")]})
    a, b = drawn["块"]
    assert bad == {} and b["size_mm"] == pytest.approx(2 * a["size_mm"], rel=1e-3)
    x, y, w, h = dp._extent(drawn["块"])
    assert (
        x >= 19.9
        and y >= 19.9
        and (w == pytest.approx(60, abs=0.1) or h == pytest.approx(40, abs=0.1))
    )
    assert b["at"][1] < a["at"][1] and a["shade"] == "ball"
    # 灰色单元是有颜色的球，不是白的
    assert a["style"]["fill"] == {"ref": "container.line"}


def test_moving_a_heap_keeps_its_units_touching():
    plan = _scene([{"name": "块", "box": [20, 20, 60, 40], "role": "color2"}])
    drawn, _ = _drawn(plan, {"块": [_ball(2, stack=[8, 8, 2])]})
    [got] = dp.drawlayout.refit(drawn["块"], [20, 20, 60, 40], [0, 0, 60, 20])
    assert got["size_mm"] == pytest.approx(drawn["块"][0]["size_mm"] / 2)


def test_close_up_panel_legend_and_broad_arrow():
    raw = {
        "size_mm": [160, 90],
        "blocks": [
            {"name": "左", "box": [5, 5, 50, 50]},
            {"name": "右", "box": [90, 5, 60, 50], "heading": "放大", "zoom_of": "甲"},
        ],
        "parts": [
            {"name": "甲", "block": "左", "box": [10, 15, 40, 30], "role": "color1"},
            {"name": "乙", "block": "右", "box": [95, 20, 50, 30], "role": "color2"},
        ],
        "links": [{"from": "左", "to": "右", "meaning": "flow"}],
        "legend": [{"text": "碳", "role": "color1"}, {"text": "x", "role": "没有"}],
    }
    plan = dp.check_plan(raw, PAGE)
    assert len(plan["legend"]) == 1
    drawn, _ = _drawn(
        plan, {"甲": [_rect_item(10, 15, 40, 30)], "乙": [_rect_item(95, 20, 50, 30)]}
    )
    made = dp.assemble(plan, drawn, _bench())
    items = [it for op in made["ops"] for it in op.get("items", [])]
    names = [it["name"] for it in items]
    assert {"右·zoom", "右·panel", "legend", "legend 1"} <= set(names)
    assert names.index("右·panel") < names.index("乙")  # 底板垫在下面
    assert next(it for it in items if it["name"] == "左→右")["closed"] is True
    assert _flaws(made["found"]) == [] and made["lost"] == []


def test_a_dropped_connection_on_the_plan_is_tried_once_more(monkeypatch):
    model = Model(monkeypatch)
    real, calls = model.__call__, []

    def call(**kw):
        calls.append(kw["user"])
        if len(calls) == 1:
            return cp.ai_structured.StructuredResult(ok=False, reason="transport")
        return real(**kw)

    monkeypatch.setattr(cp, "_CALL", call)
    assert _flaws(cp.ask_vector_edits(ASK, _canvas())["drawing"]["found"]) == []
    assert calls[0] == calls[1]


def test_nodes_and_rods_become_plain_shapes_inside_the_box():
    plan = _scene([{"name": "架", "box": [20, 20, 40, 20], "role": "color2"}])
    ring = {"ring": 6, "at": [0, 0], "r": 6, "size": 3, "role": "gray"}
    net = {"kind": "net", "nodes": [ring, [14, 0, 2, "white"]], "links": [[1, 6, 2], [0, 99]]}
    drawn, bad = _drawn(plan, {"架": [net]})
    items = drawn["架"]
    rods = [it for it in items if it["kind"] == "curve"]
    balls = [it for it in items if it.get("shade") == "ball"]
    assert bad == {} and len(balls) == 7
    assert (
        len(rods) == 2 * 6 + 2
    )  # 环自动首尾相连、单根外深内浅两层；双杆是两根实心的；指不到的不画
    assert items.index(rods[-1]) < items.index(balls[0])  # 球压在杆上
    x, y, w, h = dp._extent(items)
    assert x >= 19.9 and y >= 19.9 and x + w <= 60.1 and y + h <= 40.1
    assert balls[-1]["style"]["fill"] == {"ref": "container.fill"}


def test_near_nodes_are_joined_without_listing_links():
    plan = _scene([{"name": "架", "box": [20, 20, 60, 20], "role": "color2"}])
    nodes = [[x, 0, 2] for x in (0, 5, 10, 30)]
    drawn, _ = _drawn(plan, {"架": [{"kind": "net", "nodes": nodes, "near": 6}]})
    assert sum(it["kind"] == "curve" for it in drawn["架"]) == 2 * 2


def test_border_goes_under_everything_and_a_plus_sign_is_big():
    raw = {
        "size_mm": [100, 60],
        "border": True,
        "parts": [{"name": "甲", "box": [10, 15, 20, 20]}, {"name": "乙", "box": [60, 15, 20, 20]}],
        "notes": [{"text": "+", "at": [45, 25]}],
    }
    plan = dp.check_plan(raw, PAGE)
    drawn, _ = _drawn(
        plan, {"甲": [_rect_item(10, 15, 20, 20)], "乙": [_rect_item(60, 15, 20, 20)]}
    )
    made = dp.assemble(plan, drawn, _bench())
    items = [it for op in made["ops"] for it in op.get("items", [])]
    names = [it["name"] for it in items]
    assert names.index("border") < names.index("甲") and _flaws(made["found"]) == []
    assert next(it for it in items if it.get("text") == "+")["sizePt"] == 14


def test_a_long_title_does_not_reject_every_part():
    long = "Mechanism of coating-assisted polishing of a single crystal, " * 2
    plan = _scene(
        [{"name": "甲", "box": [20, 20, 40, 20]}, {"name": "乙", "box": [70, 20, 20, 20]}]
    )
    plan["title"] = dp._text(long, 80)
    drawn, bad = _drawn(
        plan, {n: [_rect_item(*p)] for n, p in (("甲", (20, 20, 40, 20)), ("乙", (70, 20, 20, 20)))}
    )
    assert bad == {} and set(drawn) == {"甲", "乙"}
    assert dp.assemble(plan, drawn, _bench())["lost"] == []


def test_a_block_that_keeps_dropping_is_drawn_in_halves(monkeypatch):
    plan = _scene([{"name": n, "box": [10 + 25 * k, 20, 20, 20]} for k, n in enumerate("甲乙丙丁")])
    asked = []

    def ask(_system, user, check, *_a, **_k):
        who = [n for n in "甲乙丙丁" if f'"{n}"' in user.split("<draw>")[1]]
        asked.append(len(who))
        if len(who) > 2:
            raise cp.PlanFailure("change_plan_model_failed")
        boxes = {p["name"]: p["box"] for p in plan["parts"]}
        return check({"parts": {n: [_rect_item(*boxes[n])] for n in who}})

    monkeypatch.setattr(cp, "_structured", ask)
    got = cp._draw_parts(plan, list("甲乙丙丁"), "x", None, _bench(), None)
    assert set(got) == set("甲乙丙丁") and asked == [4, 4, 2, 2]


def test_a_stray_key_or_zero_width_does_not_lose_the_item():
    plan = _scene([{"name": "甲", "box": [20, 20, 40, 20]}])
    drawn, bad = _drawn(plan, {"甲": [{**_rect_item(20, 20, 40, 20), "strokePt": 0, "zIndex": 3}]})
    [it] = drawn["甲"]
    assert bad == {} and it["stroke"] is False and "zIndex" not in it


def test_nodes_are_joined_by_name():
    plan = _scene([{"name": "架", "box": [20, 20, 40, 20], "role": "color2"}])
    ring = {"id": "a", "ring": 5, "at": [0, 0], "r": 6, "size": 3}
    net = {
        "nodes": [ring, {"id": "x", "at": [14, 0], "size": 2, "role": "accent"}],
        "links": [["a.1", "x"], ["a.1", "没有"]],
    }
    drawn, bad = _drawn(plan, {"架": [net]})  # 漏写 kind 也认得出来
    assert bad == {} and sum(it["kind"] == "curve" for it in drawn["架"]) == 2 * (5 + 1)


def test_a_missing_or_misnamed_kind_is_read_from_the_rest():
    assert dp._kinded({"kind": "ellipse", "size_mm": 2})["shape"] == "ellipse"
    assert dp._kinded({"size_mm": 2, "repeat": {"pack": 9, "heights": [3]}})["kind"] == "shape"
    assert dp._kinded({"points": [[0, 0], [1, 1]]})["kind"] == "curve"


def test_the_model_is_told_what_the_colours_look_like():
    said = dp.offer_block()
    for word in ("color2（蓝）", "accent（红）", "gray（灰）", "white（白）"):
        assert word in said


def test_big_parts_are_not_spelled_out_when_asking_for_corrections():
    said = dp._shown_drawn(
        ["甲", "乙"], {"甲": [{"kind": "shape"}] * 300, "乙": [{"kind": "shape"}]}
    )
    assert "300" in said["甲"] and said["乙"] == [{"kind": "shape"}]


def test_a_drop_then_a_too_long_plan_gets_a_last_try(monkeypatch):
    model = Model(monkeypatch)
    calls = []

    def call(**kw):
        calls.append(kw["user"])
        if len(calls) <= 2:
            reason = ("transport", "over_budget")[len(calls) - 1]
            return cp.ai_structured.StructuredResult(ok=False, reason=reason, detail="output")
        return model(**kw)

    monkeypatch.setattr(cp, "_CALL", call)
    assert _flaws(cp.ask_vector_edits(ASK, _canvas())["drawing"]["found"]) == []
    assert dp.BRIEFER in calls[2]


@pytest.mark.parametrize(
    "said",
    [
        {"kind": "repeat", "size_mm": 3, "cols": 8, "rows": 3, "gap_mm": [1, 1]},
        {"kind": "repeat", "size_mm": 3, "pack": 8, "heights": [3, 5, 3]},
        {"kind": "repeat", "size_mm": 3, "pack": {"cols": 8, "heights": [3, 5, 3]}},
        {"kind": "repeat", "cols": 8, "rows": 3, "item": {"kind": "shape", "size_mm": 3}},
        {"kind": "ellipse", "repeat": {"stack": {"cols": 6, "rows": 6, "layers": 2}}},
    ],
)
def test_the_layout_words_may_be_written_one_level_up(said):
    plan = _scene([{"name": "堆", "box": [20, 20, 60, 30], "role": "color2"}])
    said = {**said, "at": [50, 35]} if "cols" in said else said
    drawn, bad = _drawn(plan, {"堆": [said]})
    x, y, w, h = dp._extent(drawn["堆"])
    assert bad == {} and w > 25 and h > 9


def test_labels_on_top_of_things_are_moved_to_a_free_place():
    raw = {
        "size_mm": [120, 80],
        "parts": [
            {"name": "上", "box": [30, 20, 60, 10], "label": "Upper layer", "role": "color1"},
            {"name": "中", "box": [30, 31, 60, 10], "label": "Middle layer", "role": "accent"},
            {"name": "下", "box": [30, 42, 60, 10], "label": "Lower layer", "role": "color2"},
        ],
    }
    plan = dp.check_plan(raw, PAGE)
    pack = {"kind": "shape", "size_mm": 3, "repeat": {"pack": 18, "heights": [3]}}
    drawn, _ = _drawn(plan, {n: [pack] for n in "上中下"})
    made = dp.assemble(plan, drawn, _bench())
    assert [f for f in made["found"] if f["kind"] in ("check", "far")] == []


def test_a_long_legend_wraps_inside_the_frame():
    raw = {
        "size_mm": [100, 60],
        "parts": [{"name": "甲", "box": [10, 10, 80, 30]}],
        "legend": [{"text": f"A rather long entry {k}", "role": "color3"} for k in range(6)],
    }
    plan = dp.check_plan(raw, PAGE)
    drawn, _ = _drawn(plan, {"甲": [_rect_item(10, 10, 80, 30)]})
    made = dp.assemble(plan, drawn, _bench())
    items = [it for op in made["ops"] for it in op.get("items", [])]
    frame = next(it for it in items if it["kind"] == "frame")
    pill = next(it for it in items if it["name"] == "legend")
    assert pill["size_mm"][0] <= frame["size_mm"][0] and _flaws(made["found"]) == []


# ------------------------------------------------------------------ 看得懂：叫得出名字、箭头说得出作用、图例对得上
def _staged(**more):
    return {
        "size_mm": [160, 80],
        "blocks": [
            {"name": "一", "box": [5, 5, 60, 60], "heading": "1) Initial"},
            {"name": "二", "box": [90, 5, 60, 60], "heading": "2) Loaded"},
        ],
        "parts": [
            {
                "name": "a1",
                "block": "一",
                "box": [10, 20, 40, 10],
                "what": "Sleeper",
                "role": "gray",
            },
            {
                "name": "b1",
                "block": "一",
                "box": [10, 40, 40, 10],
                "what": "Ballast",
                "role": "color1",
            },
            {"name": "a2", "block": "二", "box": [95, 20, 40, 10], "like": "a1"},
            {
                "name": "b2",
                "block": "二",
                "box": [95, 40, 40, 10],
                "what": "ballast",
                "role": "color1",
            },
        ],
        "links": [{"from": "一", "to": "二", "meaning": "flow"}],
        **more,
    }


def test_everything_gets_a_name_the_first_time_it_appears():
    plan = dp.check_plan(_staged(), PAGE)
    assert [p.get("label") for p in plan["parts"]] == ["Sleeper", "Ballast", None, None]


def test_a_repeated_thing_keeps_its_colour():
    plan = dp.check_plan(_staged(), PAGE)
    assert plan["parts"][2]["role"] == plan["parts"][0]["role"]


def test_words_already_in_a_heading_are_not_said_twice():
    raw = _staged(notes=[{"text": "Initial", "at": [30, 10]}, {"text": "+", "at": [30, 35]}])
    raw["links"][0]["label"] = "Loaded"
    plan = dp.check_plan(raw, PAGE)
    assert [n["text"] for n in plan["notes"]] == ["+"] and "label" not in plan["links"][0]


def _all_drawn(plan):
    raw = {p["name"]: [_rect_item(*p["box"])] for p in plan["parts"] if "like" not in p}
    return dp.check_block({"parts": raw}, plan, list(raw), _bench())[0]


def test_an_unexplained_step_is_pointed_out_and_can_be_named_later():
    plan = dp.check_plan(_staged(), PAGE)
    found = dp.assemble(plan, _all_drawn(plan), _bench())["found"]
    assert [(f["kind"], f["item"]) for f in found] == [("unnamed", "一→二")]
    better = dp.moved_plan(plan, None, None, {"一→二": "Wheel load", "a1": ""})
    assert better["links"][0]["label"] == "Wheel load" and "label" not in better["parts"][0]
    assert dp.unhandled(plan, found, "zh-CN") == []  # 只请模型补，不去打扰用户


def test_the_legend_shows_things_the_way_they_are_drawn():
    legend = [
        {"text": "Tie", "role": "gray"},
        {"text": "Grains", "role": "color1"},
        {"text": "Not there", "role": "color5"},
    ]
    plan = dp.check_plan(_staged(legend=legend), PAGE)
    drawn = _all_drawn(plan)
    drawn["b1"] = dp.check_block(
        {"parts": {"b1": [_ball(3, "color1", pack=10, heights=[2])]}}, plan, ["b1"], _bench()
    )[0]["b1"]
    got = {g["text"]: it.get("shape", "ball") for g, it in dp._swatches(plan, drawn)}
    assert got == {"Tie": "rect", "Grains": "ball"}


def test_only_the_last_resort_skips_thinking(monkeypatch):
    plan = _scene([{"name": "甲", "box": [20, 20, 20, 20]}])
    seen = []

    def ask(_system, _user, check, *_a, think=True, **_k):
        seen.append(think)
        if len(seen) == 1:
            raise cp.PlanFailure("change_plan_too_large")
        return check({"parts": {"甲": [_rect_item(20, 20, 20, 20)]}})

    monkeypatch.setattr(cp, "_structured", ask)
    assert set(cp._draw_parts(plan, ["甲"], "x", None, _bench(), None)) == {"甲"}
    assert seen == [True, False]


def test_a_step_is_shown_by_one_arrow_only():
    raw = _staged()
    raw["links"].append({"from": "b1", "to": "b2", "meaning": "become", "label": "Load"})
    plan = dp.check_plan(raw, PAGE)
    assert [(ln["from"], ln.get("label")) for ln in plan["links"]] == [("一", "Load")]


def test_a_full_page_still_leaves_room_for_the_legend():
    raw = {
        "size_mm": [170, 120],
        "parts": [
            {"name": "甲", "box": [5, 5, 60, 108], "what": "Slab", "role": "color1"},
            {"name": "乙", "box": [90, 5, 60, 108], "what": "Wall", "role": "color2"},
        ],
        "legend": [{"text": "Stone", "role": "color1"}, {"text": "Water", "role": "color2"}],
    }
    plan = dp.check_plan(raw, PAGE)
    made = dp.assemble(plan, _all_drawn(plan), _bench())
    assert [f for f in made["found"] if "page" in f["why"]] == [] and made["lost"] == []


def test_the_switch_is_only_sent_where_it_is_known_to_work():
    from tavotto.engine import ai_structured

    go = {"base_url": "https://opencode.ai/inference/go/anthropic", "wire": "anthropic"}
    known = {**go, "model": "deepseek-v4.1-flash", "think": False}
    assert ai_structured._effort_kwargs(known, None) == {"thinking": "off"}
    for other in (
        {**known, "model": "glm-5"},
        {**known, "base_url": "https://api.anthropic.com"},
        {**known, "think": None},
    ):
        assert ai_structured._effort_kwargs(other, None) == {}


def test_a_wrong_overall_size_does_not_throw_the_figure_away():
    plan = dp.check_plan(_staged(size_mm=[150, 8]), PAGE)
    assert len(plan["parts"]) == 4 and plan["size"][1] >= 50


def test_an_english_figure_does_not_grow_a_chinese_label():
    raw = _staged()
    raw["parts"][0]["what"] = "轨枕"
    plan = dp.check_plan(raw, PAGE)
    assert "label" not in plan["parts"][0] and plan["parts"][1]["label"] == "Ballast"


def test_headings_share_one_size_that_fits_and_numbering_is_not_a_difference():
    raw = _staged()
    raw["blocks"][0]["heading"] = "1 · A heading much longer than its own block"
    plan = dp.check_plan(raw, PAGE)
    assert 7.5 <= dp._heading_pt(plan) < 9.5
    assert dp._same("2 · Cracked slab") == dp._same("Cracked slab")


def test_the_outer_frame_keeps_clear_of_the_panels():
    raw = _staged(border=True, size_mm=[180, 120])
    raw["blocks"][0].update(box=[0, 0, 80, 115], panel=True)
    raw["blocks"][1].update(box=[95, 0, 85, 115], panel=True)
    plan = dp.check_plan(raw, PAGE)
    for b in plan["blocks"]:
        x, y, w, h = dp.panel_box(plan, b)
        assert x >= 2 and y >= 2 and x + w <= plan["size"][0] - 2 and y + h <= plan["size"][1] - 2


def test_two_structures_in_one_part_stay_side_by_side():
    part = {"name": "甲", "box": [10, 10, 40, 12], "role": "gray"}
    left = {"kind": "net", "nodes": [[100, 50, 2], [104, 50, 2]], "links": [[0, 1]]}
    right = {"kind": "net", "nodes": [[112, 50, 2], [116, 50, 2]], "links": [[0, 1]]}
    items = dp._part_items(part, [left, right])
    xs = [it["at"][0] for it in items if it.get("shade") == "ball"]
    assert len(xs) == 4 and xs == sorted(xs) and xs[2] - xs[1] > 1.5 * (xs[1] - xs[0])


def test_a_structure_is_never_stretched_and_its_outline_hugs_it():
    plan = _scene([{"name": "甲", "box": [20, 20, 30, 16]}])
    net = {"kind": "net", "nodes": [{"id": "a", "ring": 6, "at": [5, 5], "r": 3, "size": 1}]}
    drawn = dp.check_block({"parts": {"甲": [net]}}, plan, ["甲"], _bench())[0]["甲"]
    balls = [it["at"] for it in drawn if it.get("shade") == "ball"]
    c = [sum(p[k] for p in balls) / 6 for k in (0, 1)]
    far = [math.dist(p, c) for p in balls]
    assert max(far) - min(far) < 0.01  # 圆环还是圆的
    assert drawn[0]["size_mm"][0] < 20  # 外框贴着结构，不是整个方框


def test_a_block_written_from_its_own_corner_is_put_back():
    raw = _staged()
    raw["blocks"].append({"name": "细", "box": [90, 5, 60, 30], "zoom_of": "a1"})
    raw["blocks"][1]["box"] = [5, 70, 60, 40]
    raw["size_mm"] = [160, 118]
    for p, y in zip(raw["parts"][2:], (85, 97)):
        p["box"] = [10, y, 40, 10]
    raw["parts"].append({"name": "z", "block": "细", "box": [6, 12, 40, 12], "what": "Grain"})
    plan = dp.check_plan(raw, PAGE)
    z = next(p for p in plan["parts"] if p["name"] == "z")
    assert z["box"][0] >= 90 and plan["parts"][0]["box"][0] < 20


def test_two_names_for_one_look_are_not_both_in_the_legend():
    legend = [{"text": "Tie", "role": "gray"}, {"text": "Pad", "role": "gray"}]
    plan = dp.check_plan(_staged(legend=legend), PAGE)
    assert [g["text"] for g, _it in dp._swatches(plan, _all_drawn(plan))] == ["Tie"]


def test_text_is_serif_on_a_blank_page_only():
    plan = dp.check_plan(_staged(), PAGE)
    made = dp.assemble(plan, _all_drawn(plan), _bench())
    texts = [it for it in made["ops"][0]["items"] if it["kind"] == "text"]
    assert texts and {it.get("fontFamily") for it in texts} == {"serif"}


def test_a_heading_stays_close_to_what_it_names():
    raw = _staged()
    raw["blocks"][0]["box"] = raw["blocks"][1]["box"] = [5, 0, 60, 70]
    raw["blocks"][1]["box"] = [90, 0, 60, 70]
    for p in raw["parts"]:
        p["box"] = [p["box"][0], p["box"][1] + 20, *p["box"][2:]]
    plan = dp.check_plan(raw, PAGE)
    tops = [dp._heading_box(plan, b)[1] for b in plan["blocks"]]
    assert tops[0] == tops[1] and min(p["box"][1] for p in plan["parts"]) - tops[0] <= 14.1


def test_a_bent_line_does_not_run_through_a_third_thing():
    a, b = [10, 10, 10, 10], [80, 60, 10, 10]
    assert dp._elbow(a, b, []) is not None
    assert dp._elbow(a, b, [[45, 5, 10, 70]]) is None


def test_a_step_over_a_block_in_between_goes_around_it():
    raw = {
        "size_mm": [170, 60],
        "blocks": [{"name": n, "box": [x, 5, 40, 40]} for n, x in (("一", 5), ("中", 60), ("末", 120))],
        "parts": [
            {"name": n, "block": b, "box": [x, 15, 36, 20], "what": n, "role": "color1"}
            for n, b, x in (("甲", "一", 7), ("乙", "中", 62), ("丙", "末", 122))
        ],
        "links": [{"from": "一", "to": "末", "meaning": "flow", "label": "Release"}],
    }  # fmt: skip
    ln = dp.check_plan(raw, PAGE)["links"][0]
    assert (ln["from"], ln["to"], ln["blocks"], ln["label"]) == ("甲", "丙", False, "Release")
    # 箭头正好落在中间那块的两样东西之间的空当里，也算
    raw["parts"][1]["box"] = [60, 15, 6, 20]
    raw["parts"].append({**raw["parts"][1], "name": "丁", "box": [98, 15, 6, 20]})
    assert not dp.check_plan(raw, PAGE)["links"][0]["blocks"]
    raw["links"][0]["to"] = "中"
    assert dp.check_plan(raw, PAGE)["links"][0]["blocks"]


def test_words_on_an_arc_sit_at_its_top_not_in_the_middle_below():
    a, b = [0, 50, 10, 10], [100, 50, 10, 10]
    for lean in (0.45, -0.45):
        spot = dp._on_arc(a, "e", b, "w", lean, False)
        line = dp.scenecurves.flatten(dp.scenecurves.bent((10, 55), (100, 55), lean))
        ys = [v[1] for v in line]
        y = (min(ys) + max(ys)) / 2 + spot["offset_mm"][1]
        far = min(ys) if min(ys) < 54 else max(ys)
        assert abs(abs(y - far) - 1.0) < 0.2 and spot["attach"] == ("s" if far < 55 else "n")


def test_layers_are_not_turned_upside_down_by_how_a_side_is_worded():
    boxes = {
        "上": [0, 10, 50, 7],
        "线": [0, 20, 50, 2],
        "中": [0, 22, 50, 18],
        "底": [0, 40, 50, 7],
    }
    rules = [
        {"rule": "touch", "parts": ["线", "中"], "side": "n", "gap_mm": 0},  # 想说：线在中的上面
        {"rule": "touch", "parts": ["中", "底"], "side": "s", "gap_mm": 0},
    ]
    now, unmet = dp.drawlayout.solve(boxes, dp.drawlayout.as_placed(rules, boxes))
    assert unmet == [] and sorted(now, key=lambda n: now[n][1]) == ["上", "线", "中", "底"]
    mixed = [{"rule": "touch", "parts": ["上", "底", "中"], "side": "s", "gap_mm": 0}]
    assert dp.drawlayout.as_placed(mixed, boxes) == []


def test_a_part_that_keeps_breaking_off_is_drawn_quickly_instead_of_left_out(monkeypatch):
    plan = _scene([{"name": "甲", "box": [20, 20, 20, 20]}])
    seen = []

    def ask(_system, _user, check, *_a, think=True, **_k):
        seen.append(think)
        if think:
            raise cp.PlanFailure("change_plan_model_failed")
        return check({"parts": {"甲": [_rect_item(20, 20, 20, 20)]}})

    monkeypatch.setattr(cp, "_structured", ask)
    assert set(cp._draw_parts(plan, ["甲"], "x", None, _bench(), None)) == {"甲"}
    assert seen == [True, True, False]


def test_a_name_that_could_belong_to_the_shell_points_at_the_core():
    raw = {
        "size_mm": [120, 60],
        "parts": [
            {"name": "壳", "box": [20, 20, 70, 14], "what": "Shell", "label": "Shell", "role": "color2"},
            {"name": "芯", "box": [22, 25, 66, 4], "what": "Core", "label": "Core", "role": "color1"},
        ],
    }  # fmt: skip
    plan = dp.check_plan(raw, PAGE)
    made = dp.assemble(plan, _all_drawn(plan), _bench())
    names = {it["name"] for it in made["ops"][0]["items"]}
    core = next(it for it in made["ops"][0]["items"] if it["name"] == "芯·label")
    inside = core["at"].get("offset_mm", [0, 0])[1]
    assert "芯·label·lead" in names or abs(inside) < 2


def test_there_and_back_inside_one_shell_run_side_by_side():
    raw = {
        "size_mm": [170, 80],
        "parts": [
            {"name": "壳", "box": [10, 20, 150, 30]},
            {"name": "热端", "box": [14, 22, 40, 26]},
            {"name": "冷端", "box": [110, 22, 40, 26]},
        ],
        "links": [
            {"from": "热端", "to": "冷端", "meaning": "flow", "label": "Vapor"},
            {"from": "冷端", "to": "热端", "meaning": "flow", "label": "Liquid", "route": "curve"},
        ],
    }
    plan = dp.check_plan(raw, PAGE)
    made = dp.assemble(plan, _all_drawn(plan), _bench())
    runs = [it for it in made["ops"][0]["items"] if "→" in it["name"] and it["kind"] != "text"]
    assert [it["kind"] for it in runs] == ["arrow", "arrow"]
    assert runs[1]["from"]["offset_mm"][1] == runs[1]["to"]["offset_mm"][1] > 5
    raw["parts"].pop(0)  # 不在同一个外壳里：照它说的画弯的
    plan = dp.check_plan(raw, PAGE)
    made = dp.assemble(plan, _all_drawn(plan), _bench())
    assert "connector" in {it["kind"] for it in made["ops"][0]["items"]}


def test_loose_random_grains_are_closed_up_but_regular_arrays_are_not():
    def rep(**k):
        it = {"kind": "shape", "size_mm": [4.0, 4.0]}
        it["repeat"] = {"cols": 8, "rows": 3, "gap_mm": [1.2, 1.6], "stagger": True, **k}
        dp._snug(it)
        return it["repeat"]

    got = rep(jitter_mm=0.4)
    assert got["cols"] > 8 and got["rows"] > 3 and got["gap_mm"][0] < 0.1
    assert 0.9 < (got["cols"] * 4.08) / (8 * 4 + 7 * 1.2) < 1.1  # 占的范围不变
    assert rep()["cols"] == 8 and rep(jitter_mm=0.4, gap_mm=[6, 6])["cols"] == 8


def test_a_bed_said_to_have_many_grains_is_filled_but_a_few_stay_as_counted():
    def drawn(count):
        plan = _scene([{"name": "床", "box": [20, 20, 40, 14], "count": count}])
        it = {"kind": "shape", "shape": "polygon", "sides": 5, "at": [40, 27]}
        it["size_mm"] = [4.0, 4.0]
        it["repeat"] = {"cols": 8, "rows": 2, "gap_mm": 1.5, "stagger": True, "jitter_mm": 0.3}
        full, _bad = dp.check_block({"parts": {"床": [it]}}, plan, ["床"], _bench())
        found = dp.problems(plan, full, [], {"changed": [], "objects": []})
        return full["床"][0]["repeat"]["cols"], [f for f in found if f["kind"] == "count"]

    assert drawn(16)[0] > 8 and drawn(16)[1] == []
    assert drawn(6)[0] == 8


def test_a_downward_step_arrow_stops_above_the_next_heading():
    raw = {
        "size_mm": [80, 110],
        "blocks": [
            {"name": "A", "box": [0, 0, 60, 45], "heading": "One"},
            {"name": "B", "box": [0, 62, 60, 45], "heading": "Two"},
        ],
        "parts": [
            {"name": "甲", "block": "A", "box": [5, 12, 50, 28]},
            {"name": "乙", "block": "B", "box": [5, 74, 50, 28]},
        ],
        "links": [{"from": "A", "to": "B", "meaning": "flow", "label": "Cool"}],
    }
    plan = dp.check_plan(raw, PAGE)
    ln = next(v for v in plan["links"] if v["blocks"])
    p, q = dp._block_arrow(*dp._facing(plan, dp._step_boxes(plan), ln))
    head = dp._heading_box(plan, plan["blocks"][1])
    assert p[1] < q[1] <= head[1]


def test_names_and_steps_are_grouped_without_changing_the_picture(monkeypatch):
    plan = _plan()
    drawn, _ = _drawn(plan)
    _, res = _made(plan, drawn)
    monkeypatch.setattr(dp, "_grouped", lambda plan, full, frame, kept, res, bench: (kept, res))
    _, flat = _made(plan, drawn)

    def look(objs):
        keep = ("type", "x", "y", "w", "h", "text", "align", "fill", "color")
        return sorted(
            repr([round(v, 2) if isinstance(v := o.get(k), float) else v for k in keep])
            for o in objs
        )

    assert look(res["objects"]) == look(flat["objects"])
    said = {p["label"]: p["name"] for p in plan["parts"] if "label" in p}
    inner = [
        (o["text"], list((o.get("groupNames") or {}).values())[-1])
        for o in res["objects"]
        if o["type"] == "text" and o["text"] in said
    ]
    assert inner and any(said[text] == group for text, group in inner)


def test_a_curved_link_would_rather_cross_a_part_than_leave_the_picture():
    # 真模型试画：从放大图到右上角的弧线整个绕到下面的图例上
    a, b = [69.0, 73.4, 46.0, 15.3], [137.0, 34.3, 36.0, 13.8]
    area = [5.0, 5.0, 170.0, 87.0]
    others = [[135.0, 48.1, 40.0, 4.3], [66.0, 72.4, 52.0, 17.3], [139.0, 36.9, 32.0, 9.5]]
    s, t, lean = dp._bend(a, b, others, area)
    at = {"n": (0.5, 0), "s": (0.5, 1), "w": (0, 0.5), "e": (1, 0.5)}
    p, q = ([r[0] + r[2] * at[k][0], r[1] + r[3] * at[k][1]] for r, k in ((a, s), (b, t)))
    line = dp.scenecurves.flatten(dp.scenecurves.bent(p, q, lean))
    assert max(v[1] for v in line) < 92.5 and max(v[0] for v in line) < 175.5


def test_a_link_leaves_a_bundle_of_lines_from_the_bundle_not_its_first_line():
    lines = [
        {"kind": "curve", "name": "束", "points": [[20, 0], [20, 10]]},
        {"kind": "curve", "name": "束二", "points": [[0, 0], [40, 10]]},
    ]
    assert dp._port(lines, "e") == [20.0, 0.0]
    assert dp._port(lines, "w") == [-20.0, 0.0]


def _batch(*items):
    frame = {"kind": "frame", "name": "图", "title": "图", "at_mm": [5, 5], "size_mm": [170, 110]}
    at = {"anchor": {"item": {"name": "图", "point": "nw"}}, "offset_mm": [30, 30]}
    return {"op": "add", "items": [frame, *({"at": at, **it} for it in items)]}


def _free(name, points, **more):
    return {"kind": "curve", "name": name, "points": points, "smooth": False, **more}


def test_straight_lines_and_boxes_written_as_curves_land_as_native_objects():
    op = _batch(
        _free("线", [[0, 0], [20, 0]]),
        _free(
            "块", [[0, 0], [9, 0], [9, 4], [0, 4]], closed=True, fill="#DCE3E8", stroke="#8193A1"
        ),
        _free("折线", [[0, 0], [5, 3], [9, 0]]),
    )
    got = vp.validate_ops({"ops": [op]}, _canvas())
    assert not got["unhandled"]
    objs = ve.propose_memory(_canvas(), got["ops"], context={"instruction": ""})["objects"]
    kinds = {n: o for o in objs for n in ("线", "块", "折线") if o["name"].endswith(f"· {n}")}
    assert (kinds["线"]["type"], kinds["线"].get("headEnd", "none")) == ("arrow", "none")
    assert (kinds["线"]["w"], kinds["线"]["h"]) == (20, 0)
    assert (kinds["块"]["shape"], kinds["块"]["color"]) == ("rect", "#8193A1")
    assert kinds["折线"]["type"] == "path"


def test_one_bad_piece_does_not_cost_the_whole_figure():
    good = [_free(f"好{i}", [[0, i], [5, 3 + i], [9, i]]) for i in range(4)]
    bad = _free("坏", [[0, 0], [5, 3], [9, 0]], wobble=1)
    name = {"kind": "text", "name": "坏名", "text": "x"}
    name["at"] = {"anchor": {"item": {"name": "坏", "point": "n"}}}
    op = _batch(*good, bad, name)
    assert not vp.validate_ops({"ops": [op]}, _canvas())["ops"]
    got = vp.validate_ops({"ops": [op]}, _canvas(), partial=True)
    assert [it["name"] for it in got["ops"][0]["items"]] == ["图", "好0", "好1", "好2", "好3"]
    assert got["unhandled"] == [{"reason": "有 2 处没有画上：坏、坏名"}]
    # 大半都不对：不是个别零件，照旧整批不收
    worse = _batch(good[0], *({**bad, "name": f"坏{i}"} for i in range(4)))
    assert not vp.validate_ops({"ops": [worse]}, _canvas(), partial=True)["ops"]
