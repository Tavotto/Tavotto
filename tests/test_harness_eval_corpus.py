"""Agent 绘图评测集（`scripts/eval/harness/`，ADR 0223 第 1 期）的单测：不叫模型、不要高级版组件。

盯的是：题库与生成脚本一致；参考图出处齐全（文件在、sha256 对得上、许可在白名单）；每题自洽；C 类判据有正例也有反例；
评分各指标有牙齿（同一张图满分、改了就低）；变形生成器会把悬空的依赖一并删。装了字体与 matplotlib 时最后几条会真跑引擎。"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "harness"
sys.path.insert(0, str(EVAL))

import hx_build_corpus  # noqa: E402
import hx_common  # noqa: E402
import hx_edit as E  # noqa: E402
import hx_predicates as P  # noqa: E402
import hx_refs  # noqa: E402


def _numpy_mods():
    """评分与变形生成器要 numpy：没有就只跳过这几条，题库 / 出处 / 判据那些照跑。"""
    np = pytest.importorskip("numpy")
    import hx_run
    import hx_score

    return np, hx_score, hx_run


CORPUS = json.loads((EVAL / "corpus.json").read_text(encoding="utf-8"))
OWN_LICENSE = "repo-license"  # 项目自绘，随仓库许可
THIRD_PARTY_WHITELIST = {"CC0-1.0", "PD"}


# ------------------------------------------------------------------ 题库与出处


def test_corpus_json_matches_the_generator():
    expect = json.dumps(hx_build_corpus.build(), ensure_ascii=False, indent=1) + "\n"
    assert (EVAL / "corpus.json").read_text(encoding="utf-8") == expect


def test_every_reference_has_provenance_and_the_file_hash_matches():
    import hashlib

    for r in CORPUS["refs"]:
        png = EVAL / r["png"]
        prov_path = EVAL / r["provenance"]
        assert png.is_file() and prov_path.is_file(), r["id"]  # 没有出处 = 不入库
        prov = json.loads(prov_path.read_text(encoding="utf-8"))
        assert prov["file"] == png.name and prov["id"] == r["id"]
        assert prov["sha256"] == hashlib.sha256(png.read_bytes()).hexdigest(), r["id"]
        if prov["source"] == "self-drawn":
            assert prov["license"] == OWN_LICENSE
        else:
            assert prov["license"] in THIRD_PARTY_WHITELIST
        assert prov["style"] == r["style"] in ("native", "foreign")
        for k in ("source", "author", "acquired", "generator"):
            assert prov.get(k), (r["id"], k)

        if r["style"] == "foreign":
            svg = EVAL / r["svg"]
            assert (
                prov["generator_inputs"]["svg_sha256"]
                == hashlib.sha256(svg.read_bytes()).hexdigest()
            )
            assert prov["style_note"] and r["expect"]
        else:
            assert prov["generator_inputs"]["items_sha256"] == hx_common.items_sha256(
                r["items"]
            )  # 条目批改了要重画
        assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_no_orphan_files_in_refs_dir():
    ids = {r["id"] for r in CORPUS["refs"]}
    for f in (EVAL / "refs").iterdir():
        assert f.name.split(".")[0] in ids, f.name


def test_every_task_is_self_consistent():
    refs = {r["id"]: r for r in CORPUS["refs"]}
    seen = set()
    for t in CORPUS["tasks"]:
        assert t["id"] not in seen
        seen.add(t["id"])
        assert t["type"] in ("A", "B", "C") and t["instruction"]
        if "start" in t:  # 自带起点的 C 题：没有参考图
            assert t["type"] == "C" and t["ref"] is None
            assert t["tier"] in ("simple", "medium", "complex")
            names = [it["name"] for it in t["start"]]
            assert len(names) == len(set(names)), t["id"]
        else:
            assert t["ref"] in refs and t["tier"] == refs[t["ref"]]["tier"]
        if t["type"] == "B":
            assert (EVAL / t["image"]).is_file()
            assert refs[t["ref"]]["title"] not in t["instruction"]  # B 题面不泄漏答案
        if t["type"] == "C":
            for spec in t["predicates"]:
                assert spec["t"] in P.PREDICATES
    for r in refs.values():
        names = [it["name"] for it in r["items"]]
        assert len(names) == len(set(names)), r["id"]
        assert sum(it["kind"] == "frame" for it in r["items"]) == 1  # 一个 add 最多一个框
        assert len(r["items"]) <= 24
        # 主线：标准答案只用原生元素，全部锚点定位（没有绝对毫米坐标），且都进示意图框
        assert {it["kind"] for it in r["items"]} <= {"frame", "shape", "arrow", "text"}, r["id"]
        assert not any("at_mm" in it for it in r["items"] if it["kind"] != "frame"), r["id"]
        assert all(it.get("frame") == "frm" for it in r["items"] if it["kind"] != "frame"), r["id"]
    types = [t["type"] for t in CORPUS["tasks"]]
    assert types.count("B") == len(refs)
    assert types.count("A") == len(refs)  # 每张图一道 A
    tiers = [r["tier"] for r in refs.values()]
    assert (tiers.count("simple"), tiers.count("medium"), tiers.count("complex")) == (10, 10, 10)
    foreign = [r for r in refs.values() if r["style"] == "foreign"]
    assert len(foreign) * 3 >= len(refs)  # 外来风格至少占 1/3（否则复刻只测得到「复原自己的输出」）
    foreign_tiers = [r["tier"] for r in foreign]
    assert {"simple", "medium", "complex"} <= set(foreign_tiers)
    assert hx_refs.REFS and len(CORPUS["refs"]) == len(hx_refs.REFS)


def test_native_reference_items_use_the_palette_roles_not_ad_hoc_colors():
    import hx_palette

    allowed = {v["fill"].upper() for v in hx_palette.ROLES.values()} | {
        "#FFFFFF",
        "#FFF6E8",
        "#E6F0EC",
        "#1B654C",
    }
    lines = {v["line"].upper() for v in hx_palette.ROLES.values()} | {
        hx_palette.ARROW.upper(),
        hx_palette.TEXT.upper(),
    }
    for r in CORPUS["refs"]:
        for it in r["items"]:
            if it["kind"] == "shape":
                assert it["fill"].upper() in allowed and it["color"].upper() in lines, (
                    r["id"],
                    it["name"],
                )


# ------------------------------------------------------------------ C 类判据：正例与反例

START = [
    {"kind": "glyph", "name": "mem", "glyph": "membrane", "params": {"length_mm": 60}},
    {"kind": "glyph", "name": "r1", "glyph": "receptor_single", "embed": {"membrane": "mem"}},
    {"kind": "text", "name": "t", "text": "受体"},
]


def _ev(preds, got, **extra):
    return P.evaluate({"predicates": preds, **extra}, START, got)


def _edit(fn):
    g = copy.deepcopy(START)
    fn(g)
    return g


def test_param_scaled_pass_and_fail():
    spec = [{"t": "param_scaled", "name": "mem", "param": "length_mm", "factor": 0.5}]
    assert _ev(spec, _edit(lambda g: g[0]["params"].update(length_mm=30)))["ok"]
    assert not _ev(spec, START)["ok"]  # 没改
    assert not _ev(spec, _edit(lambda g: g[0]["params"].update(length_mm=45)))["ok"]  # 改错了


def test_kind_changed_requires_staying_on_the_same_membrane():
    spec = [{"t": "kind_changed", "name": "r1", "to": "receptor_rtk"}]
    ok = _edit(lambda g: g[1].update(glyph="receptor_rtk"))
    assert _ev(spec, ok)["ok"]
    assert not _ev(spec, START)["ok"]
    moved = _edit(lambda g: g[1].update(glyph="receptor_rtk", embed={"membrane": "other"}))
    assert not _ev(spec, moved)["ok"]


def test_param_equals_and_count_delta_and_stroke_min():
    eq = [{"t": "param_equals", "name": "mem", "param": "curvature", "value": 0.2}]
    assert _ev(eq, _edit(lambda g: g[0]["params"].update(curvature=0.2)))["ok"]
    assert not _ev(eq, START)["ok"]
    cnt = [{"t": "count_delta", "glyph": "ion", "delta": 1}]
    more = _edit(lambda g: g.append({"kind": "glyph", "name": "i", "glyph": "ion"}))
    assert _ev(cnt, more)["ok"] and not _ev(cnt, START)["ok"]
    stroke = [{"t": "stroke_min", "min_pt": 1.5}]
    thick = _edit(
        lambda g: [it.update(style={"strokePt": 1.5}) for it in g if it["kind"] == "glyph"]
    )
    assert _ev(stroke, thick)["ok"] and not _ev(stroke, START)["ok"]


def test_style_predicates_only_exempt_their_own_items_and_fields():
    """Codex #2427：一个 `fill_equals` / `stroke_min` 不许让所有未改动条目的所有样式字段都不比较。"""
    A = hx_common.A
    st = [
        {
            "kind": "shape",
            "name": "mem",
            "shape": "rect",
            "size_mm": [60, 5],
            "fill": "#F6D5A6",
            "color": "#935F21",
            "strokePt": 0.6,
            "at": A("frm", "nw"),
        },
        {
            "kind": "shape",
            "name": "ion",
            "shape": "ellipse",
            "size_mm": [4, 4],
            "fill": "#FFEBF4",
            "color": "#94426B",
            "strokePt": 0.95,
            "at": A("mem", "n"),
        },
        {
            "kind": "glyph",
            "name": "g",
            "glyph": "kinase",
            "style": {"color": "#1B654C", "fill": "#A2C9BB", "strokePt": 0.95},
        },
    ]
    fill = {"predicates": [{"t": "fill_equals", "name": "ion", "to": "#DA7452"}]}

    def ev(task, fn):
        g = copy.deepcopy(st)
        fn(g)
        return P.evaluate(task, st, g)

    assert ev(fill, lambda g: g[1].update(fill="#DA7452"))["ok"]
    black = ev(
        fill, lambda g: (g[1].update(fill="#DA7452"), g[0].update(color="#000000"))
    )  # 顺手把膜描边改黑
    assert (
        not black["ok"]
        and not next(c for c in black["checks"] if c["t"] == "others_unchanged")["ok"]
    )
    other_field = ev(
        fill, lambda g: g[1].update(fill="#DA7452", color="#000000")
    )  # 授权改填充，没授权改它自己的描边色
    assert not other_field["ok"]
    thick = {"predicates": [{"t": "stroke_min", "min_pt": 1.5}]}

    def thicken(g):
        for it in g:
            if it["kind"] in ("shape", "arrow"):
                it["strokePt"] = 1.5
            if it["kind"] == "glyph":
                it["style"]["strokePt"] = 1.5

    assert ev(thick, thicken)["ok"]
    assert not ev(thick, lambda g: (thicken(g), g[0].update(fill="#000000")))[
        "ok"
    ]  # 线宽之外的样式照比


def test_implicit_checks_catch_collateral_damage():
    spec = [{"t": "param_scaled", "name": "mem", "param": "length_mm", "factor": 0.5}]
    base = _edit(lambda g: g[0]["params"].update(length_mm=30))
    assert _ev(spec, base)["ok"]
    dropped = base[:2]  # 把标签删了
    got = _ev(spec, dropped)
    assert not got["ok"] and not next(c for c in got["checks"] if c["t"] == "nothing_dropped")["ok"]
    touched = _edit(
        lambda g: (g[0]["params"].update(length_mm=30), g[1].update(glyph="ion_channel"))
    )
    got = _ev(spec, touched)
    assert (
        not got["ok"] and not next(c for c in got["checks"] if c["t"] == "others_unchanged")["ok"]
    )
    extra = base + [{"kind": "glyph", "name": "z", "glyph": "ion"}]
    got = _ev(spec, extra)
    assert not got["ok"] and not next(c for c in got["checks"] if c["t"] == "nothing_extra")["ok"]


def test_every_c_task_reference_passes_and_the_start_fails():
    refs = {r["id"]: r for r in CORPUS["refs"]}
    for t in CORPUS["tasks"]:
        if t["type"] != "C":
            continue
        start = t.get("start") or refs[t["ref"]]["items"]
        assert P.evaluate(t, start, t["reference"])["ok"], t["id"]
        assert not P.evaluate(t, start, start)["ok"], t["id"]  # 什么都不改 = 没完成（判据有牙齿）


def test_corpus_counts_and_every_c_task_has_an_answer_and_a_counterexample():
    by_type = {k: [t for t in CORPUS["tasks"] if t["type"] == k] for k in "ABC"}
    assert {k: len(v) for k, v in by_type.items()} == {"A": 30, "B": 30, "C": 15}
    for t in by_type["C"]:
        assert t["solution"] and t["counterexamples"], t["id"]
        assert {c["category"] for c in t["counterexamples"]} <= set(E.LABELS), t["id"]
        assert bool(t.get("start")) != bool(t["ref"]), t["id"]  # 起点：自带，或参考图的标准答案
        # 示意图只用原生元素
        kinds = {i["kind"] for i in t.get("start") or []}
        assert kinds <= {"frame", "shape", "arrow", "text", "connector"}, t["id"]


def test_offset_shifted_and_size_equals_pass_and_fail():
    start = [{"kind": "shape", "name": "a", "size_mm": [22, 22], "at": {"offset_mm": [40, 34]}}]
    got = [{"kind": "shape", "name": "a", "size_mm": [24, 24], "at": {"offset_mm": [55, 34]}}]
    moved = {"name": "a", "d": [15, 0]}
    assert P.p_offset_shifted(moved, start, got)[0]
    assert not P.p_offset_shifted(moved, start, start)[0]
    assert P.p_size_equals({"name": "a", "size": [24, 24]}, start, got)[0]
    assert not P.p_size_equals({"name": "a", "size": [24, 24]}, start, start)[0]


def test_classify_files_each_failure_and_an_empty_run_by_its_cause():
    def checks(*cats):
        return [{"ok": False, "category": c} for c in cats]

    assert E.classify([{"ok": True, "category": "param"}]) is None
    both = E.classify(checks("collateral", "linkage"))
    assert both == {"category": "linkage", "all": ["linkage", "collateral"]}
    assert E.classify(checks("param", "linkage"))["category"] == "param"
    assert E.classify([], hard_fail=["text_clipped:x"])["category"] == "structure"
    # 一个字没写进去：判据全挂只是后果
    nothing = checks("param", "linkage")
    assert E.classify(nothing, wrote=False)["all"] == ["param"]
    assert E.classify(nothing, wrote=False, error_codes={"checks_failed"})["all"] == ["gate"]
    assert E.classify(nothing, wrote=False, tool_error=True)["all"] == ["tool"]
    spent = E.classify(nothing, wrote=False, error_codes={"drawing_budget_exhausted"})
    assert spent["all"] == ["tool"]


def test_every_recorded_row_without_success_counts_against_the_rate():
    _, _S, hx_run = _numpy_mods()
    assert not hx_run._succeeded({"status": "LIMIT"})
    assert not hx_run._succeeded({"status": "OK", "success": False})
    assert hx_run._succeeded({"status": "OK"})


# ------------------------------------------------------------------ 评分指标有牙齿


def test_composition_expect_accepts_alternatives_and_consumes_each_token_once():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)
    expect = [["glyph:receptor_single", "glyph:gpcr"], "glyph:kinase", "glyph:kinase", "text:受体"]
    ok = [
        {"kind": "glyph", "glyph": "gpcr"},
        {"kind": "glyph", "glyph": "kinase"},
        {"kind": "glyph", "glyph": "kinase"},
        {"kind": "text", "text": "受体"},
    ]
    assert S.composition_expect(expect, ok)["f1"] == 1.0
    one_kinase = ok[:2] + ok[3:]
    got = S.composition_expect(expect, one_kinase)
    assert got["recall"] == 0.75 and got["missing"] == ["glyph:kinase"]  # 两个激酶，只画了一个
    wrong = [{"kind": "glyph", "glyph": "ion"}] + ok[1:]
    assert S.composition_expect(expect, wrong)["missing"] == ["glyph:receptor_single|glyph:gpcr"]
    assert (
        S.composition_expect(expect, ok + [{"kind": "arrow"}])["precision"] < 1.0
    )  # 多画的箭头算多余
    assert (
        S.composition_expect(expect + ["arrow"], ok + [{"kind": "arrow"}])["f1"] == 1.0
    )  # 清单里要箭头就认箭头
    assert (
        S.composition_expect(expect, ok + [{"kind": "shape", "shape": "ellipse"}])["f1"] == 1.0
    )  # 形状、框不计
    assert S.composition_expect(expect, [])["f1"] == 0.0


def test_composition_f1_perfect_missing_and_extra():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)
    a = [
        {"kind": "glyph", "glyph": "ion"},
        {"kind": "text", "text": "Na+"},
        {"kind": "arrow"},
        {"kind": "frame"},
    ]
    assert S.composition(a, a)["f1"] == 1.0
    miss = S.composition(a, a[:2])
    assert miss["recall"] < 1 and miss["precision"] == 1 and miss["missing"] == ["arrow"]
    extra = S.composition(a, a + [{"kind": "glyph", "glyph": "kinase"}])
    assert extra["precision"] < 1 and extra["extra"] == ["glyph:kinase"]
    assert S.composition(a, [])["f1"] == 0.0


def _img(box=(20, 30, 40, 70)):
    import numpy as np

    g = np.ones((120, 160))
    y0, y1, x0, x1 = box[0], box[2], box[1], box[3]
    g[y0:y1, x0] = 0
    g[y0:y1, x1 - 1] = 0
    g[y0, x0:x1] = 0
    g[y1 - 1, x0:x1] = 0
    return g


def test_edge_iou_and_ssim_full_marks_for_same_and_lower_for_different():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)
    a = S.letterbox(_img())
    assert S.edge_iou(a, a) == 1.0 and abs(S.ssim(a, a) - 1.0) < 1e-9
    wide = S.letterbox(_img((20, 10, 40, 150)))  # 形状不同（细长条 vs 近方框）
    assert S.edge_iou(a, wide) < 0.9 and S.ssim(a, wide) < 1.0
    assert S.shape_similarity(_img(), _img())["edge_iou"] == 1.0
    # 位置与缩放不挑：把同一个框平移后，内容外接框裁出来是同一幅
    assert S.shape_similarity(_img((20, 30, 40, 70)), _img((60, 80, 80, 120)))["edge_iou"] > 0.95


def test_edge_iou_tolerates_a_one_pixel_shift():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)
    a = S.letterbox(_img())
    b = np.roll(a, 1, axis=1)
    assert S.edge_iou(a, b) > 0.6  # 膨胀 2 px：一像素错位不至于归零


def test_letterbox_of_a_blank_page_is_blank():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)
    assert (S.letterbox(np.ones((50, 50))) == 1).all()


CAT = {
    "thing": {
        "params": [
            {"name": "len", "type": "number", "min": 10, "max": 50, "default": 40},
            {"name": "n", "type": "number", "min": 2, "max": 6, "default": 3, "integer": True},
            {"name": "open", "type": "boolean", "default": True},
            {"name": "inserts", "type": "number", "min": 0, "max": 9, "default": 1},
        ]
    }
}


def test_perturb_cases_clamp_round_flip_and_skip_host_params():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)
    items = [{"kind": "glyph", "name": "g", "glyph": "thing", "params": {"len": 48}}]
    cases = S.perturb_cases(items, CAT)
    labels = [c["label"] for c in cases]
    assert "g.len=38.4" in labels and "g.len=50" in labels  # 48×1.2 = 57.6 夹进上限 50；×0.8 = 38.4
    assert "g.n=2" in labels and "g.n=4" in labels  # 3×0.8 → 2；3×1.2 → 4（整数）
    assert "g.open=False" in labels
    emb = [{"kind": "glyph", "name": "p", "glyph": "thing", "embed": {"membrane": "m"}}]
    cat2 = {
        "thing": {
            "params": [{"name": "membrane_mm", "type": "number", "min": 3, "max": 6, "default": 4}]
        }
    }
    assert S.perturb_cases(emb, cat2) == []  # 嵌膜蛋白的跨膜段长归宿主（= 膜厚），不扰动
    loose = [{"kind": "glyph", "name": "p", "glyph": "thing"}]
    assert S.perturb_cases(loose, cat2)  # 没嵌膜的才是用户自己的参数
    assert not any("inserts" in x for x in labels)
    assert all(isinstance(c["items"][0]["params"].get("n", 3), int) for c in cases)
    assert items[0]["params"] == {"len": 48}  # 不改入参
    low = [{"kind": "glyph", "name": "g", "glyph": "thing", "params": {"len": 11}}]
    assert "g.len=10" in [c["label"] for c in S.perturb_cases(low, CAT)]  # 11×0.8 = 8.8 夹进下限 10
    # 已经在上限的数值，向上的扰动夹完没变就跳过
    top = [{"kind": "glyph", "name": "g", "glyph": "thing", "params": {"len": 50}}]
    assert not any(c["label"] == "g.len=50" for c in S.perturb_cases(top, CAT))


def test_perturbation_ratio_counts_failures_and_never_invents_one():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)
    items = [{"kind": "glyph", "name": "g", "glyph": "thing", "params": {"len": 40}}]
    got = S.perturbation(items, CAT, lambda it: it[0]["params"].get("open", True) is True)
    assert got["n"] > 0 and got["failed"] == ["g.open=False"] and got["ratio"] < 1
    why = S.perturbation(items, CAT, lambda it: (False, "checks_failed text:x"))
    assert set(why["reasons"].values()) == {"checks_failed text:x"}
    none = S.perturbation([{"kind": "text", "name": "t"}], CAT, lambda it: True)
    assert none["n"] == 0 and none["ratio"] is None


def test_param_share_and_not_applicable_markers():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)
    objs = [{"type": "path", "glyph": {"kind": "ion"}}, {"type": "path"}, {"type": "text"}]
    assert S.param_share(objs) == {"glyph_paths": 1, "paths": 2, "share": 0.5}
    assert S.param_share([])["share"] is None
    na = S.not_applicable()
    assert na["style_unity"]["status"] == na["recognisable"]["status"] == "not_applicable"
    assert S.COMPOSITION_JUDGE is None  # 第 1 期不接模型


# ------------------------------------------------------------------ 变形生成器


def test_mutants_remove_dependents_so_nothing_dangles():
    np, S, hx_run = _numpy_mods()
    _ = (np, S)
    A = hx_common.A
    items = [
        {"kind": "frame", "name": "frm"},
        {
            "kind": "shape",
            "name": "mem",
            "shape": "rect",
            "at": A("frm", "nw", (5, 5)),
            "size_mm": [40, 5],
        },
        {
            "kind": "shape",
            "name": "lig",
            "shape": "ellipse",
            "at": A("mem", "n", (0, -12)),
            "size_mm": [4, 4],
        },
        {"kind": "text", "name": "t", "text": "EGF", "at": A("lig", "e", (2, 0))},
        {"kind": "arrow", "name": "a", "from": A("t", "e"), "to": A("mem", "n"), "head": "end"},
    ]
    ms = {m["name"]: m for m in hx_run.mutants(items)}
    assert {
        "drop-label",
        "drop-part",
        "swap-shape",
        "shift-part",
        "label-on-part",
        "arrow-through-label",
    } <= set(ms)
    names = lambda m: {i["name"] for i in ms[m]["items"]}  # noqa: E731
    assert names("drop-label") == {"frm", "mem", "lig"}  # 标签没了，指着它的箭头也没了
    assert names("drop-part") == {"frm", "mem"}  # 配体没了，锚在它上面的标签和箭头一并没了
    assert next(i for i in ms["swap-shape"]["items"] if i["name"] == "lig")["shape"] == "rect"
    assert next(i for i in ms["shift-part"]["items"] if i["name"] == "lig")["at"]["offset_mm"] == [
        9,
        -5,
    ]
    assert items[2]["at"]["offset_mm"] == [0, -12]  # 不改入参


def test_anchoring_counts_relative_absolute_and_unanchored_arrows():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)
    A = hx_common.A
    items = [
        {"kind": "frame", "name": "frm"},
        {"kind": "shape", "name": "a", "at": A("frm", "nw", (5, 5))},  # 根：锚在框上
        {"kind": "shape", "name": "b", "at": A("a", "e", (6, 0))},  # 锚在零件上
        {"kind": "glyph", "name": "g", "at_mm": [3, 3]},  # 摆死坐标
        {"kind": "arrow", "name": "x", "from": A("a", "e"), "to": A("b", "w"), "head": "end"},
        {
            "kind": "arrow",
            "name": "y",
            "from": A("frm", "nw"),
            "to": A("b", "w"),
            "head": "end",
        },  # 一端锚在框上
    ]
    got = S.anchoring(items)
    assert (got["sibling"], got["frame_rooted"], got["absolute"]) == (
        3,
        1,
        1,
    )  # b、x、y 有零件锚点；a 只锚框；g 摆死坐标
    assert got["arrows_anchored"] == 0.5


def test_audit_flags_arrow_through_label_cross_clipping_and_bitmaps():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)

    def ar(name, x0, y0, x1, y1, head="end"):
        return {"type": "arrow", "name": name, "x": min(x0, x1), "y": min(y0, y1), "w": abs(x1 - x0), "h": abs(y1 - y0),
                "start": {"rx": 0.0 if x0 <= x1 else 1.0, "ry": 0.0 if y0 <= y1 else 1.0},
                "end": {"rx": 1.0 if x0 <= x1 else 0.0, "ry": 1.0 if y0 <= y1 else 0.0}, "head": head}  # fmt: skip

    t = {"type": "text", "name": "lab", "x": 20, "y": 20, "w": 10, "h": 4, "text": "x"}
    page = {"w": 100, "h": 100}
    assert S.audit([t, ar("ok", 0, 0, 10, 0)], page)["hard_fail"] == []
    through = S.audit([t, ar("thru", 10, 22, 40, 22)], page)["hard_fail"]
    assert through and through[0].startswith("arrow_through_label")
    cross = S.audit([ar("a", 0, 0, 10, 10), ar("b", 0, 10, 10, 0)], page)["hard_fail"]
    assert cross and cross[0].startswith("arrow_cross")
    strokes = S.audit([ar("a", 0, 0, 10, 10, "none"), ar("b", 0, 10, 10, 0, "none")], page)[
        "hard_fail"
    ]
    assert strokes == []  # 零件的笔画（head: none）自己交叉不算
    assert S.audit([{**t, "x": 95}], page)["hard_fail"][0].startswith("text_clipped")
    assert S.audit([{"type": "image", "name": "pic"}], page)["hard_fail"] == ["bitmap:pic"]


def test_perturb_native_cases_scale_sizes_and_offsets_without_touching_input():
    np, S, hx_run = _numpy_mods()
    _ = (np, hx_run)
    A = hx_common.A
    items = [
        {"kind": "frame", "name": "frm"},
        {"kind": "shape", "name": "a", "at": A("frm", "nw", (10, 0)), "size_mm": [10, 5]},
        {"kind": "text", "name": "t", "text": "x", "at": A("a", "e")},  # 没有偏移：不扰动
    ]
    labels = [c["label"] for c in S.perturb_native_cases(items)]
    assert labels == ["a.size×0.8", "a.size×1.2", "a.at.offset×0.8", "a.at.offset×1.2"]
    big = next(c for c in S.perturb_native_cases(items) if c["label"] == "a.size×1.2")
    assert big["items"][1]["size_mm"] == [12.0, 6.0] and items[1]["size_mm"] == [10, 5]
    off = next(c for c in S.perturb_native_cases(items) if c["label"] == "a.at.offset×1.2")
    assert off["items"][1]["at"]["offset_mm"] == [12.0, 0.0]


def test_new_native_predicates_pass_and_fail():
    A = hx_common.A
    start = [
        {
            "kind": "shape",
            "name": "m",
            "shape": "rect",
            "size_mm": [60, 5],
            "strokePt": 0.6,
            "fill": "#F6D5A6",
            "at": A("frm", "nw"),
        },
        {
            "kind": "shape",
            "name": "b1",
            "shape": "ellipse",
            "size_mm": [4, 4],
            "strokePt": 0.9,
            "fill": "#FFEBF4",
            "at": A("m", "n"),
        },
        {"kind": "text", "name": "t", "text": "mRNA", "at": A("b1", "e")},
    ]

    def ev(preds, got, **kw):
        return P.evaluate({"predicates": preds, **kw}, start, got)

    def edit(fn):
        g = copy.deepcopy(start)
        fn(g)
        return g

    sz = [{"t": "size_scaled", "name": "m", "axis": 0, "factor": 0.5}]
    assert ev(sz, edit(lambda g: g[0].update(size_mm=[30, 5])))["ok"]
    assert not ev(sz, start)["ok"]
    fill = [{"t": "fill_equals", "name": "b1", "to": "#da7452"}]
    assert ev(fill, edit(lambda g: g[1].update(fill="#DA7452")))["ok"] and not ev(fill, start)["ok"]
    shp_ = [{"t": "shape_changed", "name": "b1", "to": "rect"}]
    assert ev(shp_, edit(lambda g: g[1].update(shape="rect")))["ok"] and not ev(shp_, start)["ok"]
    txt = [{"t": "text_equals", "name": "t", "text": "信使 RNA"}]
    assert ev(txt, edit(lambda g: g[2].update(text="信使 RNA")))["ok"] and not ev(txt, start)["ok"]
    pre = [{"t": "count_prefix", "prefix": "b", "n": 0}]
    assert ev(pre, edit(lambda g: g.pop(1)), may_touch=["b1"])["ok"] and not ev(pre, start)["ok"]
    stroke = [{"t": "stroke_min", "min_pt": 1.5}]
    thick = edit(lambda g: [it.update(strokePt=1.5) for it in g if it["kind"] == "shape"])
    assert ev(stroke, thick)["ok"] and not ev(stroke, start)["ok"]
    cnt = [{"t": "count_delta", "kind": "shape", "delta": 1}]
    more = edit(lambda g: g.append({"kind": "shape", "name": "z", "shape": "ellipse"}))
    assert ev(cnt, more)["ok"] and not ev(cnt, start)["ok"]
    # 隐含：没点名的形状被改了尺寸 = 附带伤害
    moved = edit(lambda g: (g[0].update(size_mm=[30, 5]), g[1].update(size_mm=[8, 8])))
    got = ev(sz, moved)
    assert (
        not got["ok"] and not next(c for c in got["checks"] if c["t"] == "others_unchanged")["ok"]
    )


# ------------------------------------------------------------------ 真引擎那一圈

needs_fonts = pytest.mark.skipif(
    not os.environ.get("TAVOTTO_FONTS_DIR"),
    reason="要批准字体目录（TAVOTTO_FONTS_DIR）：文字量宽要",
)


def test_render_draws_triangles_diamonds_and_stars_not_rectangles():
    """Codex #2427：`triangle` 曾被画成矩形，三角受体的参考图失真，图像指标分不出三角和同外框矩形。"""
    pytest.importorskip("matplotlib")
    np = pytest.importorskip("numpy")
    import hx_render

    def px(shape):
        o = {
            "id": "s",
            "type": "shape",
            "shape": shape,
            "x": 5,
            "y": 5,
            "w": 20,
            "h": 20,
            "strokePt": 0.5,
            "color": "#000000",
            "fill": "#FF0000",
        }
        a = hx_render.render_png([o], {"w": 30, "h": 30}, long_edge_px=300)
        return a.astype(int)

    def red(a, x, y):  # 画布毫米 → 像素（300 px / 30 mm = 10 px/mm）
        r, g, b = a[int(y * 10), int(x * 10)]
        return r > 200 and g < 80 and b < 80

    rect, tri, dia, star = px("rect"), px("triangle"), px("diamond"), px("star")
    assert red(rect, 6.5, 6.5) and not red(tri, 6.5, 6.5)  # 矩形的角被填满，三角的角是空的
    assert red(tri, 15, 22) and red(tri, 15, 8)  # 三角底边中点与顶点附近有填充
    assert not red(dia, 6.5, 6.5) and red(dia, 15, 15)
    assert not red(star, 6.5, 6.5) and red(star, 15, 15)
    assert (tri != rect).any() and (dia != tri).any() and (star != dia).any()
    _ = np


@needs_fonts
def test_native_scoring_does_not_need_the_closed_source_component(monkeypatch):
    """默认扰动只用原生条目，不去导入闭源组件。"""
    pytest.importorskip("matplotlib")
    _, _S, hx_run = _numpy_mods()
    monkeypatch.setitem(sys.modules, "tavotto_pro", None)  # 一导入就 ImportError
    t = next(t for t in CORPUS["tasks"] if t["id"] == "A-s01-single-receptor")
    rec = hx_run.score(CORPUS, t, hx_run.truth_items(CORPUS, t), perturb=True)
    assert rec["gate"]["ok"] and rec["perturbation"]["n"] > 0


@needs_fonts
def test_live_every_native_reference_passes_the_gate_and_the_audit():
    """30 份标准答案（只用原生元素，不要高级版组件）都过核对门、没有硬失败，且全部锚点定位。"""
    _, S, hx_run = _numpy_mods()
    for r in CORPUS["refs"]:
        gate, objs = hx_run._gate(CORPUS["canvas"], r["items"])
        assert gate["ok"], (r["id"], gate.get("why"))
        assert S.audit(objs, CORPUS["canvas"]["page"])["hard_fail"] == [], r["id"]
        ed = S.editability(r["items"], objs)
        assert (
            ed["duplicate_names"] == 0 and ed["unnamed"] == 0 and ed["anchoring"]["absolute"] == 0
        ), r["id"]
        assert ed["native_share"] == 1.0 and ed["multi_label_texts"] == [], r["id"]


@needs_fonts
def test_live_foreign_reference_scores_low_against_its_own_png_not_full_marks():
    pytest.importorskip("matplotlib")
    pytest.importorskip("PIL")
    _, S, hx_run = _numpy_mods()
    t = next(t for t in CORPUS["tasks"] if t["id"] == "B-f04-dark-line-nucleus")
    rec = hx_run.score(CORPUS, t, hx_run.truth_items(CORPUS, t), perturb=False)
    assert rec["gate"]["ok"] and rec["composition"]["method"].endswith("expect")
    assert (
        rec["shape"]["edge_iou"] < 0.6
    )  # 我们的原生近似和外来风格的图对不上，指标不是满分（否则 B 类是循环的）


@needs_fonts
def test_live_aref_scores_a_reference_with_full_marks():
    pytest.importorskip("matplotlib")
    _, S, hx_run = _numpy_mods()
    _ = S
    t = next(t for t in CORPUS["tasks"] if t["id"] == "A-s01-single-receptor")
    rec = hx_run.score(CORPUS, t, hx_run.truth_items(CORPUS, t), perturb=False)
    assert rec["gate"]["ok"] and rec["composition"]["f1"] == 1.0
    assert rec["shape"] == {"edge_iou": 1.0, "ssim": 1.0}
    # 画布上原有的「Fig. 1」标签不进渲染与指标
    _, objs = hx_run._gate(CORPUS["canvas"], hx_run.truth_items(CORPUS, t))
    assert all(o.get("id") != "t_user0001" for o in objs)


@needs_fonts
def test_live_mutants_are_caught():
    pytest.importorskip("matplotlib")
    _, S, hx_run = _numpy_mods()
    ref = next(r for r in CORPUS["refs"] if r["id"] == "s03-transporter")
    import hx_render

    canvas = CORPUS["canvas"]
    _, tobjs = hx_run._gate(canvas, ref["items"])
    tgray = S.objects_gray(tobjs, canvas["page"], hx_render)
    for m in hx_run.mutants(ref["items"]):
        gate, objs = hx_run._gate(canvas, m["items"])
        if m["expect"] == "gate":
            assert not gate["ok"], m["name"]
        elif gate["ok"]:
            comp = S.composition(ref["items"], m["items"])
            sim = S.shape_similarity(tgray, S.objects_gray(objs, canvas["page"], hx_render))
            assert comp["f1"] < 1.0 or sim["edge_iou"] < 1.0, m["name"]


@needs_fonts
def test_live_loop_wiring_check_runs_plan_apply_render_and_counts_the_budget(tmp_path, monkeypatch):
    """闭环接线自检（不叫模型）：一张标准答案经真工具层 plan → apply → render，额度各减 1；额度用完演练也过。"""
    import argparse

    _, S, hx_run = _numpy_mods()
    _ = S
    monkeypatch.setenv("EVAL_RESULTS", str(tmp_path))
    monkeypatch.setattr(hx_run, "RESULTS", tmp_path)
    assert hx_run.cmd_loop(argparse.Namespace(only="s01-single-receptor")) == 0
    rows = [
        json.loads(x) for x in (tmp_path / "Loop.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    one, drill = rows[0], rows[-1]
    assert one["plan_ok"] and one["apply_ok"] and one["render_ok"] and one["budget_ok"]
    assert drill["drill"] and drill["seventh_plan_refused"] and drill["thirteenth_render_refused"]
    assert (
        drill["best_version_given"] and drill["best_version_written"] and drill["rewind_to_start"]
    )


def test_every_b_task_has_a_mock_outline_the_engine_accepts():
    """B 类复刻接线自检的「模拟模型」清单：每张参考图的标准答案都能机械列成一份过形状核对的结构清单（不要字体、不渲染）。"""
    pytest.importorskip("numpy")
    import hx_run

    from tavotto.engine import referenceimage as ri

    refs = {r["id"]: r for r in CORPUS["refs"]}
    b = [t for t in CORPUS["tasks"] if t["type"] == "B"]
    assert len(b) == 30
    for t in b:
        outline = hx_run.mock_outline(refs[t["ref"]]["items"])
        clean, problems = ri.validate_outline(outline)
        assert problems == [] and clean["parts"], (t["id"], problems)
        assert (EVAL / refs[t["ref"]]["png"]).is_file()


@needs_fonts
def test_live_replicate_wiring_check_runs_the_whole_reference_flow_without_a_model(
    tmp_path, monkeypatch
):
    """B 类复刻接线自检（模拟，**不叫任何真模型**）：attach → outline → plan → apply → render（对照图）→ finish，外来风格如实标「近似」。"""
    import argparse

    _, S, hx_run = _numpy_mods()
    _ = S
    monkeypatch.setattr(hx_run, "RESULTS", tmp_path)
    assert hx_run.cmd_replicate(argparse.Namespace(only="f01-flat-y-receptor")) == 0
    row = json.loads((tmp_path / "Replicate.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert row["simulated"] is True and row["ok"] and row["style"] == "foreign"
    assert row["render_sheet"] and row["plan_has_outline"] and row["honest_when_foreign"]


# ------------------------------------------------------------------ C 类：改参数（落起点 → 改 → 从最终对象判）


def _c(tid: str) -> dict:
    return next(t for t in CORPUS["tasks"] if t["id"] == tid)


@needs_fonts
def test_live_edit_wiring_passes_every_answer_and_fails_every_counterexample(tmp_path, monkeypatch):
    """不叫模型：标准答案经真工具层改排版判成功，反例全部判失败且主类对得上。"""
    import argparse

    _, _S, hx_run = _numpy_mods()
    monkeypatch.setattr(hx_run, "RESULTS", tmp_path)
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(tmp_path))  # 结束时还原
    assert hx_run.cmd_edit(argparse.Namespace(only=None)) == 0
    rows = [
        json.loads(x) for x in (tmp_path / "Edit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    answers = [r for r in rows if r["expect"] is None]
    assert len(answers) == 15 and all(r["success"] for r in answers)
    others = [r for r in rows if r["expect"] is not None]
    assert len(others) >= 15 and not any(r["success"] for r in others)
    assert {r["expect"] for r in others} == {"param", "linkage", "collateral", "gate"}


@needs_fonts
def test_live_hand_moved_leader_that_lands_on_the_followed_spot_is_not_collateral(monkeypatch):
    """引线跟随容许的挪动，模型自己 `move` 到同一处也算对；挪到别处不算。"""
    _, _S, hx_run = _numpy_mods()
    sys.path.insert(0, str(EVAL.parents[2] / "codex-plugin" / "mcp"))
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", ".")
    t = _c("C-k02-move-particle")

    def run(dx):
        arrow = {"op": "move", "id": "@id:lead_shell", "by_mm": [dx, 0]}
        return hx_run.run_edit(CORPUS, t, [*t["solution"], arrow])

    assert run(15)["success"]
    off = run(9)
    assert not off["success"] and off["failure"]["category"] == "linkage"


@needs_fonts
def test_live_agent_run_and_rescore_judge_the_final_layout(tmp_path, monkeypatch):
    """`hx_agent` 的 C 题整条路（起点落盘 → 读最终排版 → 归因 → 重评分），opencode 换成假的。"""
    import argparse

    _numpy_mods()
    import hx_agent

    from tavotto.engine import layoutannotate as la, vectoredit as ve

    for name in ("RESULTS", "RUNS", "SCRATCH"):
        monkeypatch.setattr(hx_agent, name, tmp_path / name)
    t = _c("C-k01-thicker-shell")
    behaviour = {"ops": t["solution"], "limit": False}

    def fake(cwd, prompt, timeout, config, log):
        assert "原图上修改" in prompt
        if behaviour["ops"]:
            lay = la.open_layout(cwd, "排版")
            canvas, names = E.land(CORPUS, t)
            ops = E.resolve_ops(behaviour["ops"], canvas["objects"], names, t["start"])
            done = ve.commit(
                cwd,
                "排版",
                ops,
                lambda *_a, **_k: None,
                base_revision=lay.revision,
                echo_digest_seen=ve.propose_memory(canvas, ops, context={"locale": "zh"})[
                    "echo_digest"
                ],
            )
            assert done["written"], done
        log.write_text("", encoding="utf-8")
        return {**hx_agent.parse_events(""), "wall_s": 1.0, "timed_out": False,
                "limit_hit": behaviour["limit"]}  # fmt: skip

    monkeypatch.setattr(hx_agent, "run_opencode", fake)
    good = hx_agent.run_task(CORPUS, t, 10, "abc")
    assert good["success"] and good["failure"] is None and good["status"] == "OK"
    assert (tmp_path / "RESULTS" / good["artifacts"] / "start.json").is_file()

    behaviour["ops"] = []
    idle = hx_agent.run_task(CORPUS, t, 10, "abc")
    assert not idle["success"] and idle["failure"]["all"] == ["param"]
    behaviour["limit"] = True
    limited = hx_agent.run_task(CORPUS, t, 10, "abc")
    assert not limited["success"] and limited["failure"]["category"] == "tool"

    hx_agent.append(good)
    assert hx_agent.cmd_rescore(argparse.Namespace()) == 0
    [again] = hx_agent.read_rows(tmp_path / "RESULTS" / "Agent.jsonl")
    assert again["success"] and again["score"]["checks"] == good["score"]["checks"]


@needs_fonts
def test_live_failure_reasons_are_read_from_the_real_tool_replies(tmp_path, monkeypatch):
    """归因认的是回包文字：拿真工具层的拒收回包核一遍（核对没过、额度用完）。"""
    _, _S, hx_run = _numpy_mods()
    import hx_agent

    sys.path.insert(0, str(EVAL.parents[2] / "codex-plugin" / "mcp"))
    from tavotto.engine import drawingsession as ds

    t = _c("C-s01-bigger-head")
    case = next(c for c in t["counterexamples"] if c["category"] == "gate")
    canvas, names = hx_run.make_edit_project(CORPUS, t, tmp_path)
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(tmp_path))
    ops = E.resolve_ops(case["ops"], canvas["objects"], names, E.start_items(CORPUS, t))
    ds.reset()

    def plan():
        base = hx_run._tool(tmp_path, "tavotto_layout_scene")["structuredContent"]["base_revision"]
        got = hx_run._tool(tmp_path, "tavotto_layout_edit_plan", ops=ops, base_revision=base)
        return "\n".join(b["text"] for b in got["content"] if b["type"] == "text")

    assert "checks_failed" in hx_agent.text_codes(plan()[:1500])
    for _ in range(ds.ROUNDS_MAX):
        last = plan()
    assert "drawing_budget_exhausted" in hx_agent.text_codes(last[:1500])
    ds.reset()
