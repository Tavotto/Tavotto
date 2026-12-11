"""多图排版助手后端（ADR 0235 第 1 期）：画布级的输入核对、模型输出的校验、不写盘的方案端点。

判据的主语：

* 「只算不写」量的是跑前后项目目录里每个文件的字节与数据目录里有没有新文件；
* 「不外发」量的是**假模型实际收到的 system / user 文本**里有没有种进画布的哨兵（文字对象的内容、面板的名字 / 脚本），不是函数返回值；
* 「扇出上限」量的是回包 `edits` 的条数与 `over_limit`；上限常量的唯一出处是 `layoutarrange.MAX_FAN_OUT`；
* 「会话认证」量的是不带凭据的请求第一个响应就是 401。
"""

from __future__ import annotations

import hashlib
import json
import time

import pytest

from tavotto.engine import (
    ai_structured,
    atomicio,
    changeplan as cp,
    layoutarrange as la,
    layoutdigest as ld,
    vectorplan as vp,
)
from test_layoutannotate import _doc
from test_vectoredit import MINE


def _panel(i, x, y, w=80.0, h=60.0, **extra):
    return {
        "id": f"o_panel{i:03d}",
        "type": "panel",
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "fileId": f"fig{i}.py",
        "fileKind": "pdf",
        "overrides": [],
        **extra,
    }


def _canvas(n=3, extra=()):
    objs = [_panel(i, 10 + (i - 1) % 2 * 90, 10 + (i - 1) // 2 * 70) for i in range(1, n + 1)]
    return {
        "id": "c_main0001",
        "page": {"w": 200, "h": 220, "margin": 8},
        "objects": [*objs, *extra],
    }


def _ids(canvas):
    return [o["id"] for o in canvas["objects"] if o["type"] == "panel"]


def _tree(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


# ------------------------------------------------------------------ 输入核对


def test_check_canvas_keeps_only_panels_and_only_allowed_keys():
    secret = {"id": "t1", "type": "text", "x": 0, "y": 0, "w": 5, "h": 5, "text": "SECRET-TEXT"}
    named = _panel(
        1, 10, 10, name="SECRET-NAME", script="SECRET.py", groupNames={"g": "SECRET-GROUP"}
    )
    canvas = {"id": "c", "page": {"w": 200, "h": 100, "bg": "#fff"}, "objects": [named, secret]}
    got = la.check_canvas(canvas)
    assert [o["id"] for o in got["objects"]] == [named["id"]]
    blob = json.dumps(got, ensure_ascii=False)
    for s in ("SECRET-TEXT", "SECRET-NAME", "SECRET.py", "SECRET-GROUP", "#fff"):
        assert s not in blob, s


def test_check_scope_needs_two_known_figures_and_dedupes():
    canvas = _canvas(3, extra=[_panel(9, 0, 0, hidden=True)])
    ids = _ids(canvas)
    assert la.check_scope([ids[0], ids[1], ids[1]], canvas) == ids[:2]
    for bad in ([], [ids[0]], [ids[0], "nope"], [ids[0], "o_panel009"], "x", [1, 2], None):
        with pytest.raises(la.ArrangeInputError):
            la.check_scope(bad, canvas)


def test_refs_number_the_non_hidden_panels_in_canvas_order():
    """短号的主语：桌面端点与插件（`layoutannotate._figure_panels`）按同一套编号，隐藏的图不占号。"""
    from tavotto.engine import layoutannotate

    canvas = _canvas(3)
    canvas["objects"].insert(1, _panel(9, 0, 0, hidden=True))
    refs = ld.refs_of(canvas)
    assert list(refs) == ["P1", "P2", "P3"]
    assert refs == {
        f"P{i}": o["id"] for i, o in enumerate(layoutannotate._figure_panels(canvas), start=1)
    }
    assert "o_panel009" not in refs.values()


# ------------------------------------------------------------------ 摘要（几何层）


def test_digest_geometry_and_page_facts():
    canvas = _canvas(4)
    scope = _ids(canvas)[:3]
    d = ld.build(
        canvas,
        scope=scope,
        standard={
            "name": "J",
            "chosen": True,
            "rules": {"single_column_width_mm": 85, "double_column_width_mm": 180},
        },
    )
    assert d["page"]["w_mm"] == 200 and d["page"]["margin_mm"] == 8
    assert d["page"]["column_mm"] == {"single": 85.0, "double": 180.0}
    assert d["page"]["gap_mm"] == 10.0  # 横向 90-80、纵向 70-60
    assert [f["ref"] for f in d["figures"]] == ["P1", "P2", "P3", "P4"]
    assert [f["in_scope"] for f in d["figures"]] == [True, True, True, False]
    assert d["figures"][0]["file"] == "fig1.py" and d["figures"][0]["box_mm"] == [
        10.0,
        10.0,
        80.0,
        60.0,
    ]


def test_digest_marks_raster_and_frozen_and_validates_the_grid():
    canvas = _canvas(2)
    canvas["objects"][0]["fileKind"] = "raster"
    canvas["objects"][1]["figureSnapshot"] = {"x": 1}
    a, b = _ids(canvas)
    d = ld.build(canvas, scope=[a, b], grid={"rows": 1, "cols": 2, "cells": {a: [0, 0], b: [0, 1]}})
    assert d["figures"][0]["raster"] is True and d["figures"][1]["frozen"] is True
    assert d["grid"] == {"rows": 1, "cols": 2} and d["figures"][1]["cell"] == [0, 1]
    # 引用画布上没有的图 / 形状不对的网格记忆 = 当没有
    for bad in ({"rows": 1, "cols": 2, "cells": {"ghost": [0, 0]}}, {"rows": 0}, "x", None):
        assert "grid" not in ld.build(canvas, scope=[a, b], grid=bad)


# ------------------------------------------------------------------ 模型输出的校验

REFS = {"P1": "o_panel001", "P2": "o_panel002", "P3": "o_panel003"}


def test_validate_drops_out_of_scope_and_duplicate_edits_and_caps_the_fan_out():
    many = {f"P{i}": f"o_panel{i:03d}" for i in range(1, 13)}
    raw = {
        "intent": "edit",
        "edits": [{"ref": f"P{i}", "instruction": f"把图例放右上 {i}"} for i in range(1, 13)]
        + [{"ref": "P1", "instruction": "重复"}, {"ref": "P99", "instruction": "范围外"}],
    }
    out = la.validate(raw, many)
    assert len(out["edits"]) == la.MAX_FAN_OUT == 8
    assert out["over_limit"] == 12 - 8
    assert [e["ref"] for e in out["edits"]] == [f"P{i}" for i in range(1, 9)]
    assert out["edits"][0]["panel_id"] == "o_panel001"
    out2 = la.validate(
        {"edits": [{"ref": "P1", "instruction": "x"}, {"ref": "P9", "instruction": "y"}]}, REFS
    )
    assert [e["ref"] for e in out2["edits"]] == ["P1"] and out2["over_limit"] == 0


def test_validate_todos_figure_items_need_a_ref_and_an_instruction():
    raw = {
        "intent": "question",
        "reply": "建议如下",
        "todos": [
            {"label": "统一 y 轴", "kind": "layout"},
            {"label": "放大字号", "kind": "figure", "ref": "P2", "instruction": "字号放大"},
            {"label": "没有图", "kind": "figure", "instruction": "x"},
            {"label": "范围外", "kind": "figure", "ref": "P9", "instruction": "x"},
            {"label": "没有话", "kind": "figure", "ref": "P1"},
            {"label": "未知类", "kind": "script"},
            {"label": "", "kind": "layout"},
        ],
    }
    out = la.validate(raw, REFS)
    assert [t["label"] for t in out["todos"]] == ["统一 y 轴", "放大字号"]
    assert out["todos"][1]["panel_id"] == "o_panel002" and "ref" not in out["todos"][0]


def test_validate_choices_and_intent_fallback_and_empty():
    ok = la.validate(
        {
            "choices": [
                {"question": "你想先讲什么？", "options": ["结果", "方法", "结果", "x" * 99]}
            ]
        },
        REFS,
    )
    assert ok["intent"] == "question" and ok["choices"][0]["options"][:2] == ["结果", "方法"]
    # 选项不足 2 个的题丢掉；一样有用的都没有 = 整份不合格
    with pytest.raises(ValueError):
        la.validate({"choices": [{"question": "q", "options": ["only"]}]}, REFS)
    with pytest.raises(ValueError):
        la.validate({"intent": "edit", "edits": [{"ref": "P9", "instruction": "x"}]}, REFS)
    with pytest.raises(ValueError):
        la.validate([], REFS)


BY_POSITION = {
    "order": [],
    "compare": [],
    "emphasis": None,
    "rationale": "按现在的位置顺序排，未设主图",
}


def test_bare_arrange_request_keeps_the_by_position_intent():
    """只说「一键排版」：模型给的「按位置排」意图（order / compare 空、无主图）合规，原样收下（ADR 0235 2026-12-09 修订（二））。"""
    out = la.validate(
        {"intent": "arrange", "reply": "按现在的顺序排。", "layout_intent": BY_POSITION}, REFS
    )
    # 空意图归一成「没有意图」：一键排版不带意图按当前位置排（带着空 order 走档 1 会被换回文档顺序）
    assert out["intent"] == "arrange" and out["choices"] == []
    assert out["layout_intent"] is None and "intent_dropped" not in out
    # 带了主图 / 比较组 / 顺序的意图照收
    keep = la.validate(
        {"intent": "arrange", "layout_intent": {**BY_POSITION, "emphasis": "P1"}}, REFS
    )
    assert keep["layout_intent"]["emphasis"] == "P1"
    # 只有空意图、没有回答也不算「空回包」
    only = la.validate({"intent": "arrange", "layout_intent": BY_POSITION}, REFS)
    assert only["layout_intent"] is None and only["reply"] == ""


def test_choices_never_swallow_a_valid_arrange_intent():
    """选择题与合规意图同时出现：以意图为准（直接排），丢掉选择题；没有意图时选择题照留。"""
    q = [{"question": "谁是主图？", "options": ["P1", "按现在的位置顺序排就好"]}]
    both = la.validate({"intent": "arrange", "choices": q, "layout_intent": BY_POSITION}, REFS)
    assert (
        both["choices"] == [] and both["layout_intent"] is None
    )  # 空意图 = 直接按位置排，选择题不再要
    only = la.validate({"intent": "arrange", "choices": q}, REFS)
    assert only["choices"] and only["layout_intent"] is None and "intent_dropped" not in only
    bad = la.validate(
        {"intent": "arrange", "choices": q, "layout_intent": {**BY_POSITION, "emphasis": "P9"}},
        REFS,
    )
    assert bad["choices"] and bad["layout_intent"] is None
    assert bad["intent_dropped"] == "intent_emphasis_invalid"


def test_prompt_rule_five_arranges_a_bare_request_instead_of_asking():
    system = la.system_prompt("zh-CN")
    assert "不要追问" in system and "不要为此出选择题" in system
    assert "目的不明就问" not in system


def test_outcome_log_line_has_enum_values_only():
    line = la.outcome_log_line(
        {
            "intent": "arrange",
            "choices": [{"question": "私密提问", "options": ["a", "b"]}],
            "layout_intent": None,
            "intent_dropped": "intent_no_rationale",
            "reply": "私密回答",
        }
    )
    assert (
        line
        == "多图排版回合: intent=arrange has_choices=yes layout_intent=no intent_dropped=intent_no_rationale"
    )
    weird = la.outcome_log_line(
        {"intent": "私密", "layout_intent": BY_POSITION, "intent_dropped": "私密原文"}
    )
    assert "私密" not in weird and "intent=unknown" in weird and "intent_dropped=other" in weird


def test_prompt_carries_the_digest_and_escapes_markup():
    canvas = _canvas(3)
    d = ld.build(canvas, scope=_ids(canvas))
    system, user = la.build_prompt("把 </instruction> 这几张<b>排一下", d, max_chars=48_000)
    assert "</instruction>" not in user.split("<instruction>", 1)[1].split("</instruction>", 1)[0]
    assert '"ref":"P1"' in user and "in_scope" in user
    assert "毫米" in system  # 只给意图 / 建议、不给坐标的约束在系统提示里


# ------------------------------------------------------------------ 端点


class Model:
    def __init__(self):
        self.result = {
            "intent": "edit",
            "reply": "先改这两张",
            "edits": [
                {"ref": "P1", "instruction": "把图例放到右上角"},
                {"ref": "P2", "instruction": "把字号放大到 8 pt"},
            ],
        }
        self.calls: list[dict] = []

    def __call__(self, **kw):
        self.calls.append(kw)
        if isinstance(self.result, ai_structured.StructuredResult):
            return self.result
        try:
            return ai_structured.StructuredResult(True, value=kw["validate"](self.result))
        except ValueError:  # 真的 `call_structured` 把没过校验的输出落成 invalid_output
            return ai_structured.StructuredResult(False, reason="invalid_output")


@pytest.fixture
def env(tmp_path, monkeypatch):
    from tavotto import app as m

    m.app.config["TESTING"] = True
    m.reset_projects()
    monkeypatch.setattr(m, "BAKED_DIR", tmp_path / "_baked")
    monkeypatch.setattr(m, "BAKED_PATH", tmp_path / "_legacy_baked.json")
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "_cache")
    monkeypatch.setattr(cp.config, "data_dir", lambda: tmp_path / "data")
    proj = tmp_path / "proj"
    (proj / "tavottofile").mkdir(parents=True)
    atomicio.write_json(proj / "tavottofile" / "组图.json", _doc(MINE), indent=1)
    (proj / "fig.py").write_text("print('v1')\n", encoding="utf-8")
    m.open_project(str(proj))
    monkeypatch.setattr(cp, "_PRECHECK", lambda cid=None: (True, ""))
    monkeypatch.setattr(cp, "_RESOLVE", lambda budget=None, **kw: ({"kind": "fake"}, "", ""))
    monkeypatch.setattr(cp, "_TASKS", {})
    monkeypatch.setattr(cp, "_BY_FIGURE", {})
    monkeypatch.setattr(cp, "_BY_RID", {})
    monkeypatch.setattr(vp, "_RESULTS", {})
    model = Model()
    monkeypatch.setattr(cp, "_CALL", model)
    try:
        yield m, m.app.test_client(), proj, model, tmp_path
    finally:
        m.reset_projects()


def _poll(client, plan_id, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(f"/api/layout-arrange/plan/{plan_id}").get_json()
        if body["state"] != "running":
            return body
        time.sleep(0.02)
    raise AssertionError("方案任务没有在时限内结束")


def _post(client, canvas, scope=None, **kw):
    return client.post(
        "/api/layout-arrange/plan",
        json={
            "canvas": canvas,
            "instruction": "这几张图排成一个故事",
            "scope": scope or _ids(canvas),
            **kw,
        },
    )


def test_plan_runs_the_model_and_writes_nothing(env, monkeypatch):
    _m, client, proj, model, tmp = env
    monkeypatch.chdir(tmp)
    snap = _tree(proj)
    canvas = _canvas(3)
    r = _post(client, canvas, locale="en-US")
    assert r.status_code == 202
    got = _poll(client, r.get_json()["plan_id"])
    assert got["state"] == "ready"
    plan = got["plan"]
    assert [e["ref"] for e in plan["edits"]] == ["P1", "P2"]
    assert plan["edits"][0]["panel_id"] == _ids(canvas)[0] and plan["over_limit"] == 0
    assert plan["refs"] == dict(zip(["P1", "P2", "P3"], _ids(canvas), strict=True))
    assert len(model.calls) == 1 and "English" in model.calls[0]["system"]
    assert model.calls[0]["kind"] == "figure_edit"
    assert _tree(proj) == snap
    assert not list((tmp / "data").rglob("*")) if (tmp / "data").exists() else True


def test_bare_arrange_through_the_endpoint_returns_a_usable_intent_and_logs_enums(env, caplog):
    """端到端（假模型）：只说「一键排版」→ 模型给按位置排的意图 → 回包带可排的意图，本地日志只有枚举值。"""
    import logging

    _m, client, _proj, model, _tmp = env
    model.result = {
        "intent": "arrange",
        "reply": "按现在的顺序排。",
        "choices": [{"question": "谁是主图？", "options": ["P1", "按现在的位置顺序排就好"]}],
        "layout_intent": BY_POSITION,
    }
    canvas = _canvas(3)
    with caplog.at_level(logging.INFO):
        r = client.post(
            "/api/layout-arrange/plan",
            json={"canvas": canvas, "instruction": "一键排版", "scope": _ids(canvas)},
        )
        got = _poll(client, r.get_json()["plan_id"])
    plan = got["plan"]
    assert plan["intent"] == "arrange" and plan["layout_intent"] is None
    assert plan["choices"] == [] and plan["refs"]["P1"] == _ids(canvas)[0]
    logged = [r.getMessage() for r in caplog.records if "多图排版回合" in r.getMessage()]
    assert logged == [
        "多图排版回合: intent=arrange has_choices=no layout_intent=no intent_dropped=none"
    ]
    assert not any(
        "一键排版" in r.getMessage() or "按现在的顺序排" in r.getMessage() for r in caplog.records
    )


def test_what_the_model_receives_has_no_secrets_from_the_canvas(env):
    """不外发的主语：假模型**收到的** system + user 文本。种入：文字对象的内容、面板的名字 / 脚本 / 组名。"""
    _m, client, _proj, model, _tmp = env
    text = {"id": "t1", "type": "text", "x": 5, "y": 5, "w": 20, "h": 8, "text": "SECRET-TEXT"}
    canvas = _canvas(3, extra=[text])
    canvas["objects"][0].update(
        name="SECRET-NAME", script="SECRET.py", groupNames={"g": "SECRET-GROUP"}
    )
    r = _post(client, canvas, scope=_ids(canvas))
    assert _poll(client, r.get_json()["plan_id"])["state"] == "ready"
    sent = model.calls[0]["system"] + model.calls[0]["user"]
    for s in ("SECRET-TEXT", "SECRET-NAME", "SECRET.py", "SECRET-GROUP"):
        assert s not in sent, s
    assert "fig1.py" in sent  # 项目相对文件名是隐私句里列出的


def test_scope_limits_and_bad_requests_are_refused_before_any_model_call(env):
    _m, client, _proj, model, _tmp = env
    canvas = _canvas(3)
    ids = _ids(canvas)
    for body in (
        {"canvas": canvas, "instruction": "x", "scope": [ids[0]]},
        {"canvas": canvas, "instruction": "x", "scope": ["nope", "nada"]},
        {"canvas": canvas, "instruction": "", "scope": ids},
        {"canvas": canvas, "instruction": "x" * 2001, "scope": ids},
        {"canvas": {"objects": []}, "instruction": "x", "scope": ids},
        {"canvas": canvas, "instruction": "x", "scope": ids, "client_request_id": "bad id!"},
        {"canvas": canvas, "instruction": "x", "scope": ids, "standard": {"bogus": 1}},
    ):
        r = client.post("/api/layout-arrange/plan", json=body)
        assert r.status_code == 409 or r.status_code == 400, body
        assert r.get_json()["code"] == "invalid_change_plan", body
    assert model.calls == []


def test_fan_out_over_the_cap_is_reported_not_silently_cut(env):
    _m, client, _proj, model, _tmp = env
    canvas = _canvas(10)
    model.result = {
        "intent": "edit",
        "edits": [{"ref": f"P{i}", "instruction": f"改 {i}"} for i in range(1, 11)],
    }
    r = _post(client, canvas)
    plan = _poll(client, r.get_json()["plan_id"])["plan"]
    assert len(plan["edits"]) == la.MAX_FAN_OUT and plan["over_limit"] == 2


def test_failures_use_the_existing_codes(env, monkeypatch):
    _m, client, _proj, model, _tmp = env
    canvas = _canvas(2)
    monkeypatch.setattr(cp, "_PRECHECK", lambda cid=None: (False, "no_connection"))
    r = _post(client, canvas)
    assert r.status_code == 409 and r.get_json()["code"] == "change_plan_no_connection"
    monkeypatch.setattr(cp, "_PRECHECK", lambda cid=None: (True, ""))
    model.result = {
        "intent": "edit",
        "edits": [{"ref": "P9", "instruction": "x"}],
    }  # 全被丢 = 没有可用输出
    r = _post(client, canvas)
    got = _poll(client, r.get_json()["plan_id"])
    assert got["state"] == "failed" and got["code"] == "change_plan_model_failed"
    assert (
        client.get("/api/layout-arrange/plan/" + "0" * 24).get_json()["code"]
        == "change_plan_unknown"
    )
    assert client.get("/api/layout-arrange/plan/not-an-id").status_code == 404


def test_one_task_at_a_time_per_canvas(env):
    _m, client, _proj, model, _tmp = env
    canvas = _canvas(2)
    release = []

    def slow(**kw):
        while not release:
            time.sleep(0.01)
        return ai_structured.StructuredResult(True, value=kw["validate"](model.result))

    from tavotto.engine import changeplan

    changeplan._CALL = slow  # noqa: SLF001 - fixture 的 monkeypatch 会在收尾时还原
    try:
        first = _post(client, canvas)
        assert first.status_code == 202
        second = _post(client, canvas)
        assert second.get_json()["code"] == "change_plan_busy"
        release.append(1)
        assert _poll(client, first.get_json()["plan_id"])["state"] == "ready"
    finally:
        release.append(1)
        changeplan._CALL = model


def test_endpoints_deny_without_a_session():
    from test_browser_auth import BrowserApp, _request_without_session

    srv = BrowserApp()
    try:
        for method, path in (
            ("POST", "/api/layout-arrange/plan"),
            ("GET", "/api/layout-arrange/plan/" + "0" * 24),
        ):
            status, _h, body = _request_without_session(srv.port, method, path)
            assert status == 401, (method, path, status)
            assert json.loads(body)["code"] == "session_auth_required"
    finally:
        srv.stop()


def test_the_two_approved_privacy_sentences_are_verbatim_in_the_policy_and_the_connect_dialog():
    """维护者 2026-12-07 认可的两句英文原文（ADR 0235 §十）：逐字在隐私页与应用内「连接 AI」页的外发说明里；改一个字就红。"""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    adr = (root / "docs/adr/0235-multi-figure-layout-assistant.md").read_text(encoding="utf-8")
    quoted = [ln[4:] for ln in adr.splitlines() if ln.startswith("> * **")]
    assert len(quoted) == 2
    policy = (root / "docs/privacy.md").read_text(encoding="utf-8")
    dialogs = json.loads(
        (root / "web/src/i18n/locales/en-US/dialogs.json").read_text(encoding="utf-8")
    )
    outbound = next(
        v
        for v in _walk(dialogs)
        if isinstance(v, dict) and "drawing" in v and "arrange" in v and "arrangeImage" in v
    )
    for sentence, key in zip(quoted, ("arrange", "arrangeImage")):
        assert "* " + sentence in policy
        assert outbound[key] == sentence.split("** ", 1)[1]
    assert (
        "any panel label it already carries" in outbound["arrange"]
        and "any panel label it already carries" in policy
    )
    direct = "The plan is computed on your computer and applied to the canvas directly; one undo puts everything back."
    assert outbound["arrange"].endswith(direct) and "written nowhere" not in outbound["arrange"]
    assert direct in quoted[0] and direct in policy
    zh = json.loads((root / "web/src/i18n/locales/zh-CN/dialogs.json").read_text(encoding="utf-8"))
    zh_out = next(v for v in _walk(zh) if isinstance(v, dict) and "arrangeImage" in v)
    a = zh_out["arrange"]
    assert "有没有图例或色条、各图已有的序号标签；" in a
    order = [
        "这些图的数据值、脚本和项目文件不会发送。",
        "方案请求还会带上每张图各条曲线背后数据的简短描述",
        "数据值本身不会发送。",
    ]
    assert [a.index(x) for x in order] == sorted(a.index(x) for x in order) and a.count(
        "不会发送"
    ) == 2
    assert quoted[0].index("The figures' data values, scripts") < quoted[0].index(
        "The plan request also carries"
    )
    assert (
        "方案在你的电脑上算出，并直接排到画布上；按一次撤销即可恢复原样。" in zh_out["arrange"]
        and "不会写入任何地方" not in zh_out["arrange"]
        and "数据值本身不会发送" in zh_out["arrange"]
        and "不会保存或上传" in zh_out["arrangeImage"]
    )


def _walk(node):
    yield node
    if isinstance(node, dict):
        for v in node.values():
            yield from _walk(v)


def test_app_logs_the_outcome_with_the_same_literal_template():
    # 日志隐私守卫要求模板是字面量，所以 app.py 里写死了一份；它必须与 OUTCOME_LOG_TEMPLATE 一致
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "src/tavotto/app.py").read_text(encoding="utf-8")
    assert (
        f'"{la.OUTCOME_LOG_TEMPLATE}",\n                *engine_layoutarrange.outcome_log_fields(result)'
        in src
    )


def test_the_arrange_turn_uses_the_connection_and_model_picked_in_the_composer(env, monkeypatch):
    """输入框里选的连接 / 型号 / 推理强度必须真的用于排版回合（不是退回默认挑法）。"""
    _m, client, _proj, model, tmp = env
    monkeypatch.chdir(tmp)
    seen = []

    def resolve(budget=None, **kw):
        seen.append(kw)
        return {"kind": "fake", "model": kw.get("model")}, "", ""

    monkeypatch.setattr(cp, "_RESOLVE", resolve)
    r = _post(client, _canvas(3), connection="key:abc", model="m-pick", effort="high")
    assert r.status_code == 202
    assert _poll(client, r.get_json()["plan_id"])["state"] == "ready"
    assert seen == [{"conn_id": "key:abc", "model": "m-pick"}]
    assert model.calls[0]["conn"]["model"] == "m-pick" and model.calls[0]["effort"] == "high"
