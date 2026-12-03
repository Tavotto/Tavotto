# ruff: noqa: F811  (夹具 `env` 从别的测试模块导入、再作参数名使用)
"""内置改图助手接参考图复刻（ADR 0223 §四，后端；PR1）：参考图只在内存、第一轮就给模型、对照轮必跑、交付说明复用 `referenceimage.finish`。

判据的主语：

* 「发了图」量的是假模型**真收到**的 `images`（第一轮 = 参考图，第二轮 = 参考图 | 改后画布 并排对照图）与回包里的 `reference_sent` / `screenshots_sent`；
* 「没能参照」量的是 `reference_unseen` 的四个值（unsupported / rejected / too_large / unreadable），且方案照常出、不报错、不带 `reference`；
* 「只在内存」量的是任务结束后账本里没有参考图、数据目录里一个文件都没多；
* 全部用假模型与假渲染，**不调任何真模型**。
"""

from __future__ import annotations

import base64
import copy

import pytest

from tavotto.engine import (
    ai_structured,
    changeplan as cp,
    drawingreview as dr,
    drawingsession as ds,
    referenceimage as ri,
    vectorplan as vp,
)
from test_drawing_review import _FRAME, SeqModel, _png  # noqa: F401
from test_vector_edit_plan import Model, _canvas, _poll, env  # noqa: F401

OUTLINE = {
    "parts": [{"name": "膜"}, {"name": "受体", "inside": "膜"}],
    "texts": [{"text": "EGF"}],
    "style": {"palette": ["#336699"], "keep_reference_palette": False},
}
ADD1 = {"op": "add", "items": [_FRAME]}
ADD2 = {"op": "add", "items": [{**_FRAME, "name": "frame2"}]}
FIRST = {"ops": [ADD1], "outline": OUTLINE, "unhandled": []}
COVERAGE = [
    {"part": "膜", "status": "replicated"},
    {"part": "受体", "status": "missing", "note": "没有对应的免费图元"},
]
SECOND = {"ops": [ADD2], "coverage": COVERAGE, "unhandled": []}
SET_ONLY = {"ops": [{"op": "set", "id": "t_user0001", "set": {"sizePt": 10}}], "unhandled": []}


def _b64(png: bytes | None = None) -> str:
    return base64.b64encode(png or _png(60, 40)).decode("ascii")


def _post(client, reference="default", canvas=None):
    body = {"canvas": canvas or _canvas(), "instruction": "照这个画一个细胞膜"}
    if reference == "default":
        reference = {"data_base64": _b64()}
    if reference is not None:
        body["reference"] = reference
    r = client.post("/api/vector-edit/plan", json=body)
    assert r.status_code == 202, r.get_json()
    return _poll(client, r.get_json()["plan_id"])


@pytest.fixture
def rig(env, monkeypatch):
    m, client, proj, model, tmp = env
    monkeypatch.setattr(m, "_export_png_bytes", lambda *a: (_png(80, 60), None))

    def use(*results, conn=None):
        seq = SeqModel(*results)
        monkeypatch.setattr(cp, "_CALL", seq)
        if conn is not None:
            monkeypatch.setattr(cp, "_RESOLVE", lambda budget=None, **kw: (conn, "", ""))
        return seq

    return m, client, tmp, use


def _rejected(kw):
    return ai_structured.StructuredResult(False, reason="transport", detail="http_400")


# ------------------------------------------------------------------ 看得见：第一轮参考图、第二轮对照图


def test_reference_goes_to_the_model_in_round_one_and_the_sheet_in_round_two(rig):
    _m, client, _tmp, use = rig
    seq = use(FIRST, SECOND)
    plan = _post(client)["plan"]
    assert len(seq.calls) == 2
    first, second = seq.calls
    assert len(first["images"]) == 1 and first["images"][0].mime_type == "image/png"
    assert "<reference_image>" in first["user"] and "不描摹成路径" in first["user"]
    (sheet,) = second["images"]
    assert sheet.label.startswith("左：参考图") and sheet.mime_type == "image/png"
    assert "<outline>" in second["user"] and "coverage" in second["user"]
    assert plan["reference_sent"] is True and plan["screenshots_sent"] is True
    assert plan["review"]["version"] == "revised" and plan["ops"] == [ADD2]
    ref = plan["reference"]
    assert ref["coverage_verified"] is True and ref["total"] == 2 and ref["replicated"] == 1
    assert [c["part"] for c in ref["not_replicated"]] == ["受体"]
    assert "受体" in ref["honesty_note"] and "没有对应的免费图元" in ref["honesty_note"]
    assert ref["outline"]["parts"][0]["name"] == "膜"


def test_the_review_round_always_runs_with_a_reference_even_for_a_plain_edit(rig):
    _m, client, _tmp, use = rig
    seq = use({**SET_ONLY, "outline": OUTLINE}, {**SET_ONLY, "coverage": COVERAGE})
    plan = _post(client)["plan"]
    assert len(seq.calls) == 2  # 没有参考图时同样的纯 set 一次调用就够（B 规则）
    assert plan["review"]["reason"] in ("reference", "unchanged")
    assert plan["reference"]["coverage_verified"] is True  # 没变化也带回模型这一轮的逐项交代


def test_without_a_reference_nothing_changes(rig):
    _m, client, _tmp, use = rig
    seq = use(SET_ONLY)
    plan = _post(client, reference=None)["plan"]
    assert len(seq.calls) == 1 and "images" not in seq.calls[0]
    assert "<reference_image>" not in seq.calls[0]["user"]
    for k in ("reference", "reference_sent", "reference_unseen"):
        assert k not in plan


# ------------------------------------------------------------------ 没能参照：不报错、不带 reference


@pytest.mark.parametrize(
    "conn",
    [{"kind": "cli", "agent": "codex"}, {"kind": "key", "model": "deepseek-v4"}],
)
def test_models_that_cannot_see_images_get_none_and_the_user_is_told(rig, conn):
    _m, client, _tmp, use = rig
    seq = use({**SET_ONLY, "ops": SET_ONLY["ops"]}, conn=conn)
    got = _post(client)
    assert got["state"] == "ready"
    plan = got["plan"]
    assert all("images" not in c for c in seq.calls)
    assert plan["reference_unseen"] == "unsupported"
    for k in ("reference", "reference_sent", "screenshots_sent"):
        assert k not in plan
    assert plan["ops"] == SET_ONLY["ops"]  # 照文字指令照常出方案


def test_a_rejected_image_request_is_resent_without_the_image_and_reported(rig):
    _m, client, _tmp, use = rig
    seq = use(_rejected, SET_ONLY)
    plan = _post(client)["plan"]
    assert "images" in seq.calls[0] and "images" not in seq.calls[1]
    assert plan["reference_unseen"] == "rejected"
    assert "reference" not in plan and "reference_sent" not in plan


@pytest.mark.parametrize(
    ("ref", "reason"),
    [
        ({"data_base64": "不是 base64!!"}, "unreadable"),
        ({"data_base64": _b64(b"not an image at all")}, "unreadable"),
        ({"data_base64": "A" * (ri.MAX_BYTES * 4 // 3 + 4000)}, "too_large"),
    ],
)
def test_an_unusable_image_is_a_note_not_a_failure(rig, ref, reason):
    _m, client, _tmp, use = rig
    seq = use(SET_ONLY)
    got = _post(client, reference=ref)
    assert got["state"] == "ready" and got["plan"]["reference_unseen"] == reason
    assert "images" not in seq.calls[0]


@pytest.mark.parametrize("bad", ["x", 3, {"data_base64": 3}, {"path": "/etc/passwd"}])
def test_bad_reference_shapes_are_a_stable_400(env, bad):
    _m, client, *_ = env
    r = client.post(
        "/api/vector-edit/plan",
        json={"canvas": _canvas(), "instruction": "画", "reference": bad},
    )
    assert r.status_code == 400 and r.get_json()["code"] == "invalid_change_plan"


# ------------------------------------------------------------------ 交付说明：照实、保守


def test_missing_or_broken_coverage_falls_back_to_a_conservative_note(rig):
    _m, client, _tmp, use = rig
    bad = {**SECOND, "coverage": [{"part": "膜", "status": "replicated"}]}  # 少交代「受体」
    use(FIRST, bad)
    plan = _post(client)["plan"]
    ref = plan["reference"]
    assert ref["coverage_verified"] is False and ref["replicated"] == 0
    assert "没有对照参考图逐项核对" in ref["honesty_note"]
    assert "都画出来了" not in ref["honesty_note"]


def test_a_revision_that_is_not_adopted_never_borrows_its_coverage(rig):
    _m, client, _tmp, use = rig
    # 第二轮补丁更差（多一个必不过的补丁）→ 用第一版；第二轮的 coverage 说的是另一版，不能拿来当第一版的交代
    worse = {
        "ops": [ADD1, {"op": "set", "id": "t_user0001", "set": {"sizePt": 8}}],
        "coverage": COVERAGE,
        "unhandled": [],
    }
    seq = use(FIRST, worse)
    plan = _post(client)["plan"]
    if plan["review"]["version"] == "first":
        assert plan["reference"]["coverage_verified"] is False
    assert len(seq.calls) == 2


def test_no_outline_means_no_delivery_note_but_still_a_plan(rig):
    _m, client, _tmp, use = rig
    use(
        {"ops": [ADD1], "outline": {"parts": []}, "unhandled": []}, {"ops": [ADD1], "unhandled": []}
    )
    plan = _post(client)["plan"]
    assert plan["reference_sent"] is True and plan["reference"] == {"outline": None}


# ------------------------------------------------------------------ 只在内存


def test_the_reference_never_touches_disk_and_is_dropped_when_the_task_ends(rig):
    _m, client, tmp, use = rig
    use(FIRST, SECOND)
    before = sorted(p.name for p in tmp.rglob("*"))
    _post(client)
    after = sorted(p.name for p in tmp.rglob("*"))
    assert [n for n in after if n not in before] == []
    # 任务收尾：账本里不再留着参考图（不等闲置过期）
    keys = [k for k in ds._ledgers if k[1] == dr.FIGURE]  # noqa: SLF001
    assert keys and all(ds.get_reference(k) is None for k in keys)


# ------------------------------------------------------------------ 纯逻辑


def test_review_block_has_the_reference_variant_only_when_asked():
    plan = {"ok": True, "checks": []}
    plain = dr.review_block([ADD1], plan, True)
    assert "对照参考图" not in plain and "<outline>" not in plain
    ref = dr.review_block([ADD1], plan, True, None, {"png": b"x"}, OUTLINE, True)
    assert "左边是用户给的参考图" in ref and "<outline>" in ref and "coverage" in ref
    only = dr.review_block([ADD1], plan, True, None, {"png": b"x"}, OUTLINE, False)
    assert "没有改后画布的截图" in only


def test_uses_pro_parts_and_delivery_edition():
    assert dr.uses_pro_parts([{"op": "add", "items": [{"kind": "glyph", "name": "m"}]}]) is True
    assert dr.uses_pro_parts([ADD1]) is False
    free = dr.delivery(OUTLINE, COVERAGE, [ADD1], licensed=False)
    assert free["edition"]["used_pro_parts"] is False and free["edition"]["licensed"] is False
    pro = dr.delivery(OUTLINE, COVERAGE, [{"op": "add", "items": [{"recipe": {}}]}], licensed=True)
    assert pro["edition"]["used_pro_parts"] is True


def test_validate_ops_keeps_a_valid_outline_and_drops_a_broken_one_quietly():
    c = _canvas()
    ok = vp.validate_ops(
        {"ops": [], "unhandled": [], "outline": OUTLINE, "coverage": COVERAGE},
        c,
        "x",
        None,
        None,
        True,
    )
    assert ok["outline"]["parts"][0]["name"] == "膜" and len(ok["coverage"]) == 2
    bad = vp.validate_ops(
        {"ops": [], "unhandled": [], "outline": {"parts": [{"nope": 1}]}}, c, "x", None, None, True
    )
    assert "outline" not in bad and bad["outline_problems"]
    # 没有参考图时模型自己写的 outline / coverage 一概不看
    none = vp.validate_ops(
        {"ops": [], "unhandled": [], "outline": OUTLINE, "coverage": COVERAGE}, c, "x"
    )
    assert "outline" not in none and "coverage" not in none


def test_frame_palette_guidance_is_in_the_reference_block():
    block = vp.reference_block()
    assert (
        "keep_reference_palette" in block and "tokens.values" in block and "没有看到附图" in block
    )
    assert (
        "缺省照搬" in block and "keep_reference_palette: false" in block
    )  # 缺省照搬参考图配色，写 false 才统一画布
    assert copy.deepcopy(block) == block


# ------------------------------------------------------------------ 对照轮里有操作被丢掉：不采信它的逐项交代


GLYPH_ADD = {
    "op": "add",
    "items": [{"kind": "glyph", "name": "m", "glyph": "membrane", "at_mm": [10, 20]}],
}
ALL_DONE = [{"part": "膜", "status": "replicated"}, {"part": "受体", "status": "replicated"}]


def test_a_dropped_op_in_the_review_round_voids_the_models_coverage(rig, monkeypatch):
    from tavotto.engine import license as engine_license

    monkeypatch.setattr(
        engine_license, "has", lambda feature: False
    )  # 未授权：glyph 那条会被丢进 unhandled（pro_required）
    _m, client, _tmp, use = rig
    # A：过滤后与第一版相同——不是「模型确认没变」，不能带回它的逐项交代
    use(FIRST, {"ops": [ADD1, GLYPH_ADD], "coverage": ALL_DONE, "unhandled": []})
    a = _post(client)["plan"]
    assert a["review"]["reason"] == "revise_dropped" and a["review"]["version"] == "first"
    assert a["reference"]["coverage_verified"] is False
    assert a["reference"]["replicated"] == 0 and "都画出来了" not in a["reference"]["honesty_note"]
    assert (
        any(u.get("code") == "pro_required" for u in a["unhandled"]) is False
    )  # 用的是第一版，第一版没有这条
    # B：部分修订（留下的那条与第一版不同）——同样不采信它说「全都复刻了」
    use(FIRST, {"ops": [ADD2, GLYPH_ADD], "coverage": ALL_DONE, "unhandled": []})
    b = _post(client)["plan"]
    assert b["reference"]["coverage_verified"] is False and b["reference"]["replicated"] == 0
    assert any(u.get("code") == "pro_required" for u in b["unhandled"])


def test_the_models_own_unhandled_reasons_are_not_dropped_ops(rig):
    _m, client, _tmp, use = rig
    use(FIRST, {**SECOND, "unhandled": [{"reason": "细胞核画不出来"}]})
    plan = _post(client)["plan"]
    assert plan["reference"]["coverage_verified"] is True and plan["review"]["version"] == "revised"


def test_a_drop_without_a_code_is_still_a_drop_judged_by_count(monkeypatch):
    # 模拟「以后新增的丢弃途径」：条目被丢了、`unhandled` 里却没有码——靠条数（给出 2 条、留下 1 条）仍判为不采信
    c = _canvas()
    bad = {"op": "set", "id": "没有这个", "set": {"sizePt": 9}}
    monkeypatch.setattr(vp, "_dropped", lambda i, op, exc: {"reason": "没带码的丢弃"})
    out = vp.validate_ops({"ops": [ADD1, bad], "unhandled": []}, c, "x", None, None, True)
    assert out["ops"] == [ADD1] and out["ops_proposed"] == 2
    assert not any(u.get("code") for u in out["unhandled"])
    assert "ops_proposed" not in vp.validate_ops({"ops": [ADD1], "unhandled": []}, c, "x")


def test_run_voids_coverage_when_fewer_ops_came_back_than_were_proposed_even_without_codes():
    from test_drawing_review import KEY, Rig

    class Dropping(Rig):
        def ask(self, text, images, sent):
            self.asked.append((text, images))
            sent.append(True)
            # 给出 2 条、只留下 1 条，`unhandled` 里没有任何带码的条目
            return {"ops": [ADD2], "unhandled": [], "ops_proposed": 2, "coverage": ALL_DONE}

    rig = Dropping(plan2={"ok": True, "checks": []})
    ds.reset()
    out = dr.run(
        key=KEY,
        canvas={"id": "c1", "page": {"w": 100, "h": 60}, "objects": []},
        ops=[ADD1],
        unhandled=[],
        first_plan={"ok": True, "checks": []},
        ask=rig.ask,
        plan_fn=rig.plan_fn,
        render=rig.render,
        reference={"png": _png(60, 40)},
        outline=OUTLINE,
        reference_sent_first=True,
    )
    assert "coverage" not in out  # 不采信：交付说明走保守口径
    assert (
        dr.delivery(OUTLINE, out.get("coverage"), out["ops"], licensed=False)["coverage_verified"]
        is False
    )

    # 反证的另一面：条数对得上、也没有码，才采信
    class Whole(Dropping):
        def ask(self, text, images, sent):
            sent.append(True)
            return {"ops": [ADD2], "unhandled": [], "ops_proposed": 1, "coverage": ALL_DONE}

    ds.reset()
    ok = dr.run(
        key=KEY,
        canvas={"id": "c1", "page": {"w": 100, "h": 60}, "objects": []},
        ops=[ADD1],
        unhandled=[],
        first_plan={"ok": True, "checks": []},
        ask=Whole(plan2={"ok": True, "checks": []}).ask,
        plan_fn=rig.plan_fn,
        render=rig.render,
        reference={"png": _png(60, 40)},
        outline=OUTLINE,
        reference_sent_first=True,
    )
    assert ok["coverage"] == ALL_DONE
