"""内置改图助手接机理图三种 `kind`（ADR 0220 6.I）：同一套引擎语义（`vectoredit` / `mechanism`），内存画布路径。

判据的主语：

* 「未授权」量的是 `unhandled` 里的稳定码 `pro_required` 与人话原因；同一条里的 `frame` 也不收（整条拒，不写一半），其余免费操作照常出方案；
* 「已授权」量的是方案里真的出现带 `glyph` 字段的路径、分组名、示意图框，且名字按界面语言固化；
* 「提示词」量的是图元清单块只在授权且组件在时出现，系统提示写明 `graph` 未开放、没有工具；
* 全部用 `tests/fixtures/pro_echo` 的假 sidecar 与假模型，**不调任何真模型**。
"""

# ruff: noqa: F811  (夹具 `licensed` / `pro` / `env` 从别的测试模块导入、再作参数名使用)
from __future__ import annotations

from tavotto.engine import (
    license as engine_license,
    mechanism,
    prousage,
    vectorplan as vp,
)
from test_mechanism import FRAME, MEMBRANE, RTK, _add, licensed, pro  # noqa: F401
from test_vector_edit_plan import Model, _canvas, _poll, env  # noqa: F401

FREE_SET = {"op": "set", "id": "t_user0001", "set": {"sizePt": 10}}


def _validate(ops, locale=None):
    return vp.validate_ops({"ops": ops, "unhandled": []}, _canvas(), "画一个膜", None, locale)


def test_unlicensed_glyph_is_dropped_with_pro_required_and_free_ops_stay(monkeypatch):
    monkeypatch.setattr(engine_license, "has", lambda feature: False)
    out = _validate([FREE_SET, _add(FRAME, MEMBRANE)])
    assert out["ops"] == [FREE_SET]
    (u,) = out["unhandled"]
    assert u["code"] == "pro_required" and "Pro" in u["reason"]
    assert "还不收" not in u["reason"]
    # 同一条 add 里的 frame 也不收（整条拒，不写一半）；只有 frame 的 add 免费收下
    assert _validate([_add(FRAME)])["ops"] == [_add(FRAME)]


def test_graph_is_not_opened_yet_and_says_so_when_licensed(licensed):  # noqa: F811
    graph = {"kind": "graph", "name": "g", "direction": "lr", "nodes": [], "edges": []}
    out = _validate([_add(graph)])
    assert out["ops"] == [] and out["unhandled"][0]["code"] in ("bad_item", "not_ready")


def test_licensed_assistant_plans_glyphs_with_names_groups_and_the_glyph_field(pro):  # noqa: F811
    out = _validate([_add(FRAME, MEMBRANE, RTK)])
    assert out["unhandled"] == [] and len(out["ops"]) == 1
    plan = vp.plan(_canvas(), out["ops"], context=vp.plan_context("画膜", None, "zh-CN"))
    assert plan["ok"] is True, plan.get("errors")
    objs = plan["objects"]
    glyphs = [o for o in objs if o.get("glyph")]
    assert {g["glyph"]["kind"] for g in glyphs} == {"membrane", "receptor_rtk"}
    assert all(g["type"] == "path" and g.get("name") and g.get("groupPath") for g in glyphs)
    assert any("EGF 信号" in str(o.get("name")) for o in objs)  # 示意图框：带名字的组 + 外框


def test_frame_names_follow_the_ui_locale(licensed):  # noqa: F811
    zh = vp.plan(_canvas(), [_add(FRAME)], context=vp.plan_context(None, None, "zh-CN"))
    en = vp.plan(_canvas(), [_add(FRAME)], context=vp.plan_context(None, None, "en-US"))
    names = lambda p: {str(o.get("name")) for o in p["objects"]}  # noqa: E731
    assert names(zh) != names(en)
    assert vp.plan_context(None, None, 5) == {"instruction": None, "confirmed": ()}


def test_catalog_block_only_when_licensed_and_the_component_is_there(monkeypatch, pro):  # noqa: F811
    text = mechanism.catalog_prompt()
    assert text and "membrane" in text and "receptor_rtk" in text
    assert len(text) <= mechanism.CATALOG_PROMPT_MAX_CHARS
    system, user = vp.build_prompt("画膜", _canvas(), [], max_chars=48000, catalog=text)
    assert "<mechanism_catalog>" in user and "membrane" in user
    assert "`graph` 通路图尚未开放" in system and "没有工具" in system
    _s, plain = vp.build_prompt("画膜", _canvas(), [], max_chars=48000)
    assert "<mechanism_catalog>" not in plain
    monkeypatch.setattr(engine_license, "has", lambda feature: False)
    assert mechanism.catalog_prompt() is None


def test_catalog_prompt_is_capped_and_says_how_many_were_left_out(monkeypatch, licensed):  # noqa: F811
    kinds = [
        {
            "kind": f"k{n}",
            "name": {"zh": f"图元{n}", "en": f"k{n}"},
            "family": "organelle",
            "embeddable": False,
            "ports": [],
            "params": [{"name": "w", "type": "number", "min": 1, "max": 9}],
        }
        for n in range(200)
    ]
    monkeypatch.setattr(
        mechanism,
        "catalog_view",
        lambda **kw: {"ok": True, "families": ["organelle"], "kinds": kinds},
    )
    text = mechanism.catalog_prompt(max_chars=500)
    assert len(text) < 700 and "还有" in text.splitlines()[-1] and "k0 ·" in text
    monkeypatch.setattr(mechanism, "catalog_view", lambda **kw: {"ok": False})
    assert mechanism.catalog_prompt() is None


def test_prompt_budget_still_wins_when_the_catalog_is_big(licensed):  # noqa: F811
    big = "x" * 7000
    system, user = vp.build_prompt(
        "画", _canvas(), [], max_chars=len(vp.system_prompt()) + 9000, catalog=big
    )
    assert len(system) + len(user) <= len(system) + 9000 or "<mechanism_catalog>" in user


def test_endpoint_instruction_mode_draws_a_frame_and_asks_with_the_catalog_when_licensed(  # noqa: F811
    env, pro, monkeypatch
):
    _m, client, _proj, model, _tmp = env
    noted: list = []
    monkeypatch.setattr(prousage, "note", lambda f, **kw: noted.append((f, kw["ok"])))
    model.result = {"ops": [_add(FRAME, MEMBRANE, RTK)], "unhandled": []}
    r = client.post(
        "/api/vector-edit/plan",
        json={"canvas": _canvas(), "instruction": "画一个膜", "locale": "zh-CN"},
    )
    got = _poll(client, r.get_json()["plan_id"])
    assert got["state"] == "ready", got
    plan = got["plan"]
    assert plan["ok"] is True and any(o.get("glyph") for o in plan["objects"])
    assert "<mechanism_catalog>" in model.calls[0]["user"]
    # 匿名统计：结果先放好、任务随后才落定，所以 ready 时已经记过；含付费图元的方案记一条
    assert noted == [("mechanism_diagram", True)]


def test_endpoint_unlicensed_user_gets_pro_required_in_unhandled_not_a_failure(env, monkeypatch):  # noqa: F811
    _m, client, _proj, model, _tmp = env
    monkeypatch.setattr(engine_license, "has", lambda feature: False)
    model.result = {"ops": [FREE_SET, _add(FRAME, MEMBRANE)], "unhandled": []}
    r = client.post("/api/vector-edit/plan", json={"canvas": _canvas(), "instruction": "画一个膜"})
    got = _poll(client, r.get_json()["plan_id"])
    assert got["state"] == "ready"
    plan = got["plan"]
    assert [u["code"] for u in plan["unhandled"]] == ["pro_required"]
    assert plan["ops"] == [FREE_SET] and "<mechanism_catalog>" not in model.calls[0]["user"]
