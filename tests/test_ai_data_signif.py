"""显著性标注（ADR 0178 修订 2026-12-25）：用户填的两组与 P 值 → 比较图上的括号；不填就与从前逐字相同，这里不做任何检验。"""

from __future__ import annotations

import random

import pytest

from tavotto.engine import ai_data_propose as prop, ai_data_signif as sig, ai_data_template as tpl

pytest.importorskip("matplotlib")

GROUPS = {"对照": 40, "低剂量": 60, "高剂量": 90}

#: 与 `web/src/lib/signif.test.ts` 的同一张表：前端放行的，后端必须认
P_CASES = {
    "0.004": "0.004",
    " .03 ": "0.03",
    "0.0400": "0.0400",
    "1": "1",
    "1.2e-9": "1.2e-9",
    "1E-05": "1e-5",
    "<0.001": "<0.001",
    "＜ .05": "<0.05",
    "0": None,
    "1.01": None,
    "-0.1": None,
    "<0.1": None,
    "": None,
    "ns": None,
    "0,004": None,
    "0.0.1": None,
}


@pytest.mark.parametrize(("text", "want"), P_CASES.items())
def test_p_values_as_typed(text, want):
    assert sig.parse_p(text) == want


@pytest.mark.parametrize(
    ("p", "mark"),
    [
        ("0.0009", "***"),
        ("<0.001", "***"),
        ("0.001", "**"),
        ("0.01", "*"),
        ("0.0499", "*"),
        ("<0.05", "*"),
        ("0.05", "ns"),
        ("0.6", "ns"),
    ],
)
def test_stars(p, mark):
    assert sig.label(p, "star") == mark


def test_p_text():
    assert sig.label("0.004", "p") == r"$P$ = 0.004"
    assert sig.label("<0.001", "p") == r"$P$ < 0.001"
    assert sig.label("1.2e-9", "p") == r"$P$ = 1.2 $\times$ 10$^{-9}$"


def pair(a, b, p, ga="", gb=""):
    return {"a": [a, ga], "b": [b, gb], "p": p}


@pytest.mark.parametrize(
    "raw",
    [
        [],
        {"as": "stars", "pairs": []},
        {"as": "star"},
        {"as": "star", "pairs": [pair("A", "A", "0.1")]},
        {"as": "star", "pairs": [pair("A", "B", "")]},
        {"as": "star", "pairs": [pair("A", "B", "0.1"), pair("B", "A", "0.2")]},
        {"as": "star", "pairs": [{"a": "A", "b": "B", "p": "0.1"}]},
        {"as": "star", "pairs": [{"a": ["A", ""], "b": ["B", ""], "p": 0.1}]},
    ],
)
def test_malformed_marks_are_refused(raw):
    with pytest.raises(prop.ProposeError):
        prop.parse_answers({"signif": raw})


def test_no_marks_is_the_same_as_never_asked():
    assert prop.parse_answers({"signif": {"as": "p", "pairs": []}}) == {}
    assert prop.parse_answers({"signif": None}) == {}


@pytest.fixture
def ask(tmp_path):
    rng = random.Random(1)
    rows = [f"{g},{rng.gauss(m, 6):.2f}" for g, m in GROUPS.items() for _ in range(8)]
    (tmp_path / "a.csv").write_text("分组,距离\n" + "\n".join(rows) + "\n", encoding="utf-8")

    def run(signif=None, **more):
        answers = {"design": "independent", **more}
        if signif is not None:
            answers["signif"] = signif
        out = prop.propose(
            tmp_path, project="t", folder=None, table="a.csv", answers=answers, render="lazy",
            understand=False,
        )  # fmt: skip
        assert out["kind"] == "candidates"
        sess = prop.get_session("t", out["session"])
        scripts = {
            i.code: next(sess.dir.rglob(f"{i.stem}.py")).read_text("utf-8")
            for i in sess.items.values()
        }
        return {i["title_code"]: i for i in out["items"]}, scripts

    return run


def test_marks_reach_every_comparison_figure_and_only_those(ask):
    marks = {
        "as": "star",
        "pairs": [pair("对照", "低剂量", "0.004"), pair("高剂量", "没有这组", "0.1")],
    }
    plain, before = ask()
    items, after = ask(marks)
    at = [[g, ""] for g in GROUPS]
    assert [i["title_code"] for i in items.values()] == [i["title_code"] for i in plain.values()]
    assert items["points_mean"]["signif"] == {"at": at, "count": 1}, "对不上的那一处不画"
    assert plain["points_mean"]["signif"] == {"at": at, "count": 0}
    assert "MARKS = [('对照', '', '低剂量', '', '**')]" in after["points_mean"]
    assert "signif" not in items["ecdf_groups"], "累积分布没有并排的组"
    assert "MARKS" not in "".join(before.values()) + after["ecdf_groups"]
    # 标注不进来源注释（名字多了会撑破上限）
    head = after["points_mean"][:4000]
    assert tpl.parse_source_comment(head) == tpl.parse_source_comment(before["points_mean"][:4000])
    assert tpl.parse_source_comment(head) is not None


@pytest.fixture(autouse=True)
def _bundled_font():
    """测试画布用 matplotlib 自带的字体，不依赖本机装了什么。"""
    import matplotlib

    with matplotlib.rc_context({"font.family": "STIXGeneral", "mathtext.fontset": "stix"}):
        yield


def drawn(marks, cells, *, scale="linear", ng=1, height=2.4):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(3.2, height))
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    groups = [""] if ng == 1 else [f"g{i}" for i in range(ng)]
    cats = list(cells)
    for ci, c in enumerate(cats):
        for gi in range(ng):
            vals = cells[c]
            ax.scatter([tpl.cell_pos(ci, gi, ng)] * len(vals), vals, s=9)
    ax.set_xlim(-0.6, len(cats) - 0.4)
    ax.set_yscale(scale)
    fig.tight_layout()
    d = {"cats": cats, "groups": groups}
    tpl.signif_marks(fig, ax, d, marks, 8.0, 0.75)
    return fig, ax, d


def boxes(fig, ax):
    r = fig.canvas.get_renderer()
    arts = ax._tavotto_signif  # 括号、文字成对登记
    paths = [ax.transData.transform(p.get_path().vertices) for p in arts[::2]]
    return paths, [t.get_window_extent(r) for t in arts[1::2]]


CELLS = {f"G{i}": [10 + 5 * i, 14 + 5 * i, 18 + 5 * i] for i in range(6)}


@pytest.mark.parametrize("scale", ["linear", "log"])
@pytest.mark.parametrize(
    "ends",
    [
        [(0, 1), (1, 2)],
        [(0, 5), (0, 1), (4, 5), (1, 4)],
        [(i, j) for i in range(6) for j in range(i)],
    ],
    ids=["touching", "nested", "all-15"],
)
def test_brackets_clear_the_data_and_each_other(scale, ends):
    marks = [(f"G{a}", "", f"G{b}", "", r"$P$ = 0.0002") for a, b in ends]
    fig, ax, _ = drawn(marks, CELLS, scale=scale)
    low = ax.get_ylim()[0]
    assert low < 10
    paths, texts = boxes(fig, ax)
    assert len(paths) == len(texts) == len(ends)
    top = ax.bbox.y1
    for k, (p, t) in enumerate(zip(paths, texts)):
        assert t.y1 <= top + 1, "不出图框"
        x0, x1 = p[:, 0].min(), p[:, 0].max()
        for ci, vals in enumerate(CELLS.values()):
            x, y = ax.transData.transform((ci, max(vals)))
            if x0 - 1 <= x <= x1 + 1:
                assert p[:, 1].min() > y, "在它跨过的数据之上"
        for q, u in list(zip(paths, texts))[k + 1 :]:
            if q[:, 0].max() >= x0 and q[:, 0].min() <= x1:
                first, second = sorted([(p, t), (q, u)], key=lambda it: it[0][:, 1].min())
                assert second[0][:, 1].min() >= first[1].y1 - 1, "上下两处不相碰"


def test_drawing_again_replaces_instead_of_adding():
    marks = [("G0", "", "G1", "", "*")]
    fig, ax, d = drawn(marks, CELLS)
    before = ax.get_ylim()
    tpl.signif_marks(fig, ax, d, marks, 8.0, 0.75)
    assert len(ax.patches) == len(ax.texts) == 1
    assert ax.get_ylim() == pytest.approx(before)


def test_marks_between_groups_inside_one_category():
    fig, ax, _ = drawn([("G0", "g0", "G0", "g1", "*")], CELLS, ng=2)
    xs = ax.patches[0].get_path().vertices[:, 0]
    assert (xs.min(), xs.max()) == pytest.approx((-0.2, 0.2))
