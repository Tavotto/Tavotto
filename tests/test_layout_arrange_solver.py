"""多图排版助手第 3 期（ADR 0235）：意图 → 求解器的输入（档 1 骨架 / 档 2 原样带）与回包里的 `intent` / `grid.spans`。

不拉起真组件：求解器用注入的 `solver`，组件协议版本用 `pro_api` 给定。判据是**发给求解器的 payload**（第一轮）与 `plan()` 的回包。
"""

from __future__ import annotations

import pytest

from tavotto.engine import layoutintent as li, license as engine_license, prohost, quicklayout

PAGE = {"w": 150, "h": 200, "margin": 2}
SIZE = [72.5, 50.0]
AX = [0.2, 0.15, 0.75, 0.7]
INK = (0.5 / 72.5, 5.0 / 50, 1 - 0.5 / 72.5, 1 - 0.5 / 50)


def _manifest():
    return {
        "size_mm": list(SIZE),
        "elements": [
            {"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1], "ink_bbox": list(INK)},
            {
                "gid": "axes_0",
                "role": "axes",
                "bbox": list(AX),
                "editable": [{"prop": "aspect", "value": "auto"}],
            },
        ],
    }


def _panels(n=2, boxes=None):
    out = []
    for i in range(n):
        box = (boxes or {}).get(i, [0.0, i * 55.0, *SIZE])
        out.append(
            quicklayout.Panel(
                key=f"k{i + 1}",
                rel_id=f"k{i + 1}.pdf",
                base=[],
                box=list(box),
                render=lambda _p: {"manifest": _manifest()},
            )
        )
    return out


@pytest.fixture(autouse=True)
def licensed(monkeypatch):
    monkeypatch.setattr(engine_license, "has", lambda _f: True)


def _run(panels, intent, *, pro_api, solver, **kw):
    return quicklayout.plan(
        panels,
        [],
        page=PAGE,
        target="double",
        gap_mm=3.0,
        profile={"severity": {}},
        label_pt=9.0,
        fix_spec=False,
        canvas="keep",
        solver=solver,
        intent=intent,
        pro_api=pro_api,
        **kw,
    )


def _ok_solver(seen, *, intent=None, spans=None):
    def solver(payload):
        seen.append(payload)
        a, b = payload["panels"][0]["ref"], payload["panels"][1]["ref"]
        res = {
            "ops": [
                {"op": "panel.place", "ref": a, "x": 1.5, "y": 1.5, "w": SIZE[0], "h": SIZE[1]},
                {"op": "panel.place", "ref": b, "x": 76.0, "y": 1.5, "w": SIZE[0], "h": SIZE[1]},
                {"op": "label.place", "ref": a, "x": 2, "y": 2},
                {"op": "label.place", "ref": b, "x": 76.5, "y": 2},
            ],
            "grid": {
                "rows": 1,
                "cols": 2,
                "cells": {a: [0, 0], b: [0, 1]},
                "col_ratios": [1, 1],
                "row_ratios": [1],
                **({"spans": spans} if spans else {}),
            },
        }
        if intent is not None:
            res["intent"] = intent
        return res

    return solver


def _bare(info):
    """意图的处置去掉 `layout`（版面事实另有用例核）。"""
    return {k: v for k, v in info.items() if k != "layout"}


# ------------------------------------------------------------------ 档 1：目标骨架


def test_tier1_orders_and_groups_into_rows():
    sizes = {f"p{i}": (60.0, 40.0) for i in range(1, 7)}
    t = li.tier1(
        {
            "order": ["p3", "p1", "p2", "p6", "p5", "p4"],
            "compare": [["p1", "p6"]],
            "emphasis": None,
        },
        [f"p{i}" for i in range(1, 7)],
        sizes,
        150.0,
    )
    seq = t["order"]
    assert t["columns"] == 3 and sorted(seq) == sorted(sizes)
    rows = {r: seq.index(r) // 3 for r in seq}
    assert rows["p1"] == rows["p6"]  # 比较的两张落在同一行
    assert t["boxes"][seq[0]][:2] == [0.0, 0.0] and t["boxes"][seq[3]][1] == 40.0
    assert t["dropped"] == []


def test_tier1_drops_what_it_cannot_do_and_says_so():
    sizes = {f"p{i}": (60.0, 40.0) for i in range(1, 5)}
    scope = list(sizes)
    emph = li.tier1({"emphasis": "p2"}, scope, sizes, 150.0)
    assert emph["dropped"] == ["emphasis"]  # 主图跨格档 1 做不到
    big = li.tier1(
        {"compare": [["p1", "p2", "p3", "p4", "p5"]]},
        scope + ["p5"],
        {**sizes, "p5": (60, 40)},
        150.0,
    )
    assert "compare" in big["dropped"]  # 一行放不下的比较组放弃分组，仍按原顺序排


def test_sidecar_fields_pass_intent_through_and_span_needs_three_figures():
    intent = {"order": ["p2", "p1", "p3"], "compare": [["p1", "p2"]], "emphasis": "p3"}
    assert li.sidecar_fields(intent, 3) == {
        "order": ["p2", "p1", "p3"],
        "groups": [["p1", "p2"]],
        "span": {"ref": "p3", "rows": 1, "cols": 2},
    }
    assert "span" not in li.sidecar_fields({**intent, "emphasis": "p2"}, 2)
    assert li.sidecar_fields({"emphasis": "p1"}, 8)["span"] == {"ref": "p1", "rows": 2, "cols": 2}
    assert li.sidecar_fields(None, 3) == {}


# ------------------------------------------------------------------ plan：两档与回包


def test_api1_component_never_sees_the_new_fields_and_gets_a_skeleton():
    seen: list = []
    intent = {"order": ["k2", "k1"], "compare": [], "emphasis": None}
    out = _run(_panels(), intent, pro_api=1, solver=_ok_solver(seen))
    payload = seen[0]
    assert not {"order", "groups", "span"} & set(payload)
    # 骨架：k2 排第一（左），k1 第二（右）——求解器按位置认行列就会照这个顺序
    box = {p["ref"]: p["box"] for p in payload["panels"]}
    assert box["p2"][0] < box["p1"][0] and payload["arrange"]["columns"] == 2
    assert _bare(out["intent"]) == {"applied": True, "tier": 1}


def test_api2_component_gets_order_groups_span_in_its_own_refs():
    seen: list = []
    intent = {"order": ["k2", "k1"], "compare": [["k1", "k2"]], "emphasis": None}
    out = _run(
        _panels(),
        intent,
        pro_api=2,
        solver=_ok_solver(seen, intent={"applied": True}),
    )
    payload = seen[0]
    assert payload["order"] == ["p2", "p1"] and payload["groups"] == [["p1", "p2"]]
    assert "span" not in payload  # 没有主图
    assert _bare(out["intent"]) == {"applied": True, "tier": 2}
    # 位置没有被动过：档 2 不改骨架
    assert [p["box"][1] for p in payload["panels"]] == [0.0, 55.0]


def test_component_declining_the_intent_is_reported_with_its_reason():
    out = _run(
        _panels(),
        {"order": ["k1", "k2"], "compare": [], "emphasis": None},
        pro_api=2,
        solver=_ok_solver([], intent={"applied": False, "reason": "group_not_aligned"}),
    )
    assert _bare(out["intent"]) == {"applied": False, "tier": 2, "reason": "group_not_aligned"}
    assert out["intent"]["layout"] == {"rows": 1, "cols": 2}  # 没排成也照实说排成的样子
    assert li.reason_class("group_not_aligned") == "group" and li.reason_class("no_fit") == "span"


def test_api2_component_that_does_not_answer_intent_counts_as_outdated():
    out = _run(_panels(), {"order": ["k1", "k2"]}, pro_api=2, solver=_ok_solver([]))
    assert out["intent"]["applied"] is False and out["intent"]["reason"] == "pro_outdated"


def test_bad_intent_is_ignored_whole_and_the_plan_still_runs():
    seen: list = []
    out = _run(_panels(), {"order": ["k1", "nope"]}, pro_api=2, solver=_ok_solver(seen))
    assert not {"order", "groups", "span"} & set(seen[0])
    assert out["ok"] and out["intent"]["applied"] is False and out["intent"]["tier"] == 0


def test_no_intent_means_no_intent_key_and_byte_identical_payload():
    seen: list = []
    out = _run(_panels(), None, pro_api=2, solver=_ok_solver(seen))
    assert "intent" not in out and not {"order", "groups", "span"} & set(seen[0])


def test_grid_spans_come_back_in_object_ids_and_bad_ones_drop_the_grid():
    good = quicklayout._grid_out(
        {
            "rows": 2,
            "cols": 2,
            "cells": {"p1": [0, 0], "p2": [1, 0]},
            "col_ratios": [1, 1],
            "row_ratios": [1, 1],
            "spans": {"p1": [1, 2]},
        },
        {"p1": "k1", "p2": "k2"},
    )
    assert good["spans"] == {"k1": [1, 2]}
    bad = quicklayout._grid_out(
        {
            "rows": 1,
            "cols": 2,
            "cells": {"p1": [0, 0]},
            "col_ratios": [1, 1],
            "row_ratios": [1],
            "spans": {"p1": [3, 1]},
        },
        {"p1": "k1"},
    )
    assert bad is None


# ------------------------------------------------------------------ 宿主：协议版本


def test_host_records_the_component_pro_api(monkeypatch, tmp_path):
    from pathlib import Path

    echo = Path(__file__).parent / "fixtures" / "pro_echo"
    monkeypatch.delenv(engine_license.ENV_HARD_OFF, raising=False)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(engine_license.ENV_ENDPOINT, "http://127.0.0.1:9")
    monkeypatch.setenv("TAVOTTO_DIAG_DEV_LOOPBACK", "1")
    monkeypatch.setenv(prohost.ENV_PRO_DIR, str(echo))
    monkeypatch.setattr(prohost, "_crashes", 0)
    try:
        for api in ("1", "2"):
            prohost.shutdown()
            monkeypatch.setenv("PRO_ECHO_API", api)
            assert prohost.pro_api("quick-layout") == int(api)
        prohost.shutdown()
        monkeypatch.setenv("PRO_ECHO_API", "3")  # 宿主不认的版本照旧拒绝
        with pytest.raises(prohost.ProUnavailable) as exc:
            prohost.pro_api("quick-layout")
        assert exc.value.code == "unsupported"
    finally:
        prohost.shutdown()
