# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""行与列是同一组变量 / 对象的方阵画热图（ADR 0178 修订 2026-12-17，维护者裁决）。

判据的主语：方阵从「画不了」变成唯一的一张热图（第一张即推荐）；相关系数矩阵（对角线 1、值在 [−1, 1]、对称）用红蓝发散色、色阶固定 −1..1；
其他方阵用顺序色、色阶取最小 / 最大；两种都画正方格、列按行的顺序排；认不准的仍回「方阵画不了」。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

CORR = (
    "var,a,b,c,d\n"
    "a,1.00,0.71,-0.12,0.05\n"
    "b,0.71,1.00,-0.30,0.10\n"
    "c,-0.12,-0.30,1.00,-0.64\n"
    "d,0.05,0.10,-0.64,1.00\n"
)
DIST = (
    "site,S1,S2,S3,S4\n"
    "S1,0,12.5,30.1,8.2\n"
    "S2,12.5,0,18.4,20.0\n"
    "S3,30.1,18.4,0,25.7\n"
    "S4,8.2,20.0,25.7,0\n"
)


def run(project, text, hint=None, *, spec=None, **answers):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    kw = {"spec": spec} if spec else {}
    return propose(
        client, render="lazy", understand=False, hint=hint, answers=answers, **kw
    ).get_json()


def codes(out):
    return [i["title_code"] for i in out.get("items") or []]


def script_of(project, out):
    _m, client, figs, _state = project
    done = commit(client, out["session"], out["items"][0]["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    return script.read_text(encoding="utf-8")


def test_a_correlation_matrix_is_one_diverging_heatmap_fixed_at_minus_one_to_one(project):
    out = run(project, CORR)
    assert out["kind"] == "candidates" and codes(out) == ["heatmap_corr"]
    assert out["items"][0]["recommended"]
    text = script_of(project, out)
    assert "CMAP = 'RdBu_r'" in text and "vmin=-1.0, vmax=1.0" in text
    assert "set_aspect('equal')" in text


def test_another_square_matrix_is_one_sequential_heatmap_over_its_own_range(project):
    out = run(project, DIST)
    assert codes(out) == ["heatmap_square"] and out["items"][0]["recommended"]
    text = script_of(project, out)
    assert "CMAP = 'viridis'" in text and 'vmin=d["lo"], vmax=d["hi"]' in text
    assert "set_aspect('equal')" in text


def test_the_gene_by_sample_heatmap_keeps_its_own_drawing(project):
    """「名字列 × 样本列」的热图（#2963）不出正方格、不出发散色。"""
    from tests.test_ai_data_heatmap import GENES

    out = run(project, GENES, "画个热图")
    assert codes(out)[0] == "heatmap"
    text = script_of(project, out)
    assert (
        "set_aspect" not in text
        and "CMAP = 'viridis'" in text
        and 'vmin=d["lo"], vmax=d["hi"]' in text
    )


@pytest.mark.parametrize(
    "text",
    [
        CORR.replace("b,0.71,1.00", "b,0.75,1.00"),  # 不对称
        CORR.replace("c,-0.12,-0.30,1.00", "c,-0.12,-0.30,0.90"),  # 对角线不是 1
        CORR.replace("0.71", "1.71"),  # 超出 [−1, 1]
    ],
    ids=["asymmetric", "diagonal", "out_of_range"],
)
def test_only_a_true_correlation_matrix_gets_the_diverging_scale(project, text):
    assert codes(run(project, text)) == ["heatmap_square"]


@pytest.mark.parametrize(
    "text",
    [
        CORR.replace("c,-0.12,-0.30,1.00,-0.64", "c,-0.12,-0.30,,-0.64"),  # 缺一格
        "var,a,b\na,1,0.5\nb,0.5,1\n",  # 只有两个变量
    ],
    ids=["missing", "two_vars"],
)
def test_anything_unclear_still_says_square_tables_cannot_be_drawn(project, text):
    out = run(project, text)
    assert codes(out) == [] and "matrix_unsupported" in (out.get("reasons") or []), out


def test_a_partial_column_pick_or_confirmed_pairing_gets_no_heatmap(project):
    assert codes(run(project, CORR, y=["a", "b"])) == []
    assert codes(run(project, CORR, design="paired")) == []
    assert codes(run(project, CORR, x="var", y=["a", "b", "c", "d"], group="none")) == [
        "heatmap_corr"
    ]


def test_columns_follow_the_row_order_so_the_diagonal_stays_on_the_diagonal(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("var,c,a,b\na,0.2,1,0.5\nb,-0.1,0.5,1\nc,1,0.2,-0.1\n", encoding="utf-8")
    assert R.square_matrix(adf.inspect_data_source(p, v2=True)) == ("var", ("a", "b", "c"), "corr")


def _rendered_matrix(project, out, monkeypatch):
    """运行生成脚本，检查实际图宽与格内标注。"""
    import runpy
    import sys

    import matplotlib

    matplotlib.use("Agg")
    from matplotlib.figure import Figure

    _m, client, figs, _state = project
    script_of(project, out)
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    seen = []
    monkeypatch.setattr(Figure, "savefig", lambda self, *a, **k: seen.append(self))
    monkeypatch.syspath_prepend(str(script.parent))
    monkeypatch.setattr(sys, "argv", [str(script)])
    # 生成的脚本会在进程内改 rcParams（legend.frameon、pdf.fonttype、字体……）；不还原就污染同一进程里
    # 之后用默认 rc 的用例（分片顺序一变，导出透明用例就红），所以整段放进 rc_context。
    with matplotlib.rc_context():
        runpy.run_path(str(script), run_name="__main__")
    (fig,) = seen
    return fig


def cell_texts(project, out, monkeypatch):
    fig = _rendered_matrix(project, out, monkeypatch)
    return [t.get_text() for t in fig.axes[0].texts]


def test_a_small_square_matrix_labels_every_cell_with_its_value(project, monkeypatch):
    """方阵格内标数值（维护者 2026-12-17 Desk 裁决）：灰度打印也读得出正负；相关系数两位小数、负号用 U+2212。"""
    texts = cell_texts(project, run(project, CORR), monkeypatch)
    assert len(texts) == 16 and texts[0] == "1.00" and "−0.64" in texts


def test_other_square_matrices_take_their_decimals_from_the_magnitude(project, monkeypatch):
    texts = cell_texts(project, run(project, DIST), monkeypatch)
    assert len(texts) == 16 and "12.5" in texts and "30.1" in texts


def test_values_that_do_not_fit_their_cells_are_left_out_together(project, monkeypatch):
    n = 14
    names = [f"v{i}" for i in range(n)]
    rows = [
        names[i] + "," + ",".join("1.00" if i == j else "0.35" for j in range(n)) for i in range(n)
    ]
    text = "var," + ",".join(names) + "\n" + "\n".join(rows) + "\n"
    out = run(project, text)
    assert codes(out) == ["heatmap_corr"]
    assert cell_texts(project, out, monkeypatch) == []


def test_a_small_name_by_sample_heatmap_gets_cell_values(project, monkeypatch):
    from tests.test_ai_data_heatmap import GENES

    texts = cell_texts(project, run(project, GENES, "画个热图"), monkeypatch)
    assert len(texts) == 42 and "13.1" in texts


def test_a_heatmap_of_more_than_a_hundred_cells_gets_no_values(project, monkeypatch):
    from tests.test_ai_data_heatmap import GENES

    header, *rows = GENES.strip().split("\n")
    large = "\n".join([header, *[f"x{k}{r}" for k in range(3) for r in rows]]) + "\n"
    assert cell_texts(project, run(project, large, "画个热图"), monkeypatch) == []


def test_small_nonzero_values_are_never_written_as_zero(project, monkeypatch):
    """小量级的测量值：三位小数全是 0.000，与上了色的格子对不上。改写两位有效数字。"""
    from tests.test_ai_data_heatmap import GENES

    header, *rows = [r.split(",")[:5] for r in GENES.strip().split("\n")]
    tiny = [",".join([name, *(f"{v}e-7" for v in values)]) for name, *values in rows]
    out = run(project, "\n".join([",".join(header), *tiny]) + "\n", "画个热图")
    assert codes(out)[0] == "heatmap"
    texts = cell_texts(project, out, monkeypatch)
    assert len(texts) == 28 and "1.3e\u221206" in texts
    assert all(float(t.replace("\u2212", "-")) != 0 for t in texts)


@pytest.mark.parametrize("double", [False, True])
def test_close_measurements_use_the_available_width_but_respect_journal_limits(
    project, monkeypatch, double
):
    """共同基数较大时保留差异。若刊物只提供单栏且放不下，各格都不写数字。"""
    from tests.test_ai_data_spec import col, journal_spec

    columns = [col("single", 72.0)]
    if double:
        columns.append(col("double", 177.0))
    spec = journal_spec(page_columns=columns, min_effective_font_size_pt=7.0)
    rows = [[f"{3200 + (7 * i + 3 * j) % 29 / 10:.1f}" for j in range(8)] for i in range(6)]
    text = "name,A,B,C,D,E,F,G,H\n" + "".join(
        f"sample{i}," + ",".join(row) + "\n" for i, row in enumerate(rows)
    )
    out = run(project, text, "画个热图", spec=spec)
    assert "spec_fallback" not in out and codes(out)[0] == "heatmap"
    fig = _rendered_matrix(project, out, monkeypatch)
    assert fig.get_figwidth() * 25.4 == pytest.approx(columns[-1]["width_mm"])
    annotations = [t.get_text() for t in fig.axes[0].texts]
    assert annotations == ([v for row in rows for v in row] if double else [])
