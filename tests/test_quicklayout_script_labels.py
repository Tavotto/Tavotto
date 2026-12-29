"""图内排版要分清独立序号、带编号的轴标题和数据旁的文字。"""

from __future__ import annotations

import json
import os
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from tavotto.engine import pool, quicklayout as ql, quicklayoutfig as qf

SRC = Path(__file__).resolve().parent.parent / "src"

try:
    WORKER_PY = pool.find_worker_python()
except Exception:  # noqa: BLE001 — 没有带 matplotlib 的解释器：真渲染用例跳过
    WORKER_PY = None


def _paper(texts, *, kind="title_left", in_data=False):
    els = [{"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1]}]
    for i, text in enumerate(texts):
        x = 0.09 + (i % 2) * 0.48
        y = 0.13 + (i // 2) * 0.46
        axis = f"axes_{i}"
        els.append({"gid": axis, "role": "axes", "bbox": [x, y, 0.33, 0.30], "resizable": True})
        if text is None:
            continue
        ty = y + 0.04 if in_data else y - 0.065
        wide = 0.11 if len(text) > 3 else 0.02
        tx = x + {"title": (0.33 - wide) / 2, "title_right": 0.33 - wide}.get(kind, 0.0)
        els.append(
            {
                "gid": f"{axis}.{kind}",
                "role": "text" if kind == "texts_0" else "title",
                "drag_prop": "pos_frac",
                "bbox": [tx, ty, wide, 0.032],
                "anchor": [tx, ty + 0.02],
                "editable": [{"prop": "text", "value": text}],
                **({"offset_pt": [0.0, 0.0]} if in_data else {}),
            }
        )
    return {"size_mm": [160, 100], "elements": els}


def _panel(key, m, at=0):
    def draw(patches):
        live = deepcopy(m)
        for patch in patches:
            if patch["prop"] == "text":
                el = next(e for e in live["elements"] if e["gid"] == patch["gid"])
                el["editable"][0]["value"] = patch["value"]
        return {"manifest": live, "warnings": []}

    return ql.Panel(key, "sample.py", [], [0, at, 160, 100], draw, manifest=m, size_mm=m["size_mm"])


@pytest.mark.parametrize(
    ("kind", "letters", "expected"),
    [
        ("title_left", ["a", "b"], ["e", "f"]),
        ("title_left", ["(A)", "(B)"], ["(E)", "(F)"]),
        ("title_left", [" (a)  Area at a", "(b)  Band b"], [" (e)  Area at a", "(f)  Band b"]),
        ("texts_0", ["(a)  Area at a", "(b)  Band b"], ["(e)  Area at a", "(f)  Band b"]),
        ("texts_0", [r"$\mathbf{a}$", r"$\mathbf{b}$"], [r"$\mathbf{e}$", r"$\mathbf{f}$"]),
    ],
)
def test_whole_page_skips_taken_letters_and_replaces_only_one_character(kind, letters, expected):
    m = _paper(letters, kind=kind)
    a = _panel("A", m)
    b = _panel("B", deepcopy(m), at=105)
    assert ql.own_letters(m) == [0, 1]
    grid = {"cells": {"A": [0, 0], "B": [1, 0]}}
    first = ql._number_page([b, a], [], grid, {0, 3})
    assert first == {"A": 1, "B": 4}
    assert ql.own_letters(a.manifest) == [1, 2]
    assert ql.own_letters(b.manifest) == [4, 5]
    assert [p["value"] for p in b.patches] == expected
    assert {p["prop"] for p in b.patches} == {"text"}
    previous = deepcopy(b.patches)
    assert ql._number_page([a, b], [], grid, {0, 3}) == first
    assert b.patches == previous
    assert ql.own_letters(m) == [0, 1]


@pytest.mark.parametrize(
    ("kind", "texts"),
    [
        ("title", ["A", "B"]),
        ("title", ["a", "b"]),
        ("title", ["a.", "b."]),
        ("title", ["(a) Signal", None]),
        ("title", ["(a) Signal", "(c) Response"]),
        ("title", ["(a) Signal", "(b)"]),
        ("title", ["(a)signal", "(b)response"]),
        ("title", ["(a)(b)", "(b)(c)"]),
        ("title", ["(n)=5", "(o)=6"]),
        ("title", ["(a)1号", "(b)2号"]),
        ("title", ["a)信号", "b)响应"]),
        ("title", ["（a)信号", "（b)响应"]),
        ("title_left", ["(a）信号", "(b）响应"]),
        ("texts_0", ["(a)信号", "(b)响应"]),
        ("texts_0", ["(a)Signal", "(b)Response"]),
        ("title", ["(x) Trial", "(y) Trial"]),
        ("title", ["(n=5)", "(n=6)"]),
        ("title_right", ["A", "B"]),
        ("title_left", ["a", "c"]),
        ("title_left", ["a", "a"]),
        ("title_left", ["(a) Replicate", "b"]),
        ("title_left", ["(a)", None, "(b)", None]),
        ("title_left", ["A. Smith", "B. Jones"]),
        ("title_left", ["(a)lpha", "(b)eta"]),
        ("title_left", ["A", "B"]),
        ("title_left", ["(x) Trial", "(y) Trial"]),
        ("title_left", ["a"]),
        ("texts_0", [r"$\mathbf{a} + x$", r"$\mathbf{b} + y$"]),
    ],
)
def test_ambiguous_titles_are_not_rewritten(kind, texts):
    m = _paper(texts, kind=kind)
    assert not ql.own_letters(m)
    p = _panel("A", m)
    ql._number_page([p], [], None, {0})
    assert p.patches == []


@pytest.mark.parametrize("kind", ["title", "title_right"])
@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        (["(a) Signal", "(b) Response"], ["(c) Signal", "(d) Response"]),
        (["a) Signal", "b) Response"], ["c) Signal", "d) Response"]),
        (["(a) 信号", "(b) 响应"], ["(c) 信号", "(d) 响应"]),
        (["(A)", "(B)"], ["(C)", "(D)"]),
        (["(a)", "(b)"], ["(c)", "(d)"]),
    ],
)
def test_centred_and_right_titles_number_across_figures(kind, texts, expected):
    m = _paper(texts, kind=kind)
    assert qf.analyze(m).label_mode == "attached"
    a, b = _panel("A", m), _panel("B", deepcopy(m), at=105)
    grid = {"cells": {"A": [0, 0], "B": [1, 0]}}
    assert ql._number_page([a, b], [], grid) == {"A": 0, "B": 2}
    assert a.patches == []
    assert [(p["gid"], p["prop"], p["value"]) for p in b.patches] == [
        (f"axes_{i}.{kind}", "text", value) for i, value in enumerate(expected)
    ]


def test_three_figures_mix_left_centred_and_right_titles():
    texts = ["(a) First", "(b) Second"]
    panels = [
        _panel(key, _paper(texts, kind=kind), at=105 * i)
        for i, (key, kind) in enumerate([("A", "title_left"), ("B", "title"), ("C", "title_right")])
    ]
    grid = {"cells": {"A": [0, 0], "B": [1, 0], "C": [2, 0]}}
    assert ql._number_page(panels, [], grid) == {"A": 0, "B": 2, "C": 4}
    assert [p["value"][:3] for x in panels for p in x.patches] == ["(c)", "(d)", "(e)", "(f)"]


@pytest.mark.parametrize("kind", ["title_left", "title", "title_right"])
@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        (["(a)信号", "(b)响应"], ["(c)信号", "(d)响应"]),
        (["(a)Signal", "(b)Response"], ["(c)Signal", "(d)Response"]),
        (["（a）信号", "（b）响应"], ["（c）信号", "（d）响应"]),
        (["（a） 信号", "（b） 响应"], ["（c） 信号", "（d） 响应"]),
        (["（a）pH", "（b）pKa"], ["（c）pH", "（d）pKa"]),
        (["（A）", "（B）"], ["（C）", "（D）"]),
    ],
)
def test_full_width_and_unspaced_titles_only_change_the_letter(kind, texts, expected):
    m = _paper(texts, kind=kind)
    p = _panel("A", m)
    assert ql.own_letters(m) == [0, 1]
    assert ql._number_page([p], [], None, {0, 1}) == {"A": 2}
    assert [x["value"] for x in p.patches] == expected


def test_full_width_plain_text_above_the_axes_is_numbered():
    m = _paper(["（a）信号", "（b） 响应"], kind="texts_0")
    assert ql.own_letters(m) == [0, 1]


def test_half_bracket_left_titles_are_numbered_but_plain_text_is_not():
    texts = ["a) First", "b) Second"]
    assert ql.own_letters(_paper(texts)) == [0, 1]
    assert not ql.own_letters(_paper(texts, kind="texts_0"))


def _title(m, axis, kind, text):
    """给夹具图再添一个标题；位置照同一种对齐的那一个。"""
    ref = _paper([text, text], kind=kind)
    el = next(e for e in ref["elements"] if e["gid"] == f"axes_{axis}.{kind}")
    m["elements"].append(el)


@pytest.mark.parametrize(
    "extra",
    [
        [(0, "title_left", "(a) Also"), (1, "title_left", "(b) Also")],
        [(0, "title_left", "(a) Only")],
        [(0, "title_left", "c")],
        [(1, "title_right", "(c)")],
    ],
)
def test_a_second_lettered_title_keeps_centred_titles_as_before(extra):
    m = _paper(["(b) Signal", "(c) Response"], kind="title")
    assert ql.own_letters(m) == [1, 2]
    before = len(m["elements"])
    for axis, kind, text in extra:
        _title(m, axis, kind, text)
    assert len(m["elements"]) == before + len(extra)
    got = qf.analyze(m).attached
    # 左标题自己成套时照旧认左标题，其余情形一个都不认
    assert [lab.gid.rpartition(".")[2] for lab in got] == (
        ["title_left"] * 2 if len(extra) == 2 else []
    )


def test_unlettered_side_titles_do_not_hide_centred_letters():
    m = _paper(["(a) Signal", "(b) Response"], kind="title")
    _title(m, 0, "title_left", "A")
    _title(m, 1, "title_right", "n = 12")
    assert ql.own_letters(m) == [0, 1]


@pytest.mark.parametrize(
    "defect", ["mixed_align", "moved", "moved_right", "stray_left", "wrong_owner", "one_axes"]
)
def test_centred_letters_need_one_aligned_title_on_every_axes(defect):
    m = _paper(["(a) Signal", "(b) Response"], kind="title")
    second = m["elements"][-1]
    if defect == "mixed_align":
        m["elements"].pop()
        _title(m, 1, "title_right", "(b) Response")
    elif defect == "moved":
        second["bbox"][0] -= 0.09
    elif defect == "moved_right":
        m = _paper(["(a) Signal", "(b) Response"], kind="title_right")
        m["elements"][-1]["bbox"][0] -= 0.09
    elif defect == "stray_left":
        _title(m, 0, "title_left", "(a) Far")
        m["elements"][-1]["bbox"][0] += 0.2  # 离开左上角，但仍是这张图里的另一套字母
    elif defect == "wrong_owner":
        second["gid"] = "axes_2.title"
    else:
        m["elements"] = m["elements"][:3]
    assert qf.analyze(m).label_mode == "canvas"
    assert not ql.own_letters(m)


RENDER = r"""
import json, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
import logging; logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import manifest, overrides

out = []
for loc, layout in [("center", "constrained"), ("right", "constrained"), ("center", None)]:
    fig, axes = plt.subplots(1, 2, figsize=(4.7, 2.2), layout=layout)
    for ax, text in zip(axes, ["(a) Signal intensity over time", "(b) 响应"]):
        ax.plot([1, 2, 3])
        ax.set_title(text, loc=loc)
    state = overrides.FigState(fig)
    manifest.instrument(state)
    before = manifest.build_manifest(state, "S")
    edits = [
        {"gid": f"axes_{i}.title" + ("" if loc == "center" else "_right"), "prop": "text",
         "value": f"({c}) New"}
        for i, c in enumerate("cd")
    ]
    warnings = overrides.apply(state, edits)
    out.append({
        "loc": loc, "before": before, "after": manifest.build_manifest(state, "S"),
        "warnings": [str(w) for w in warnings or []],
        "titles": [[ax.get_title(loc=x) for x in ("left", "center", "right")] for ax in axes],
    })
print(json.dumps(out, default=float))
"""


@pytest.mark.skipif(WORKER_PY is None, reason="no worker python with matplotlib")
def test_real_set_title_is_recognised_and_stays_in_its_alignment():
    proc = subprocess.run(
        [str(WORKER_PY), "-c", RENDER, str(SRC), str(SRC / "tavotto" / "engine")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    for case in json.loads(proc.stdout.splitlines()[-1]):
        assert not case["warnings"], case["warnings"]
        assert ql.own_letters(case["before"]) == [0, 1], case["loc"]
        assert ql.own_letters(case["after"]) == [2, 3], case["loc"]
        slot = 1 if case["loc"] == "center" else 2
        assert [t[slot] for t in case["titles"]] == ["(c) New", "(d) New"]
        assert all(sum(map(bool, t)) == 1 for t in case["titles"])


@pytest.mark.parametrize("style", ["{}", "({})", "({})  Area", r"$\mathbf{{{}}}$"])
def test_data_labels_are_not_moved_or_numbered(style):
    m = _paper([style.format(c) for c in "ab"], kind="texts_0", in_data=True)
    assert qf.analyze(m).label_mode == "canvas"
    assert not ql.own_letters(m)
    p = _panel("A", m)
    ql._number_page([p], [], None, {0})
    assert p.patches == []


def test_prefixed_text_in_the_plot_is_not_a_title():
    m = _paper(["(a) normal", "(b) abnormal"], kind="texts_0", in_data=True)
    for e in m["elements"]:
        e.pop("offset_pt", None)
    assert not ql.own_letters(m)


def test_axis_variables_do_not_mask_titles_or_participate_in_renumbering():
    m = _paper(["(a) Scale x", "(b) Scale y"])
    variables = _paper(["x", "y"], kind="texts_0")
    for e in variables["elements"]:
        if e["role"] == "text":
            e["bbox"][1] += 0.15
            m["elements"].append(e)
    p = _panel("A", m)
    assert ql.own_letters(m) == [0, 1]
    assert ql._number_page([p], [], None, {0}) == {"A": 1}
    assert {(patch["gid"], patch["value"]) for patch in p.patches} == {
        ("axes_0.title_left", "(b) Scale x"),
        ("axes_1.title_left", "(c) Scale y"),
    }
    # 有另一个可能是序号的字母时，证据不足，不能改标题。
    m["elements"][-1]["editable"][0]["value"] = "a"
    assert ql.own_letters(m) == []


@pytest.mark.parametrize(
    "defect", ["twice", "zero", "off_axis", "callout", "offset", "wrong_owner"]
)
def test_each_attached_letter_must_belong_to_one_real_title(defect):
    m = _paper(["(a) First", "(b) Second"], kind="texts_0")
    second = m["elements"][-1]
    if defect == "twice":
        m["elements"].append(dict(second, gid="axes_1.texts_1"))
    elif defect == "zero":
        second["bbox"][2] = 0.0
    elif defect == "off_axis":
        second["bbox"][0] = 0.8
    elif defect == "callout":
        second["is_callout"] = True
    elif defect == "offset":
        second["offset_pt"] = [0, 0]
    elif defect == "wrong_owner":
        second["gid"] = "axes_2.texts_0"
    assert qf.analyze(m).label_mode == "canvas"
    assert ql.own_letters(m) == []


def test_attached_letters_need_axis_positions_but_no_redundant_position_patch():
    m = _paper(["(a) First", "(b) Second"])
    p = _panel("A", m)
    base = [{"gid": "figure", "prop": "size_mm", "value": m["size_mm"]}]
    base.extend(
        {"gid": e["gid"], "prop": "position", "value": e["bbox"]}
        for e in m["elements"]
        if e["role"] == "axes"
    )
    assert ql._pinned_compound(p, base)
    assert not ql._pinned_compound(p, base[:-1])
    m["elements"][-1]["bbox"][1] = -0.01
    assert not ql._pinned_compound(p, base)


def test_attached_titles_take_real_space_but_are_not_sent_as_movable_letters(monkeypatch):
    monkeypatch.setattr(ql, "licensed", lambda: True)
    m = _paper(["(a) Area at a", "(b) Band b"])
    p = _panel("A", m)
    seen = []

    def solver(request):
        seen.append(request)
        ops = [dict(op="figure.size", ref="f", w=160, h=100)]
        for axis in request["axes"]:
            x, y, w, h = axis["bbox"]
            ops.append(
                dict(op="axes.position", ref="f", element_ref=axis["ref"], x=x, y=y, w=w, h=h)
            )
        return {"ops": ops}

    out = ql.plan_figure(
        p,
        page={"w": 160, "h": 100},
        target="page",
        profile={},
        label_pt=8,
        solver=solver,
        fix_spec=False,
    )
    assert out["labels"] == []
    assert seen and all(req["label"]["mode"] == "none" for req in seen)
    assert "Area" not in json.dumps(seen) and "Band" not in json.dumps(seen)
    assert all(axis["ink"][1] < axis["bbox"][1] for axis in seen[0]["axes"])
    assert not {p["prop"] for p in out["panels"][0]["patches"]} & {"text", "pos_frac"}
