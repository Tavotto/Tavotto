"""图内排版要分清独立序号、带编号的轴标题和数据旁的文字。"""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from tavotto.engine import quicklayout as ql, quicklayoutfig as qf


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
        els.append(
            {
                "gid": f"{axis}.{kind}",
                "role": "text" if kind == "texts_0" else "title",
                "drag_prop": "pos_frac",
                "bbox": [x, ty, 0.11 if len(text) > 3 else 0.02, 0.032],
                "anchor": [x, ty + 0.02],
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
        ("title_right", ["(a)", "(b)"]),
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
