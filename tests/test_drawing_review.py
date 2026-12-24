"""内置改图助手的「画-看-改」那一轮（`engine/drawingreview`、`changeplan._structured` 的图片退路、四条 wire 的 user 图片、`/api/vector-edit/plan` 接线；ADR 0223 §3.6）。

判据的主语：

* 「发了截图」量的是假模型**真收到**的 `images` 与结果里的 `screenshots_sent`；没发就一个字段都不能有；
* 「模型不收图」三种：订阅登录 / 确定不收图的型号 / 带图请求被拒（静默无图重发）——都不报错、不设 `screenshots_sent`、第二轮仍用文字核对；
* 「预算用完」量的是账本的轮数满额后**不再问第二次模型**、用第一版、不抛；
* 「最佳版本」量的是修正那轮失败 / 更差 / 没变化时回包的 `review.version == "first"`；
* 全部用假模型与假渲染，**不调任何真模型**。
"""

from __future__ import annotations

import copy
import struct
import zlib

import pytest

from tavotto.engine import (
    ai_structured,
    changeplan as cp,
    drawingreview as dr,
    drawingsession as ds,
    layoutannotate as la,
)
from tavotto.engine.agent_runner import media, wires
from test_vector_edit_plan import _FRAME, Model, _canvas, _poll, env  # noqa: F401


def _png(w=2, h=2) -> bytes:
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data))

    raw = b"".join(b"\x00" + b"\xff\x00\x00" * w for _ in range(h))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


# ------------------------------------------------------------------ 纯逻辑

ADD = [{"op": "add", "items": [{"kind": "text", "name": "a"}]}]
SET = [{"op": "set", "id": "t1", "set": {"sizePt": 10}}]
PLAN_OK = {"ok": True, "checks": [{"check": "text", "status": "pass"}]}
PLAN_FAIL = {"ok": False, "checks": [{"check": "text", "status": "fail", "item": "a"}]}
PLAN_UNK = {"ok": True, "checks": [{"check": "data", "status": "unknown"}]}


def test_review_reason_follows_the_b_rule():
    assert dr.review_reason(SET, PLAN_OK) is None
    assert dr.review_reason(ADD, PLAN_OK) == "adds"
    assert dr.review_reason(SET, PLAN_FAIL) == "check_failed"
    assert dr.review_reason(SET, PLAN_UNK) == "unverified"
    benign = {
        "ok": True,
        "checks": [{"check": "style", "status": "unknown", "detail": {"reason": "no_figure_text"}}],
    }
    assert dr.review_reason(SET, benign) is None  # 图里没有可比的字：不值得多花一次模型调用


def test_score_orders_fewer_failures_first():
    assert dr.score(PLAN_OK) < dr.score(PLAN_UNK) < dr.score(PLAN_FAIL)
    assert dr.score({"ok": False, "errors": [{"code": "x"}]}) == (1, 0)


def test_after_canvas_replaces_deletes_adds_and_reorders_without_touching_the_input():
    canvas = {
        "id": "c",
        "page": {"w": 10, "h": 10},
        "objects": [{"id": "a", "v": 1}, {"id": "b"}, {"id": "c"}],
    }
    snap = copy.deepcopy(canvas)
    plan = {
        "objects": [{"id": "a", "v": 2}, {"id": "n"}],
        "deleted": ["b"],
        "reordered": True,
        "order": ["n", "c", "a"],
    }
    out = dr.after_canvas(canvas, plan)
    assert [o["id"] for o in out["objects"]] == ["n", "c", "a"]
    assert out["objects"][2]["v"] == 2
    assert canvas == snap


class Rig:
    """假的 ask / plan_fn / render：记下每次调用，按剧本回。"""

    def __init__(self, *, ops2=None, plan2=None, ask_error=None, png=_png(), ask_sends=True):
        self.ops2, self.plan2, self.ask_error, self.png, self.ask_sends = (
            ops2,
            plan2,
            ask_error,
            png,
            ask_sends,
        )
        self.asked: list[tuple] = []
        self.rendered: list[int] = []

    def ask(self, text, images, sent):
        self.asked.append((text, images))
        if self.ask_error:
            raise self.ask_error
        if images and self.ask_sends:
            sent.append(True)
        return {"ops": self.ops2, "unhandled": [{"reason": "r"}]}

    def plan_fn(self, ops):
        return self.plan2

    def render(self, after, edge):
        self.rendered.append(edge)
        return None if self.png is None else {"png": self.png}


KEY = ds.key_of("/p", dr.FIGURE, "c1")


@pytest.fixture(autouse=True)
def _clean():
    ds.reset()
    yield
    ds.reset()


def _run(rig, ops=ADD, plan=PLAN_UNK, can_see=True):
    return dr.run(
        key=KEY,
        canvas={"id": "c1", "page": {"w": 100, "h": 60}, "objects": []},
        ops=ops,
        unhandled=[],
        first_plan=plan,
        ask=rig.ask,
        plan_fn=rig.plan_fn,
        render=rig.render,
        can_see=can_see,
    )


def test_screenshot_path_sends_the_image_to_the_model_and_marks_it():
    rig = Rig(ops2=SET, plan2=PLAN_OK)
    out = _run(rig)
    assert out["screenshots_sent"] is True and out["review"]["version"] == "revised"
    assert out["ops"] == SET and out["plan"] is PLAN_OK
    text, images = rig.asked[0]
    assert len(images) == 1 and images[0].mime_type == "image/png"
    assert "截图" in text and "<previous_ops>" in text
    assert rig.rendered == [la.RENDER_DEFAULT_PX]  # 与 `tavotto_layout_render` 同一个缺省长边
    st = ds.status(KEY)
    assert (st["rounds_left"], st["renders_left"]) == (ds.ROUNDS_MAX - 1, ds.RENDERS_MAX - 1)


def test_model_that_cannot_see_falls_back_to_facts_and_never_marks_screenshots():
    # 模型这头没收下图（订阅登录 / 型号不收 / 被拒后无图重发）：`ask` 不往 sent 里放
    rig = Rig(ops2=SET, plan2=PLAN_OK, ask_sends=False)
    out = _run(rig)
    assert out["screenshots_sent"] is False and out["review"]["version"] == "revised"
    # 连接本身就发不了图：连渲染都不做，文字核对
    rig2 = Rig(ops2=SET, plan2=PLAN_OK)
    out2 = _run(rig2, can_see=False)
    assert rig2.rendered == [] and rig2.asked[0][1] is None
    assert "没有截图" in rig2.asked[0][0] and out2["screenshots_sent"] is False


def test_render_failure_is_silent_and_the_round_still_runs_on_facts():
    for rig in (
        Rig(ops2=SET, plan2=PLAN_OK, png=None),
        Rig(ops2=SET, plan2=PLAN_OK, png=b"not a png"),
    ):
        out = _run(rig)
        assert rig.asked[0][1] is None and out["screenshots_sent"] is False
    boom = Rig(ops2=SET, plan2=PLAN_OK)
    boom.render = lambda after, edge: (_ for _ in ()).throw(RuntimeError("x"))
    assert _run(boom)["review"]["version"] == "revised"


def test_budget_exhausted_uses_the_first_version_and_never_asks_again():
    for _ in range(ds.ROUNDS_MAX):
        ds.charge(KEY, "rounds")
    rig = Rig(ops2=SET, plan2=PLAN_OK)
    out = _run(rig)
    assert rig.asked == [] and rig.rendered == []
    assert out["ops"] == ADD and out["plan"] is PLAN_UNK
    assert out["review"]["version"] == "first" and out["review"]["reason"] == "budget_rounds"
    assert out["review"]["drawing"]["rounds_left"] == 0 and out["screenshots_sent"] is False


def test_render_budget_exhausted_skips_the_image_only():
    for _ in range(ds.RENDERS_MAX):
        ds.charge(KEY, "renders")
    rig = Rig(ops2=SET, plan2=PLAN_OK)
    out = _run(rig)
    assert rig.rendered == [] and rig.asked[0][1] is None and out["screenshots_sent"] is False


def test_first_version_wins_when_the_revision_fails_is_worse_or_unchanged():
    err = _run(Rig(ask_error=RuntimeError("timeout")))
    assert err["ops"] == ADD and err["review"]["reason"] == "revise_failed"
    worse = _run(Rig(ops2=SET, plan2=PLAN_FAIL), plan=PLAN_UNK)
    assert worse["ops"] == ADD and worse["review"]["reason"] == "revised_worse"
    same = _run(Rig(ops2=ADD, plan2=PLAN_OK))
    assert same["review"]["reason"] == "unchanged" and same["plan"] is PLAN_UNK
    # 没有要看的理由：一次都不多问
    rig = Rig(ops2=SET, plan2=PLAN_OK)
    assert _run(rig, ops=SET, plan=PLAN_OK)["review"]["reason"] == "not_needed" and rig.asked == []


def test_begin_resets_the_ledger_per_instruction():
    key = dr.begin("/p", {"id": "c1"})
    for _ in range(ds.ROUNDS_MAX):
        ds.charge(key, "rounds")
    assert ds.status(key)["rounds_left"] == 0
    dr.begin("/p", {"id": "c1"})
    assert ds.status(key)["rounds_left"] == ds.ROUNDS_MAX


# ------------------------------------------------------------------ 共用的截图大小逻辑


def test_clamp_and_downscale_are_shared_with_the_plugin_render():
    assert la.clamp_render_px(None) == 1000
    assert la.clamp_render_px(50) == 200 and la.clamp_render_px(99999) == 1600
    with pytest.raises(la.LayoutError):
        la.clamp_render_px("x")
    calls = []

    def draw(edge):
        calls.append(edge)
        return {"png": b"x" * (la.RENDER_MAX_BYTES + 1 if edge > la.RENDER_FALLBACK_PX else 10)}

    pv, px, down = la.render_bounded(draw, 1000)
    assert calls == [1000, la.RENDER_FALLBACK_PX] and px == la.RENDER_FALLBACK_PX and down is True
    assert la.render_bounded(lambda e: None, 1000) == (None, 1000, False)


# ------------------------------------------------------------------ `_structured` 的图片退路


class Seq:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def __call__(self, **kw):
        self.calls.append(kw)
        r = self.results.pop(0)
        return r(kw) if callable(r) else r


def _ok(kw):
    return ai_structured.StructuredResult(True, value=kw["validate"]({"ops": [], "unhandled": []}))


def _rejected(kw):
    return ai_structured.StructuredResult(False, reason="transport", detail="http_400")


IMG = [media.from_bytes(_png(), "x")]


def _structured(monkeypatch, seq, conn, images=IMG):
    monkeypatch.setattr(cp, "_CALL", seq)
    monkeypatch.setattr(cp, "_RESOLVE", lambda budget=None, **kw: (conn, "", ""))
    sent: list = []
    out = cp._structured("s", "u", lambda o: o, {}, images=images, images_sent=sent)
    return out, sent


def test_structured_sends_images_and_reports_it(monkeypatch):
    seq = Seq(_ok)
    _out, sent = _structured(monkeypatch, seq, {"kind": "key", "model": "gpt-5"})
    assert sent == [True] and seq.calls[0]["images"] == IMG


def test_structured_rejection_resends_without_images_and_does_not_report(monkeypatch):
    seq = Seq(_rejected, _ok)
    _out, sent = _structured(monkeypatch, seq, {"kind": "key", "model": "gpt-5"})
    assert sent == [] and "images" in seq.calls[0] and "images" not in seq.calls[1]


def _failed(reason, detail):
    return lambda kw: ai_structured.StructuredResult(False, reason=reason, detail=detail)


@pytest.mark.parametrize(
    ("reason", "detail", "resend"),
    [
        ("refused", "", True),
        ("transport", "http_400", True),
        ("transport", "http_422", True),
        ("transport", "http_429", False),
        ("transport", "http_408", False),
        ("transport", "http_503", False),
        ("transport", "TimeoutError", False),
        ("timeout", "time", False),
    ],
)
def test_only_an_explicit_rejection_resends_without_images(monkeypatch, reason, detail, resend):
    seq = Seq(_failed(reason, detail), _ok)
    conn = {"kind": "key", "model": "gpt-5"}
    monkeypatch.setattr(cp, "_CALL", seq)
    monkeypatch.setattr(cp, "_RESOLVE", lambda budget=None, **kw: (conn, "", ""))
    if resend:
        cp._structured("s", "u", lambda o: o, {}, images=IMG)
        assert len(seq.calls) == 2 and "images" not in seq.calls[1]
    else:
        with pytest.raises(cp.PlanFailure):
            cp._structured("s", "u", lambda o: o, {}, images=IMG)
        assert len(seq.calls) == 1


def test_endpoint_network_error_on_the_look_round_keeps_the_first_version(env, monkeypatch):  # noqa: F811
    m, client, _proj, _model, _tmp = env
    seq = SeqModel(FIRST, _failed("transport", "TimeoutError"))
    monkeypatch.setattr(cp, "_CALL", seq)
    monkeypatch.setattr(m, "_export_png_bytes", lambda *a: (_png(), None))
    got = _post(client)
    assert len(seq.calls) == 2  # 没有无图重发
    assert got["plan"]["review"]["version"] == "first" and "screenshots_sent" not in got["plan"]


def test_structured_never_sends_to_cli_or_text_only_models(monkeypatch):
    for conn in ({"kind": "cli", "agent": "codex"}, {"kind": "key", "model": "deepseek-v4"}):
        seq = Seq(_ok)
        _out, sent = _structured(monkeypatch, seq, conn)
        assert sent == [] and "images" not in seq.calls[0]


def test_images_possible_knows_subscriptions_and_text_only_models():
    from tavotto.engine import ai_connections

    assert set(ai_connections.SUBSCRIPTIONS) == {"sub:codex", "sub:claude"}
    assert cp.images_possible({"connection": "sub:codex"}) is False
    assert cp.images_possible({"connection": "sub:claude"}) is True
    assert cp.images_possible({"connection": "k1", "model": "deepseek-chat"}) is False
    assert cp.images_possible({"connection": "k1", "model": "gpt-5"}) is True
    assert cp.images_possible(None) is True


# ------------------------------------------------------------------ wire：user 消息带图


def _build(wire, history):
    return (
        wires.WIRES[wire]
        .build(
            base_url="https://example.com",
            api_key="x",
            model="m",
            system="s",
            tools=[],
            history=history,
            effort=None,
            max_output_tokens=100,
        )
        .body
    )


@pytest.mark.parametrize("wire", sorted(wires.WIRES))
def test_user_images_reach_every_wire_and_text_only_is_unchanged(wire):
    plain = _build(wire, [wires.Msg("user", "hello")])
    assert "image" not in repr(plain) and "hello" in repr(plain)
    with_img = _build(wire, [wires.Msg("user", "hello", images=list(IMG))])
    assert IMG[0].data in repr(with_img) and "hello" in repr(with_img)
    # 默认（不带图）的 body 与加字段之前逐字相同：同一份历史两次构造相等
    assert plain == _build(wire, [wires.Msg("user", "hello", images=[])])


# ------------------------------------------------------------------ 接线：`/api/vector-edit/plan`


class SeqModel(Model):
    """第 n 次调用回第 n 个剧本；每次带上收到的 `images`。"""

    def __init__(self, *results):
        super().__init__()
        self.script = list(results)

    def __call__(self, **kw):
        self.calls.append(kw)
        if self.script:
            r = self.script.pop(0)
            if callable(r):
                return r(kw)
            return ai_structured.StructuredResult(True, value=kw["validate"](r))
        return ai_structured.StructuredResult(
            True, value=kw["validate"]({"ops": [], "unhandled": []})
        )


FIRST = {"ops": [{"op": "add", "items": [_FRAME]}], "unhandled": []}
REVISED = {
    "ops": [{"op": "add", "items": [{**_FRAME, "name": "frame2"}]}],
    "unhandled": [],
}


def _post(client, canvas=None):
    r = client.post(
        "/api/vector-edit/plan",
        json={"canvas": canvas or _canvas(), "instruction": "给图 1 加框"},
    )
    assert r.status_code == 202
    return _poll(client, r.get_json()["plan_id"])


def test_endpoint_sends_a_screenshot_and_lights_the_card_field(env, monkeypatch):  # noqa: F811
    m, client, _proj, model, _tmp = env
    model.script = []
    seq = SeqModel(FIRST, REVISED)
    monkeypatch.setattr(cp, "_CALL", seq)
    monkeypatch.setattr(m, "_export_png_bytes", lambda spec, long_mm, edge: (_png(), None))
    got = _post(client)
    assert got["state"] == "ready"
    plan = got["plan"]
    assert len(seq.calls) == 2 and seq.calls[1]["images"][0].mime_type == "image/png"
    assert "images" not in seq.calls[0]
    assert plan["screenshots_sent"] is True and plan["review"]["version"] == "revised"
    assert plan["ops"] == REVISED["ops"]
    assert "<previous_ops>" in seq.calls[1]["user"]


def test_endpoint_text_only_model_gets_no_image_and_no_field(env, monkeypatch):  # noqa: F811
    m, client, _proj, _model, _tmp = env
    seq = SeqModel(FIRST, REVISED)
    monkeypatch.setattr(cp, "_CALL", seq)
    monkeypatch.setattr(
        cp, "_RESOLVE", lambda budget=None, **kw: ({"kind": "key", "model": "deepseek-v4"}, "", "")
    )
    monkeypatch.setattr(m, "_export_png_bytes", lambda *a: (_png(), None))
    plan = _post(client)["plan"]
    assert len(seq.calls) == 2 and "images" not in seq.calls[1]
    assert "screenshots_sent" not in plan and plan["review"]["version"] == "revised"


def test_endpoint_render_crash_is_silent(env, monkeypatch):  # noqa: F811
    m, client, _proj, _model, _tmp = env
    seq = SeqModel(FIRST, REVISED)
    monkeypatch.setattr(cp, "_CALL", seq)

    def boom(*a):
        raise RuntimeError("no render")

    monkeypatch.setattr(m, "_export_png_bytes", boom)
    got = _post(client)
    assert got["state"] == "ready" and "screenshots_sent" not in got["plan"]
    assert "images" not in seq.calls[1]


def test_endpoint_second_round_failure_keeps_the_first_version(env, monkeypatch):  # noqa: F811
    m, client, _proj, _model, _tmp = env

    def timeout(kw):
        return ai_structured.StructuredResult(False, reason="timeout", detail="time")

    seq = SeqModel(FIRST, timeout)
    monkeypatch.setattr(cp, "_CALL", seq)
    monkeypatch.setattr(m, "_export_png_bytes", lambda *a: (_png(), None))
    got = _post(client)
    assert got["state"] == "ready"
    assert got["plan"]["ops"] == FIRST["ops"] and got["plan"]["review"]["version"] == "first"
    assert "screenshots_sent" not in got["plan"]


def test_endpoint_plain_set_costs_exactly_one_model_call(env):  # noqa: F811
    _m, client, _proj, model, _tmp = env
    model.result = {
        "ops": [{"op": "set", "id": "t_user0001", "set": {"sizePt": 10}}],
        "unhandled": [],
    }
    got = _post(client)
    assert (
        len(model.calls) == 1
        and "review" in got["plan"]
        and got["plan"]["review"]["reason"] == "not_needed"
    )


# ------------------------------------------------------------------ 真渲染（不 mock `_export_png_bytes`）


def _doc_canvas_with_panel():
    """文档形态的画布：子图（`fileId`）+ 文字 + 形状 + 箭头——前端内存里画布对象的样子，不是导出载荷。"""
    from test_layoutannotate import _doc
    from test_vectoredit import MINE

    return copy.deepcopy(_doc(MINE)["canvases"][0])


@pytest.fixture
def real_project(tmp_path, monkeypatch):
    pymupdf = pytest.importorskip("pymupdf")
    import os

    if not os.environ.get("TAVOTTO_FONTS_DIR"):
        pytest.skip("要批准字体目录（TAVOTTO_FONTS_DIR）")
    from tavotto import app as m

    (tmp_path / "figures").mkdir()
    doc = pymupdf.open()
    page = doc.new_page(width=80, height=40)
    page.draw_rect(pymupdf.Rect(5, 5, 40, 35), color=None, fill=(0, 0, 0))
    doc.save(tmp_path / "figures" / "fig1.pdf")
    doc.close()
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "out")
    m.app.config["TESTING"] = True
    m.open_project(str(tmp_path))
    yield m
    m.reset_projects()


def test_real_export_pipeline_renders_the_after_canvas_with_text_shape_arrow_and_panel(
    real_project,
):
    m = real_project
    canvas = _doc_canvas_with_panel()
    kinds = {o["type"] for o in canvas["objects"]}
    assert {"panel", "text", "arrow"} <= kinds  # 内存画布真的含子图 / 文字 / 箭头（形状在下一行补）
    canvas["objects"].append(
        {
            "id": "s_user0001",
            "type": "shape",
            "shape": "rect",
            "x": 10,
            "y": 50,
            "w": 20,
            "h": 10,
            "fill": "#cc3333",
            "color": "#000000",
            "strokePt": 0.5,
        }
    )
    out = m._vector_review_render(canvas)(canvas, 600)
    assert out["png"].startswith(b"\x89PNG") and len(out["png"]) > 1000
    # 反证：把文档对象原样塞给导出管线（去掉转换）就渲染不出来——这正是看图那轮在真机上静默不生效的那个坑
    spec = {
        "scope": "canvas",
        "canvas": {"page_w_mm": 120, "page_h_mm": 80, "objects": canvas["objects"]},
    }
    with pytest.raises(Exception):  # noqa: B017, PT011 - 具体异常类型属于 RenderCore，这里只要「不能画」
        m._export_png_bytes(spec, 120, 600)


def test_export_objects_uses_export_field_names_and_skips_hidden_and_unknown():
    objs = _doc_canvas_with_panel()["objects"]
    objs.append({"id": "h", "type": "text", "hidden": True})
    out = dr.export_objects(objs)
    assert {o["type"] for o in out} >= {"panel", "text", "arrow"}
    assert all("x_mm" in o and "x" not in o for o in out)
    panel = next(o for o in out if o["type"] == "panel")
    assert panel["id"] == "figures/fig1.pdf"
    assert next(o for o in out if o["type"] == "text")["size_pt"] == 8


def test_render_failure_leaves_a_reason_in_the_review():
    boom = Rig(ops2=SET, plan2=PLAN_OK)
    boom.render = lambda after, edge: (_ for _ in ()).throw(RuntimeError("x"))
    out = _run(boom)
    assert out["review"]["render"] == "render_failed" and out["screenshots_sent"] is False
    empty = Rig(ops2=SET, plan2=PLAN_OK, png=None)
    assert _run(empty)["review"]["render"] == "render_failed"
    fine = _run(Rig(ops2=SET, plan2=PLAN_OK))
    assert "render" not in fine["review"]


# ------------------------------------------------------------------ 换不成导出载荷的子图：浅灰占位框 + 告诉模型别动


def _chart_panel(canvas):
    panel = next(o for o in canvas["objects"] if o["type"] == "panel")
    return {**copy.deepcopy(panel), "id": "chart1", "name": "图表子图", "chart": {"model": {}}}


def test_unrenderable_panels_become_a_same_size_gray_box_and_are_named():
    canvas = _doc_canvas_with_panel()
    chart = _chart_panel(canvas)
    holders: list = []
    out = dr.export_objects([*canvas["objects"], chart], holders)
    assert holders == ["图表子图"]
    box = out[-1]
    assert box["type"] == "shape" and box["fill"] == dr.PLACEHOLDER_FILL
    assert [box[k] for k in ("x_mm", "y_mm", "w_mm", "h_mm")] == [chart[k] for k in "xywh"]
    # 能转的子图照常转、不占位
    assert any(o["type"] == "panel" for o in out) and "图表子图" not in {
        o.get("name") for o in out if o["type"] == "panel"
    }
    # 其余几种「后端没法替前端校验」的子图键也一样
    for key in ("figureSnapshot", "chartSource", "artifactValidation", "sourceBackedFigure"):
        h: list = []
        dr.export_objects([{**canvas["objects"][0], key: {"x": 1}}], h)
        assert len(h) == 1


def test_the_placeholder_note_reaches_the_model_only_with_a_screenshot():
    rig = Rig(ops2=SET, plan2=PLAN_OK)
    base = rig.render
    rig.render = lambda after, edge: {**base(after, edge), "placeholders": ["图表子图"]}
    _run(rig)
    text, images = rig.asked[0]
    assert images and dr.PLACEHOLDER_NOTE in text and "图表子图" in text
    rig2 = Rig(ops2=SET, plan2=PLAN_OK)
    rig2.render = rig.render
    _run(rig2, can_see=False)
    assert dr.PLACEHOLDER_NOTE not in rig2.asked[0][0]
    plain = Rig(ops2=SET, plan2=PLAN_OK)
    _run(plain)
    assert dr.PLACEHOLDER_NOTE not in plain.asked[0][0]


def test_real_render_draws_the_gray_box_for_a_chart_panel(real_project):
    m = real_project
    canvas = _doc_canvas_with_panel()
    canvas["objects"].append(_chart_panel(canvas))
    out = m._vector_review_render(canvas)(canvas, 500)
    assert out["png"].startswith(b"\x89PNG") and out["placeholders"] == ["图表子图"]


# ------------------------------------------------------------------ 转换不忠实就不发图（前端导出会做、后端转换不做的语义）


def _shape(oid, x, y, w, h, **kw):
    return {
        "id": oid,
        "type": "shape",
        "shape": "rect",
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "fill": "#ff0000",
        "color": "#000000",
        "strokePt": 0.5,
        **kw,
    }


def _clip_canvas():
    """10×10 的蒙版里放一块 30×30 的红块：前端导出只露出 10×10，后端转换会把整块红画出来。"""
    return {
        "id": "c1",
        "page": {"w": 100, "h": 60},
        "objects": [
            _shape("mask", 10, 10, 10, 10, groupId="g1", clipMask=True, hidden=True),
            _shape("red", 5, 5, 30, 30, groupId="g1"),
        ],
    }


def _run_on(canvas, rig, plan=PLAN_UNK):
    return dr.run(
        key=KEY,
        canvas=canvas,
        ops=ADD,
        unhandled=[],
        first_plan=plan,
        ask=rig.ask,
        plan_fn=rig.plan_fn,
        render=rig.render,
    )


def test_clip_group_canvas_gets_no_screenshot_only_text_review():
    rig = Rig(ops2=SET, plan2=PLAN_OK)
    out = _run_on(_clip_canvas(), rig)
    assert rig.rendered == [] and rig.asked[0][1] is None
    assert out["screenshots_sent"] is False
    assert out["review"]["render"] == "unfaithful:clip_mask"
    assert ds.status(KEY)["renders_left"] == ds.RENDERS_MAX  # 没渲染、没扣截图额度


def test_the_clip_detection_is_what_blocks_the_screenshot(monkeypatch):
    # 反证：去掉检测，同一张画布就会发图（截图里红块没被裁，模型会去修不存在的遮挡）
    monkeypatch.setattr(dr, "unfaithful_reason", lambda objs: None)
    rig = Rig(ops2=SET, plan2=PLAN_OK)
    _run_on(_clip_canvas(), rig)
    assert rig.rendered and rig.asked[0][1] is not None


def test_canvas_without_clipping_still_sends_the_screenshot():
    canvas = {"id": "c1", "page": {"w": 100, "h": 60}, "objects": [_shape("red", 5, 5, 30, 30)]}
    rig = Rig(ops2=SET, plan2=PLAN_OK)
    out = _run_on(canvas, rig)
    assert rig.asked[0][1] and out["screenshots_sent"] is True and "render" not in out["review"]
    # 蒙版被关掉（`clipOff`）= 暂时不裁：照常发图
    off = _clip_canvas()
    off["objects"][0]["clipOff"] = True
    assert dr.unfaithful_reason(off["objects"]) is None


@pytest.mark.parametrize(
    ("obj", "reason"),
    [
        ({"id": "p", "type": "pathText", "x": 0, "y": 0, "w": 1, "h": 1}, "path_text"),
        (
            {
                "id": "t",
                "type": "text",
                "sourceFont": {"family": "x"},
                "x": 0,
                "y": 0,
                "w": 1,
                "h": 1,
            },
            "text_source_font",
        ),
        (
            {"id": "t", "type": "text", "writingMode": "vertical", "x": 0, "y": 0, "w": 1, "h": 1},
            "text_writing_mode",
        ),
        ({"id": "n", "type": "newer-kind"}, "unknown_type"),
    ],
)
def test_other_semantics_the_backend_conversion_lacks_block_the_screenshot(obj, reason):
    assert dr.unfaithful_reason([obj]) == reason
    assert dr.unfaithful_reason([{**obj, "hidden": True}]) in (None,)  # 隐藏的不发，不影响忠实度


def test_an_object_that_cannot_convert_blocks_the_screenshot_instead_of_vanishing():
    with pytest.raises(dr.Unfaithful):
        dr.export_objects([{"id": "broken", "type": "text"}])
    rig = Rig(ops2=SET, plan2=PLAN_OK)
    rig.render = lambda after, edge: dr.export_objects([{"id": "broken", "type": "text"}])
    out = _run(rig)
    assert (
        out["review"]["render"] == "unfaithful:unconvertible_object"
        and out["screenshots_sent"] is False
    )


def test_claude_login_gets_the_picture_through_stdin():
    """Claude 订阅登录：图与文字从 stdin 一起送（不进 argv、不落盘），回来的是一行一个事件。"""
    import json

    from tavotto.engine import ai_agents
    from tavotto.engine.agent_runner import media

    agent = ai_agents.get_agent("claude")
    img = media.Image("image/png", "QUJD", "改后画布")
    ctx = dict(
        argv=["claude"], system="s", user="看图", model="claude-opus-5-6", cwd="w", aux_dir="a"
    )
    spec = agent.build_structured_command(ai_agents.StructuredRunContext(**ctx, images=(img,)))
    assert "QUJD" not in " ".join(spec.argv) and not spec.files
    said = json.loads(spec.stdin)["message"]["content"]
    assert said[0]["source"]["data"] == "QUJD" and said[1] == {"type": "text", "text": "看图"}
    lines = [{"type": "system"}, {"type": "assistant"}, {"type": "result", "result": '{"a": 1}'}]
    out = "\n".join(json.dumps(x) for x in lines)
    assert agent.parse_structured_output(out, None, 0).text == '{"a": 1}'
    plain = agent.build_structured_command(ai_agents.StructuredRunContext(**ctx))
    assert plain.stdin == "看图" and "stream-json" not in plain.argv


def test_the_draw_entry_does_not_accept_the_built_in_ai(env, monkeypatch):  # noqa: F811
    """「绘制机理图」不支持内置 AI：直接请用户换连接，不退回免费画法凑一张；普通改图照旧能用内置 AI。"""
    m, client, _proj, _model, _tmp = env
    seq = SeqModel()
    monkeypatch.setattr(cp, "_CALL", seq)
    monkeypatch.setattr(m.engine_drawhost, "licensed", lambda: True)
    monkeypatch.setattr(m.engine_changeplan, "uses_hosted", lambda selection: True)
    body = {"canvas": _canvas(), "instruction": "画一张泵的示意图"}
    r = client.post("/api/vector-edit/plan", json={**body, "draw": True})
    assert (r.status_code, r.get_json()["code"]) == (409, "change_plan_unsupported_connection")
    assert seq.calls == []
    # 只核「收不收」：不起后台线程，免得它在别的用例里才走到真 CLI
    monkeypatch.setattr(m, "_vector_edit_thread", lambda *_a, **_k: None)
    assert client.post("/api/vector-edit/plan", json=body).status_code == 202
