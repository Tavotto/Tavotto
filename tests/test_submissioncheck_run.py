"""投稿核对的编排 `run()`（ADR 0216 §九）：假渲染器按覆盖改字号 / 字体 / 图幅，specfix 事务是真的。"""

from __future__ import annotations

import copy

import pytest

from tavotto.engine import license as engine_license, submissioncheck as sc
from test_submissioncheck_plan import _manifest


@pytest.fixture(autouse=True)
def licensed(monkeypatch):
    monkeypatch.setattr(engine_license, "has", lambda feature: feature == sc.FEATURE)


def _fake_render(base_manifest):
    calls = []

    def render(patches):
        calls.append(list(patches))
        m = copy.deepcopy(base_manifest)
        by_gid = {e["gid"]: e for e in m["elements"]}
        for p in patches:
            if p["gid"] == "figure" and p["prop"] == "size_mm":
                m["size_mm"] = list(p["value"])
                continue
            el = by_gid.get(p["gid"])
            if el is None:
                continue
            for f in el.get("editable") or []:
                if f["prop"] == p["prop"]:
                    f["value"] = p["value"]
                    break
            else:
                el.setdefault("editable", []).append({"prop": p["prop"], "value": p["value"]})
        return {"manifest": m}

    render.calls = calls
    return render


def _canvas(manifest=None, box=None, page=None):
    m = manifest or _manifest()
    w, h = m["size_mm"]
    fig = sc.Figure(
        key="p1", rel_id="fig_a.py", base=[], box=box or [0, 0, w, h], render=_fake_render(m)
    )
    return sc.Canvas(key="L1", page=page or {"w": w, "h": h}, figures=[fig], only_figure=True)


PROFILE = {
    "severity": {},
    "min_effective_font_size_pt": 5,
    "absolute_min_font_size_pt": 4,
    "font_family": {"latin": "Arial", "latin_accepted": ["Arial"]},
}


def _solver_with(make):
    seen = {}

    def solver(payload):
        seen["payload"] = payload
        return make(payload)

    solver.seen = seen
    return solver


def _row_ref(payload, check, value):
    return next(
        r["ref"] for r in payload["requirements"] if r["check"] == check and r["value"] == value
    )


def test_judged_width_lands_by_itself_and_unaccepted_confirm_does_not():
    m = _manifest()
    m["size_mm"] = [81.3, 54.8]
    c = _canvas(m)

    def make(payload):
        width = _row_ref(payload, "width_final", 89)
        fmax = _row_ref(payload, "font_size_max", 7)
        body = [
            t["ref"]
            for t in payload["canvases"][0]["texts"]
            if t["size_pt"] > 7 and not t["panel_label"]
        ]
        return {
            "requirements": [
                {
                    "ref": width,
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o1"]}],
                },
                {
                    "ref": fmax,
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o2"]}],
                },
            ],
            "ops": [
                {"ref": "o1", "op": "canvas.width", "canvas": "c1", "width_mm": 89},
                {"ref": "o2", "op": "text.size", "canvas": "c1", "texts": body, "size_pt": 7},
            ],
        }

    out = sc.run([c], journal_id="nature", profile=PROFILE, solver=_solver_with(make))
    (canvas,) = out["canvases"]
    assert canvas["page"]["w"] == 89
    patches = canvas["figures"][0]["patches"]
    assert {"gid": "figure", "prop": "size_mm", "value": [89.0, pytest.approx(60.0, abs=0.01)]} in [
        {**p, "value": [p["value"][0], pytest.approx(p["value"][1], abs=0.01)]}
        if p["prop"] == "size_mm"
        else p
        for p in patches
    ]
    assert not any(p["prop"] == "fontsize" for p in patches)  # 7 pt 上限是 confirm，没点就不改
    by_id = {r["id"]: r for r in out["requirements"]}
    assert by_id["v1:page_columns#single"]["state"] == "fixed"
    assert by_id["v1:max_font_size_pt"]["state"] == "fixable"


def test_accepted_max_size_shrinks_body_text_but_never_panel_labels():
    c = _canvas()

    def make(payload):
        fmax = _row_ref(payload, "font_size_max", 7)
        texts = payload["canvases"][0]["texts"]
        body = [t["ref"] for t in texts if t["size_pt"] > 7 and not t["panel_label"]]
        return {
            "requirements": [
                {
                    "ref": fmax,
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o1"]}],
                }
            ],
            "ops": [{"ref": "o1", "op": "text.size", "canvas": "c1", "texts": body, "size_pt": 7}],
        }

    out = sc.run(
        [c],
        journal_id="nature",
        profile=PROFILE,
        accept=["v1:max_font_size_pt"],
        solver=_solver_with(make),
    )
    patches = out["canvases"][0]["figures"][0]["patches"]
    touched = {p["gid"] for p in patches if p["prop"] == "fontsize"}
    assert "axes_0.xlabel" in touched
    assert not touched & {"text_0", "text_1"}  # 分图标签一个字号都不动
    by_id = {r["id"]: r for r in out["requirements"]}
    assert by_id["v1:max_font_size_pt"]["state"] == "fixed"
    assert by_id["v1:max_font_size_pt"]["per_canvas"] == [{"canvas": "L1", "state": "fixed"}]


def test_sidecar_never_sees_text_content_quotes_or_paths():
    c = _canvas()
    solver = _solver_with(lambda p: {"requirements": [], "ops": []})
    sc.run([c], journal_id="nature", profile=PROFILE, solver=solver)
    import json

    blob = json.dumps(solver.seen["payload"], ensure_ascii=False)
    for leak in ("Time", "fig_a.py", "nature.com", "Maximum text size", "snapshots/"):
        assert leak not in blob


def test_invalid_component_result_raises_and_changes_nothing():
    c = _canvas()
    with pytest.raises(sc.SubmissionCheckError) as e:
        sc.run(
            [c],
            journal_id="nature",
            profile=PROFILE,
            solver=lambda p: {"requirements": 12},
        )
    assert e.value.code == "invalid_plan"


def test_not_licensed_is_refused_before_any_render(monkeypatch):
    monkeypatch.setattr(engine_license, "has", lambda feature: False)
    c = _canvas()
    with pytest.raises(sc.SubmissionCheckError) as e:
        sc.run([c], journal_id="nature", profile=PROFILE, solver=lambda p: {})
    assert e.value.code == "not_licensed"
    assert c.figures[0].render.calls == []


# --------------------------------------------------------------------------- 真链路：真 matplotlib、真 worker
def test_real_worker_width_then_accepted_max_size(tmp_path, monkeypatch):
    """81 mm 宽、刻度与轴标题 8–9 pt 的图：判过的栏宽自动改到 89 mm；点了 7 pt 上限后正文缩到 ≤ 7 pt，
    改完对真实渲染重新量过（不信组件给的数）。"""
    test_specfix_real = pytest.importorskip("test_specfix_real")
    if test_specfix_real.WORKER_PY is None:
        pytest.skip("没有带科学栈的解释器")
    proc, render = test_specfix_real._spawn_render(
        tmp_path, test_specfix_real.SCRIPT.replace("80 / 25.4", "81 / 25.4"), "Kin"
    )
    try:
        b0 = render([])["manifest"]
        w, h = b0["size_mm"]
        fig = sc.Figure(key="p1", rel_id="fig.py", base=[], box=[0, 0, w, h], render=render)
        c = sc.Canvas(key="L1", page={"w": w, "h": h}, figures=[fig], only_figure=True)

        def make(payload):
            width = _row_ref(payload, "width_final", 89)
            fmax = _row_ref(payload, "font_size_max", 7)
            body = [
                t["ref"]
                for t in payload["canvases"][0]["texts"]
                if t["size_pt"] > 7 and not t["panel_label"] and t["editable"]
            ]
            return {
                "requirements": [
                    {
                        "ref": width,
                        "state": "fixable",
                        "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o1"]}],
                    },
                    {
                        "ref": fmax,
                        "state": "fixable",
                        "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o2"]}],
                    },
                ],
                "ops": [
                    {"ref": "o1", "op": "canvas.width", "canvas": "c1", "width_mm": 89},
                    {"ref": "o2", "op": "text.size", "canvas": "c1", "texts": body, "size_pt": 7},
                ],
            }

        out = sc.run(
            [c],
            journal_id="nature",
            profile=PROFILE,
            accept=["v1:max_font_size_pt"],
            solver=_solver_with(make),
        )
        patches = out["canvases"][0]["figures"][0]["patches"]
        final = render(patches)["manifest"]
        assert final["size_mm"][0] == pytest.approx(89, abs=0.5)
        texts, _, _ = sc.measure_figure(final, 1.0, "x")
        assert max(t["size_pt"] for t in texts) <= 7.05
        by_id = {r["id"]: r for r in out["requirements"]}
        assert by_id["v1:page_columns#single"]["state"] == "fixed"
        assert by_id["v1:max_font_size_pt"]["state"] == "fixed"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def _one_op(check, value, op, state="fixable"):
    def make(payload):
        ref = _row_ref(payload, check, value)
        texts = payload["canvases"][0]["texts"]
        body = [t["ref"] for t in texts if t["editable"] and not t["panel_label"]]
        o = {"ref": "o1", "canvas": "c1", **op}
        if o["op"] != "canvas.width":
            o["texts"] = body
        return {
            "requirements": [
                {
                    "ref": ref,
                    "state": state,
                    "per_canvas": [{"canvas": "c1", "state": state, "ops": ["o1"]}],
                }
            ],
            "ops": [o],
        }

    return make


def test_a_clicked_fix_that_did_not_take_goes_back_to_confirm(monkeypatch):
    from tavotto.engine import specfix

    monkeypatch.setattr(specfix, "transaction", lambda *a, **k: {"ok": False, "patches": []})
    out = sc.run(
        [_canvas()],
        journal_id="nature",
        profile=PROFILE,
        accept=["v1:max_font_size_pt"],
        solver=_solver_with(_one_op("font_size_max", 7, {"op": "text.size", "size_pt": 7})),
    )
    by_id = {r["id"]: r for r in out["requirements"]}
    assert by_id["v1:max_font_size_pt"]["state"] == "confirm"  # 不再给「可一键改」的按钮
    assert out["canvases"][0]["figures"][0]["patches"] == []


def test_ops_keep_their_gids_when_remeasuring_renumbers_texts():
    """改宽度后多出一个刻度文字：后面的字号操作仍落在原来那几个 gid 上（不按重编后的短号找）。"""
    m = _manifest()
    m["size_mm"] = [81.3, 54.8]
    base_render = _fake_render(m)

    def render(patches):
        resp = base_render(patches)
        if any(p["prop"] == "size_mm" for p in patches):
            from test_submissioncheck_plan import _text

            resp["manifest"]["elements"].insert(3, _text("axes_0.ticks2", "ticks", 9))
        return resp

    render.calls = base_render.calls
    fig = sc.Figure(key="p1", rel_id="f.py", base=[], box=[0, 0, 81.3, 54.8], render=render)
    c = sc.Canvas(key="L1", page={"w": 81.3, "h": 54.8}, figures=[fig], only_figure=True)

    def make(payload):
        width = _row_ref(payload, "width_final", 89)
        fmax = _row_ref(payload, "font_size_max", 7)
        (xlabel,) = [t["ref"] for t in payload["canvases"][0]["texts"] if t["role"] == "xlabel"]
        return {
            "requirements": [
                {
                    "ref": width,
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o1"]}],
                },
                {
                    "ref": fmax,
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o2"]}],
                },
            ],
            "ops": [
                {"ref": "o1", "op": "canvas.width", "canvas": "c1", "width_mm": 89},
                {"ref": "o2", "op": "text.size", "canvas": "c1", "texts": [xlabel], "size_pt": 7},
            ],
        }

    out = sc.run(
        [c],
        journal_id="nature",
        profile=PROFILE,
        accept=["v1:max_font_size_pt"],
        solver=_solver_with(make),
    )
    sized = {
        p["gid"] for p in out["canvases"][0]["figures"][0]["patches"] if p["prop"] == "fontsize"
    }
    assert sized == {"axes_0.xlabel"}


def test_a_judged_row_that_no_longer_holds_after_resizing_is_not_pass():
    """组件说 300 dpi / 字号「符合」也不算数：最终画布上预检还报，就退回 confirm。"""
    m = _manifest()
    m["size_mm"] = [81.3, 54.8]
    c = _canvas(m)
    prof = {**PROFILE, "min_effective_font_size_pt": 9, "severity": {"font-too-small": "warn"}}

    def make(payload):
        ref = next(
            r["ref"]
            for r in payload["requirements"]
            if r["source_state"] == "preflight" and r["check"] == "raster_dpi_min"
        )
        width = _row_ref(payload, "width_final", 89)
        return {
            "requirements": [
                {"ref": ref, "state": "pass", "per_canvas": [{"canvas": "c1", "state": "pass"}]},
                {"ref": width, "state": "pass", "per_canvas": [{"canvas": "c1", "state": "pass"}]},
            ],
            "ops": [],
        }

    out = sc.run([c], journal_id="nature", profile=prof, solver=_solver_with(make))
    by_id = {r["id"]: r for r in out["requirements"]}
    # 81.3 mm 不等于 89：组件说 pass 也退回 confirm
    assert by_id["v1:page_columns#single"]["state"] == "confirm"
    # 300 dpi 这张图没有位图，预检不报 → 重新判过仍符合
    assert by_id["v1:min_raster_dpi"]["state"] == "pass"


def test_a_canvas_that_cannot_render_is_skipped_and_the_others_go_on():
    good = _canvas()

    def broken(patches):
        raise RuntimeError("script error")

    bad = sc.Canvas(
        key="L2",
        page={"w": 89, "h": 60},
        figures=[sc.Figure(key="p9", rel_id="bad.py", base=[], box=[0, 0, 89, 60], render=broken)],
    )
    out = sc.run(
        [bad, good],
        journal_id="nature",
        profile=PROFILE,
        solver=lambda p: {"requirements": [], "ops": []},
    )
    assert out["skipped"] == [{"key": "L2", "reason": "render_failed"}]
    assert [c["key"] for c in out["canvases"]] == ["L1"]


def test_width_is_not_adjustable_when_the_canvas_holds_other_objects_or_is_scaled():
    seen = _solver_with(lambda p: {"requirements": [], "ops": []})
    c = _canvas()
    c.only_figure = False
    sc.run([c], journal_id="nature", profile=PROFILE, solver=seen)
    assert seen.seen["payload"]["canvases"][0]["width_adjustable"] is False
    c = _canvas(box=[0, 0, 178, 120], page={"w": 178, "h": 120})  # 89 mm 的图放大一倍显示
    sc.run([c], journal_id="nature", profile=PROFILE, solver=seen)
    assert seen.seen["payload"]["canvases"][0]["width_adjustable"] is False


def test_partial_fix_keeps_the_change_but_the_row_stays_in_confirm():
    """两处轴标题都是 9 pt，组件只给横轴一条操作：横轴改到 7 pt 并保留，但纵轴仍 9 pt——这一项不算已修复。"""
    from test_submissioncheck_plan import _text

    m = _manifest()
    m["elements"] = [e for e in m["elements"] if e["gid"] != "axes_0.ticks"]
    m["elements"][3] = _text("axes_0.xlabel", "xlabel", 9, "Time")
    m["elements"].insert(4, _text("axes_0.ylabel", "ylabel", 9, "Signal"))
    c = _canvas(m)

    def make(payload):
        fmax = _row_ref(payload, "font_size_max", 7)
        (xlabel,) = [t["ref"] for t in payload["canvases"][0]["texts"] if t["role"] == "xlabel"]
        return {
            "requirements": [
                {
                    "ref": fmax,
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o1"]}],
                }
            ],
            "ops": [
                {"ref": "o1", "op": "text.size", "canvas": "c1", "texts": [xlabel], "size_pt": 7}
            ],
        }

    out = sc.run(
        [c],
        journal_id="nature",
        profile=PROFILE,
        accept=["v1:max_font_size_pt"],
        solver=_solver_with(make),
    )
    patches = out["canvases"][0]["figures"][0]["patches"]
    assert {p["gid"] for p in patches if p["prop"] == "fontsize"} == {"axes_0.xlabel"}  # 改了的保留
    by_id = {r["id"]: r for r in out["requirements"]}
    assert by_id["v1:max_font_size_pt"]["state"] == "confirm"
    assert by_id["v1:max_font_size_pt"]["per_canvas"] == [{"canvas": "L1", "state": "confirm"}]


def test_read_only_canvas_text_over_the_limit_keeps_the_row_in_confirm():
    c = _canvas()
    c.canvas_texts = [{"size_pt": 10, "panel_label": False}]  # 画布上手加的文字框：改不了

    def make(payload):
        fmax = _row_ref(payload, "font_size_max", 7)
        texts = payload["canvases"][0]["texts"]
        body = [t["ref"] for t in texts if t["editable"] and not t["panel_label"]]
        return {
            "requirements": [
                {
                    "ref": fmax,
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o1"]}],
                }
            ],
            "ops": [{"ref": "o1", "op": "text.size", "canvas": "c1", "texts": body, "size_pt": 7}],
        }

    out = sc.run(
        [c],
        journal_id="nature",
        profile=PROFILE,
        accept=["v1:max_font_size_pt"],
        solver=_solver_with(make),
    )
    by_id = {r["id"]: r for r in out["requirements"]}
    assert by_id["v1:max_font_size_pt"]["state"] == "confirm"


def _columns_solver(state):
    """单栏 89 / 双栏 183 两档：已经对上的那档 pass、另一档 not_applicable；都没对上就两档都 choose。"""

    def make(payload):
        canvas = payload["canvases"][0]
        reqs, ops = [], []
        for value in (89, 183):
            ref = _row_ref(payload, "width_final", value)
            if state == "matched":
                st = "pass" if abs(canvas["width_mm"] - value) <= 0.5 else "not_applicable"
                reqs.append(
                    {"ref": ref, "state": st, "per_canvas": [{"canvas": "c1", "state": st}]}
                )
                continue
            oref = f"o{value}"
            ops.append({"ref": oref, "op": "canvas.width", "canvas": "c1", "width_mm": value})
            reqs.append(
                {
                    "ref": ref,
                    "state": "choose",
                    "per_canvas": [{"canvas": "c1", "state": "choose", "ops": [oref]}],
                }
            )
        return {"requirements": reqs, "ops": ops}

    return _solver_with(make)


def test_a_figure_already_at_single_column_does_not_ask_about_double():
    """栏宽几档互为备选：图已经是 89 mm，183 那条是「不适用」，不进「需要你确认」。"""
    m = _manifest()
    m["size_mm"] = [89.0, 60.0]
    out = sc.run(
        [_canvas(m)], journal_id="nature", profile=PROFILE, solver=_columns_solver("matched")
    )
    by_id = {r["id"]: r for r in out["requirements"]}
    assert by_id["v1:page_columns#single"]["state"] == "pass"
    assert by_id["v1:page_columns#double"]["state"] == "not_applicable"


def test_choosing_single_column_settles_the_double_column_row():
    """81.3 mm 两档都要选；点了单栏，落成 89 mm 后双栏那条不再给按钮。"""
    m = _manifest()
    m["size_mm"] = [81.3, 54.8]
    out = sc.run(
        [_canvas(m)],
        journal_id="nature",
        profile=PROFILE,
        accept=["v1:page_columns#single"],
        solver=_columns_solver("choose"),
    )
    assert out["canvases"][0]["page"]["w"] == 89
    by_id = {r["id"]: r for r in out["requirements"]}
    assert by_id["v1:page_columns#single"]["state"] == "fixed"
    assert by_id["v1:page_columns#double"]["state"] == "not_applicable"


def test_without_a_choice_both_columns_stay_to_choose():
    m = _manifest()
    m["size_mm"] = [81.3, 54.8]
    out = sc.run(
        [_canvas(m)], journal_id="nature", profile=PROFILE, solver=_columns_solver("choose")
    )
    assert out["canvases"][0]["page"]["w"] == 81.3
    by_id = {r["id"]: r for r in out["requirements"]}
    assert by_id["v1:page_columns#single"]["state"] == "choose"
    assert by_id["v1:page_columns#double"]["state"] == "choose"


def test_accepting_both_columns_at_once_changes_neither():
    """组头「全部处理」把单栏、双栏都点了：一块画布只能是一档宽度，两条都留在「要你选」，图幅不动。"""
    m = _manifest()
    m["size_mm"] = [81.3, 54.8]
    out = sc.run(
        [_canvas(m)],
        journal_id="nature",
        profile=PROFILE,
        accept=["v1:page_columns#single", "v1:page_columns#double"],
        solver=_columns_solver("choose"),
    )
    assert out["canvases"][0]["page"]["w"] == 81.3
    assert not out["canvases"][0]["figures"][0]["patches"]
    by_id = {r["id"]: r for r in out["requirements"]}
    assert by_id["v1:page_columns#single"]["state"] == "choose"
    assert by_id["v1:page_columns#double"]["state"] == "choose"


def test_two_rows_for_the_same_limit_are_both_fixed_by_one_change():
    """同一个 7 pt 上限在原文里记了两条（「all other text」与「Maximum text size」）：第一条改完，第二条已经成立，
    算改成了，不因为 specfix 这次没东西可改就退回 confirm。"""
    from test_submissioncheck import _bundle, _fact

    bundle = _bundle(
        _fact("a", "font_size", "lte", 7, "pt", conditions={"text_role": "other_text"}),
        _fact("b", "font_size", "lte", 7, "pt", condition_text="Maximum text size"),
    )
    m = _manifest()
    c = _canvas(m)

    def make(payload):
        texts = payload["canvases"][0]["texts"]
        body = [t["ref"] for t in texts if t["size_pt"] > 7 and not t["panel_label"]]
        reqs, ops = [], []
        for i, r in enumerate(x for x in payload["requirements"] if x["check"] == "font_size_max"):
            ops.append(
                {"ref": f"o{i}", "op": "text.size", "canvas": "c1", "texts": body, "size_pt": 7}
            )
            reqs.append(
                {
                    "ref": r["ref"],
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": [f"o{i}"]}],
                }
            )
        assert len(reqs) == 2 and body
        return {"requirements": reqs, "ops": ops}

    out = sc.run(
        [c],
        journal_id="nature",
        profile=PROFILE,
        accept=["v2:a", "v2:b"],
        solver=_solver_with(make),
        bundle=bundle,
    )
    states = {r["id"]: r["state"] for r in out["requirements"]}
    assert states["v2:a"] == "fixed" and states["v2:b"] == "fixed"


def _two_choosing_canvases():
    out = []
    for key in ("L1", "L2"):
        m = _manifest()
        m["size_mm"] = [81.3, 54.8]
        c = _canvas(m)
        c.key = key
        c.figures[0].key = f"p-{key}"
        c.figures[0].rel_id = f"fig_{key}.py"
        out.append(c)
    return out


def _choose_everywhere(payload):
    reqs, ops = [], []
    for value in (89, 183):
        ref = _row_ref(payload, "width_final", value)
        per = []
        for c in payload["canvases"]:
            oref = f"o{value}{c['ref']}"
            ops.append({"ref": oref, "op": "canvas.width", "canvas": c["ref"], "width_mm": value})
            per.append({"canvas": c["ref"], "state": "choose", "ops": [oref]})
        reqs.append({"ref": ref, "state": "choose", "per_canvas": per})
    return {"requirements": reqs, "ops": ops}


def test_choosing_a_column_for_one_figure_leaves_the_other_figure_to_choose():
    """「图 1 放单栏」只改图 1：`<稳定 id>@<画布 key>`，不连带别的也要选栏的图。"""
    out = sc.run(
        _two_choosing_canvases(),
        journal_id="nature",
        profile=PROFILE,
        accept=["v1:page_columns#single@L1"],
        solver=_solver_with(_choose_everywhere),
    )
    widths = {c["key"]: c["page"]["w"] for c in out["canvases"]}
    assert widths == {"L1": 89, "L2": 81.3}
    single = next(r for r in out["requirements"] if r["id"] == "v1:page_columns#single")
    per = {pc["canvas"]: pc for pc in single["per_canvas"]}
    assert per["L1"]["state"] == "fixed" and "target" not in per["L1"]
    # 还没选的那张图带着按钮上要的目标值
    assert per["L2"] == {
        "canvas": "L2",
        "state": "choose",
        "target": {"op": "canvas.width", "width_mm": 89},
    }


def test_a_scoped_accept_for_an_unknown_canvas_changes_nothing():
    out = sc.run(
        _two_choosing_canvases(),
        journal_id="nature",
        profile=PROFILE,
        accept=["v1:page_columns#single@L9"],
        solver=_solver_with(_choose_everywhere),
    )
    assert {c["page"]["w"] for c in out["canvases"]} == {81.3}


def _with_lines(*widths):
    m = _manifest()
    for i, w in enumerate(widths):
        m["elements"].append(
            {
                "gid": f"axes_0.line_{i}",
                "role": "line",
                "bbox": [0.2, 0.2, 0.2, 0.2],
                "editable": [
                    {"prop": "linewidth", "value": w},
                    {"prop": "linestyle", "value": "-"},
                ],
            }
        )
    return m


def test_the_thinnest_data_line_is_measured_and_a_clicked_thicken_lands_only_on_thin_lines():
    """数据线宽：组件拿到画布上最细数据线的页面 pt；点了「加粗到 0.5 pt」只改细的那根，粗的不动，改完重新量。"""
    from test_submissioncheck import _bundle, _fact

    bundle = _bundle(_fact("lw", "min_line_width", "gte", 0.5, "pt"))
    c = _canvas(_with_lines(0.3, 1.0))

    def make(payload):
        (canvas,) = payload["canvases"]
        assert canvas["line_width_min_pt"] == pytest.approx(0.3)
        ref = next(r["ref"] for r in payload["requirements"] if r["check"] == "line_width_min")
        return {
            "requirements": [
                {
                    "ref": ref,
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o1"]}],
                }
            ],
            "ops": [{"ref": "o1", "op": "line.width", "canvas": "c1", "width_pt": 0.5}],
        }

    out = sc.run(
        [c],
        journal_id="nature",
        profile=PROFILE,
        accept=["v2:lw"],
        solver=_solver_with(make),
        bundle=bundle,
    )
    patches = out["canvases"][0]["figures"][0]["patches"]
    assert {"gid": "axes_0.line_0", "prop": "linewidth", "value": 0.5} in patches
    assert not any(p["gid"] == "axes_0.line_1" for p in patches)
    assert {r["id"]: r["state"] for r in out["requirements"]}["v2:lw"] == "fixed"


def test_a_line_op_below_the_requirement_is_rejected():
    from test_submissioncheck import _bundle, _fact

    bundle = _bundle(_fact("lw", "min_line_width", "gte", 0.5, "pt"))

    def make(payload):
        ref = next(r["ref"] for r in payload["requirements"] if r["check"] == "line_width_min")
        return {
            "requirements": [
                {
                    "ref": ref,
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o1"]}],
                }
            ],
            "ops": [{"ref": "o1", "op": "line.width", "canvas": "c1", "width_pt": 0.2}],
        }

    with pytest.raises(sc.SubmissionCheckError, match="invalid_plan"):
        sc.run(
            [_canvas(_with_lines(0.3))],
            journal_id="nature",
            profile=PROFILE,
            solver=_solver_with(make),
            bundle=bundle,
        )


def test_the_same_figure_on_two_canvases_is_checked_on_both_with_its_own_overrides():
    """同一张图摆在两块画布上：共用一个渲染（同一个 worker），各处按各自的覆盖量、各自改、各自回。"""
    m = _manifest()
    m["size_mm"] = [81.3, 54.8]
    shared = _fake_render(m)
    canvases = []
    for key, box in (("L1", [0, 0, 81.3, 54.8]), ("L2", [0, 0, 162.6, 109.6])):
        fig = sc.Figure(key=f"p-{key}", rel_id="fig_a.py", base=[], box=box, render=shared)
        canvases.append(
            sc.Canvas(key=key, page={"w": box[2], "h": box[3]}, figures=[fig], only_figure=True)
        )

    def make(payload):
        assert [c["width_adjustable"] for c in payload["canvases"]] == [
            True,
            False,
        ]  # L2 按 2 倍显示
        width = _row_ref(payload, "width_final", 89)
        return {
            "requirements": [
                {
                    "ref": width,
                    "state": "fixable",
                    "per_canvas": [{"canvas": "c1", "state": "fixable", "ops": ["o1"]}],
                }
            ],
            "ops": [{"ref": "o1", "op": "canvas.width", "canvas": "c1", "width_mm": 89}],
        }

    out = sc.run(canvases, journal_id="nature", profile=PROFILE, solver=_solver_with(make))
    by_key = {c["key"]: c for c in out["canvases"]}
    assert by_key["L1"]["page"]["w"] == 89
    assert by_key["L2"]["page"]["w"] == 162.6
    assert not by_key["L2"]["figures"][0]["patches"]  # 另一处的覆盖没被串改


# ---------- 最大高度（ADR 0218 第 4 期 height_max）：开源侧自己判，不发给组件 ----------


def _height_rows(*facts):
    from test_submissioncheck import _bundle, _fact

    return _bundle(*(_fact(i, "figure_height", "lte", v, "mm", **k) for i, v, k in facts))


def _run_height(bundle, page, rules):
    from tavotto.engine import profiles

    solver = _solver_with(
        lambda p: {
            "ops": [],
            "requirements": [
                {
                    "ref": r["ref"],
                    "state": "confirm",
                    "per_canvas": [{"canvas": c["ref"], "state": "confirm"} for c in p["canvases"]],
                }
                for r in p["requirements"]
            ],
        }
    )
    out = sc.run(
        [_canvas(page=page)],
        journal_id="only-in-v2",
        profile=profiles.load("journal-base-v1", journal=rules),
        bundle=bundle,
        solver=solver,
    )
    assert not any(r["check"] == "height_max" for r in solver.seen["payload"]["requirements"])
    heights = [r for r in out["requirements"] if r["check"] == "height_max"]
    # 只有真超出才带 over；含图注、条件判不了的同样是 confirm，但不许说「超过」
    for r in heights:
        for pc in r["per_canvas"]:
            judged = r["source_state"] == "preflight" and pc["state"] != "not_applicable"
            assert pc.get("over", False) == (judged and r["value"] < page["h"])
    return {r["value"]: r["state"] for r in heights}


def test_height_passes_or_goes_to_confirm():
    b = _height_rows(("h", 225, {}))
    rules = {"max_height_mm": 225}
    assert _run_height(b, {"w": 174, "h": 200}, rules) == {225: "pass"}
    assert _run_height(b, {"w": 174, "h": 240}, rules) == {225: "confirm"}


def test_height_cap_that_includes_the_caption_never_claims_a_pass():
    b = _height_rows(("h", 225, {"quote": "maximum height of 225 mm for figure and legend"}))
    assert _run_height(b, {"w": 174, "h": 200}, {"max_height_mm": 225}) == {225: "confirm"}


def test_only_the_cap_of_the_matching_journal_size_applies():
    b = _height_rows(
        ("s", 195, {"conditions": {"journal_size": "small"}}),
        ("l", 234, {"conditions": {"journal_size": "large"}}),
    )
    rules = {"max_height_small_mm": 195, "max_height_large_mm": 234}
    assert _run_height(b, {"w": 119, "h": 190}, rules) == {195: "pass", 234: "not_applicable"}
    assert _run_height(b, {"w": 174, "h": 230}, rules) == {195: "not_applicable", 234: "pass"}


def test_a_height_with_an_unjudgeable_condition_stays_in_confirm():
    b = _height_rows(("h", 180, {"conditions": {"column": "double"}}))
    assert _run_height(b, {"w": 174, "h": 100}, {}) == {180: "confirm"}


# ---------- 最小宽度（ADR 0218 第 4 期 width_min）：开源侧自己判，不发给组件 ----------


def _width_run(facts, page, rules):
    from tavotto.engine import profiles
    from test_submissioncheck import _bundle

    solver = _solver_with(
        lambda p: {
            "ops": [],
            "requirements": [
                {
                    "ref": r["ref"],
                    "state": "confirm",
                    "per_canvas": [{"canvas": c["ref"], "state": "confirm"} for c in p["canvases"]],
                }
                for r in p["requirements"]
            ],
        }
    )
    out = sc.run(
        [_canvas(page=page)],
        journal_id="only-in-v2",
        profile=profiles.load("journal-base-v1", journal=rules),
        bundle=_bundle(*facts),
        solver=solver,
    )
    assert not any(r["check"] == "width_min" for r in solver.seen["payload"]["requirements"])
    return out["requirements"]


@pytest.mark.parametrize(
    ("width", "extra", "state", "under"),
    [
        (80, {}, "pass", False),
        (79.5, {}, "pass", False),
        (70, {}, "confirm", True),
        # 页宽另报、或正好是某一栏宽：不说小于下限，也不说符合
        (
            70,
            {
                "page_columns": [
                    {
                        "id": "w",
                        "label": {"zh": "w", "en": "w"},
                        "width_mm": 120.0,
                        "qualifier": "exact",
                    }
                ]
            },
            "confirm",
            False,
        ),
        (
            60,
            {
                "page_columns": [
                    {
                        "id": "n",
                        "label": {"zh": "n", "en": "n"},
                        "width_mm": 60.0,
                        "qualifier": "exact",
                    }
                ]
            },
            "confirm",
            False,
        ),
    ],
)
def test_width_floor_row(width, extra, state, under):
    from test_submissioncheck import _fact

    rows = _width_run(
        [_fact("w", "width", "gte", 80, "mm")],
        {"w": width, "h": 60},
        {"min_width_mm": 80, **extra},
    )
    (row,) = [r for r in rows if r["check"] == "width_min"]
    assert (row["source_state"], row["state"]) == ("preflight", state)
    assert any(pc.get("under") for pc in row["per_canvas"]) is under


@pytest.mark.parametrize(
    ("width", "state", "under"),
    [(70, "confirm", True), (80, "pass", False), (180, "pass", False), (200, "confirm", False)],
)
def test_interval_is_judged_on_its_own_single_row(width, state, under):
    """原文「80–180 mm」只占一行：窄了写明，范围内才算符合，超出上界的留给用户确认。"""
    from test_submissioncheck import _fact

    interval = {"lower": 8, "upper": 18, "lower_inclusive": True, "upper_inclusive": True}
    (row,) = _width_run(
        [_fact("w", "width", "interval", interval, "cm")],
        {"w": width, "h": 60},
        {"min_width_mm": 80},
    )
    assert (row["check"], row["relation"], row["unit"]) == ("width_min", "interval", "mm")
    assert (row["value"]["lower"], row["value"]["upper"]) == (80, 180)
    assert (row["source_state"], row["state"]) == ("preflight", state)
    assert any(pc.get("under") for pc in row["per_canvas"]) is under


def _reply_row(**fact):
    """只有一条事实的期刊走完整个 `run()`，回给前端的那一行。"""
    base = {
        "id": "a", "origin": "journal", "strength": "required", "stage": "any",
        "quote": "q", "source": "s",
    }  # fmt: skip
    bundle = {
        "facts": [{**base, **fact}],
        "sources": {"s": {"url": "u", "retrieved": "2026-12-25"}},
    }
    out = sc.run(
        [_canvas()],
        journal_id="no-such-journal",
        profile=PROFILE,
        bundle=bundle,
        solver=lambda p: {"requirements": [], "ops": []},
    )
    (row,) = [r for r in out["requirements"] if r["id"] == "v2:a"]
    return row


def test_the_reply_carries_the_color_mode_the_client_judges_by():
    row = _reply_row(subject="color_mode", relation="in", value=["CMYK"])
    assert row["color_mode"] == "cmyk"


def test_the_reply_carries_the_file_size_lines_the_client_judges_by():
    row = _reply_row(subject="figure_file_size", relation="lte", value=10, unit="MB")
    assert row["file_size"] == {"pass_max": 10_000_000, "over_above": 10 * 1024 * 1024}


def test_the_setup_page_category_is_the_one_the_reply_rows_carry(monkeypatch):
    rows = [{"color_mode": "cmyk"}, {"color_mode": None}, {}]
    monkeypatch.setattr(sc, "requirements", lambda journal_id, **kw: rows)
    assert sc.color_category("x") == "cmyk"
    monkeypatch.setattr(sc, "requirements", lambda journal_id, **kw: [{"color_mode": None}])
    assert sc.color_category("x") is None


# ---------- 子图编号写法（ADR 0218 第 4 期）：开源侧自己看，从不说「符合」 ----------


@pytest.mark.parametrize(
    ("label", "mismatch"), [("(a)", True), ("(A)", False)], ids=["differs", "matches"]
)
def test_panel_label_row_only_speaks_up_on_a_mismatch(label, mismatch):
    from tavotto.engine import profiles
    from test_submissioncheck import _bundle, _fact

    quote = "Label each panel with capital letters."
    fact = _fact("l", "figure_guidance_text", "text", quote, None, quote=quote)
    solver = _solver_with(lambda p: {"ops": [], "requirements": []})
    canvas = _canvas()
    canvas.canvas_texts = [
        {"size_pt": 9, "family": None, "panel_label": True, "label": label, "bold": True}
    ]
    out = sc.run(
        [canvas],
        journal_id="only-in-v2",
        profile=profiles.load("journal-base-v1", journal={"panel_label_case": "upper"}),
        bundle=_bundle(fact),
        solver=solver,
    )
    [row] = out["requirements"]
    assert row["source_state"] == "confirm" and row["state"] == "confirm"
    assert row["per_canvas"] == (
        [{"canvas": "L1", "state": "confirm", "mismatch": True}] if mismatch else []
    )
    # 写法与编号内容只在开源侧用，不发给组件
    assert "label" not in solver.seen["payload"]["canvases"][0]["texts"][-1]


@pytest.mark.parametrize(
    ("bold", "state", "want"),
    [
        (True, "pass", ("pass", [("pass", False)])),
        (False, "pass", ("confirm", [("confirm", True)])),
        (False, "choose", ("choose", [("choose", True)])),
    ],
)
def test_a_font_row_that_also_sets_the_label_style_still_reports_a_mismatch(bold, state, want):
    """同一句原文既管字体又管编号写法：字体判过了，编号不一致照样要说，且不再写「符合」；要选的按钮不丢。"""
    row = {
        "ref": "r1",
        "check": "font_family",
        "label_keys": ["bold"],
    }
    canvas = _canvas()
    canvas.profile = {"panel_label_bold": True}
    canvas.canvas_texts = [{"panel_label": True, "label": "(A)", "bold": bold}]
    final = {"state": state, "per_canvas": [{"canvas": "c1", "state": state}]}
    out = sc._with_label_mismatch(final, row, {"c1": canvas})
    assert (
        out["state"],
        [(p["state"], p.get("mismatch", False)) for p in out["per_canvas"]],
    ) == want


def test_run_reports_the_label_mismatch_of_a_font_size_requirement():
    from tavotto.engine import profiles
    from test_submissioncheck import _bundle, _fact

    quote = "Use 12 pt bold uppercase letters (A, B, C) to label figure panels."
    fact = _fact("s", "font_size", "gte", 12, "pt", quote=quote)

    def make(payload):
        return {
            "ops": [],
            "requirements": [
                {
                    "ref": r["ref"],
                    "state": "confirm",
                    "per_canvas": [{"canvas": "c1", "state": "confirm", "ops": []}],
                }
                for r in payload["requirements"]
            ],
        }

    canvas = _canvas()
    canvas.canvas_texts = [
        {"size_pt": 12, "family": None, "panel_label": True, "label": "(a)", "bold": False}
    ]
    out = sc.run(
        [canvas],
        journal_id="only-in-v2",
        profile=profiles.load("journal-base-v1", journal={"panel_label_case": "upper"}),
        bundle=_bundle(fact),
        solver=_solver_with(make),
    )
    [row] = out["requirements"]
    assert row["check"] == "font_size_min"
    assert row["per_canvas"] == [{"canvas": "L1", "state": "confirm", "mismatch": True}]
