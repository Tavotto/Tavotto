# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""数值矩阵多给一张热图备选；话里明说热图 / 矩阵才排第一（ADR 0178 修订 2026-12-15，维护者裁决；评审 RC-H07）。

判据的主语：备选里有没有热图、排第几、画进 PDF 的色阵（行 × 列、原值），以及别的表一张都不多。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto.engine import ai_data_purpose as P, ai_data_template as T
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

GENES = (
    "gene,s1,s2,s3,s4,s5,s6\n"
    "ACTB,7.52,7.15,9.06,7.88,8.39,7.14\n"
    "GAPDH,8.77,9.29,9.10,9.42,9.98,9.73\n"
    "TP53,7.83,10.98,10.22,8.66,10.31,10.72\n"
    "MYC,13.10,10.35,12.81,11.31,11.26,11.43\n"
    "IL6,8.77,8.65,7.84,7.55,6.63,7.03\n"
    "TNF,9.94,8.24,9.54,9.35,9.13,8.25\n"
    "VEGFA,10.70,9.12,9.80,10.11,9.55,10.02\n"
)


def run(project, text, hint=None, **answers):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False, hint=hint, answers=answers).get_json()
    assert out["kind"] == "candidates", out
    return out


def codes(out):
    return [i["title_code"] for i in out["items"]]


@pytest.mark.parametrize(
    ("hint", "said"),
    [
        ("画个热图", True),
        ("用热力图看表达", True),
        ("show a heatmap", True),
        ("heat map please", True),
        ("看看这个表达矩阵", True),
        ("不要热图，比较各样本", False),
        ("比较各样本", False),
        (None, False),
    ],
)
def test_only_explicit_heatmap_wording_counts(hint, said):
    assert P.said_heatmap(hint) is said


def test_a_matrix_gets_a_heatmap_as_the_last_alternative(project):
    out = run(project, GENES)
    assert codes(out)[-1] == "heatmap" and codes(out)[0] != "heatmap"
    assert len(codes(out)) <= 4


def test_saying_heatmap_puts_it_first_and_it_draws_the_raw_values(project):
    _m, client, figs, _state = project
    out = run(project, GENES, "画个热图")
    assert codes(out)[0] == "heatmap" and out["items"][0]["recommended"]
    done = commit(client, out["session"], out["items"][0]["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    text = script.read_text(encoding="utf-8")
    assert "matrix_data(header, rows, X, COLS)" in text and "CMAP = 'viridis'" in text


def test_echoing_the_heatmap_roles_back_keeps_the_heatmap(project):
    cols = ["s1", "s2", "s3", "s4", "s5", "s6"]
    again = run(project, GENES, "画个热图", x="gene", y=cols, group="none")
    assert codes(again)[0] == "heatmap"
    other = run(project, GENES, None, y=["s1", "s2"])
    assert "heatmap" not in codes(other)


def test_confirming_independent_samples_keeps_the_heatmap(project):
    out = run(project, GENES, "画个热图", design="independent")
    assert codes(out)[0] == "heatmap"


def test_a_heatmap_request_stays_first_when_the_words_also_imply_a_purpose(project):
    cols = ["s1", "s2", "s3", "s4", "s5", "s6"]
    out = run(project, GENES, "用热图看分布", x="none", y=cols, group="none")
    assert codes(out)[0] == "heatmap" and out["items"][0]["recommended"], codes(out)


@pytest.mark.parametrize(
    "text",
    [
        GENES.replace(
            "TP53,7.83,10.98,10.22,8.66,10.31,10.72", "TP53,,,,,,"
        ),  # 一整行都空（缺一格留白，见下）
        GENES.replace("TNF,", "ACTB,"),  # 名字重复
        "\n".join(GENES.splitlines()[:5]) + "\n",  # 只有 4 行
        "gene,s1,s2,s3\nA,1,2,3\nB,2,3,4\nC,3,4,5\nD,4,5,6\nE,5,6,7\nF,6,7,8\n",  # 只有 3 列
        "gene,mass_g,len_cm,s3,s4\nA,1,2,3,4\nB,2,3,4,5\nC,3,4,5,6\nD,4,5,6,7\nE,5,6,7,8\nF,6,7,8,9\n",  # 单位不同
        "sample,a,b,c,d\nS1,40,30,20,10\nS2,25,25,25,25\nS3,10,20,30,40\nS4,50,20,20,10\nS5,30,30,30,10\nS6,20,20,20,40\n",  # 构成
    ],
    ids=["empty_row", "duplicate", "few_rows", "few_cols", "units", "composition"],
)
def test_anything_unclear_gets_no_heatmap(project, text):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False, hint="画个热图").get_json()
    assert "heatmap" not in [i["title_code"] for i in out.get("items") or []]


def test_a_missing_cell_is_left_blank_and_the_heatmap_is_still_given(project):
    """空格子留白（维护者 2026-12-21 Desk c-36d7fbfabc；原来缺一格就整张不给）：热图照样给、真画得出。"""
    out = run(project, GENES.replace("TP53,7.83", "TP53,"), "画个热图")
    assert codes(out)[0] == "heatmap"


def test_the_model_cannot_write_a_heatmap(tmp_path: Path):
    """热图只作规则给的备选：模型写的矩阵配方解析时丢掉；告诉模型能画什么时也不列这一族。"""
    from tavotto.engine import ai_data_figure as adf, ai_data_model as M, ai_data_recipe as R

    (tmp_path / "t.csv").write_text(GENES, encoding="utf-8")
    profile = adf.profile_folder(tmp_path)
    entry = profile.tables[0]
    raw = {
        "table": entry.path,
        "sheet": None,
        "family": "matrix",
        "layers": [{"mark": "heatmap", "summary": "none", "role": "main"}],
        "coord": "cartesian",
        "x": "gene",
        "y": ["s1", "s2", "s3", "s4"],
        "group": None,
        "facet": None,
        "unit": None,
        "paired": False,
        "order": "as_given",
        "scale": "linear",
        "why": "看表达模式",
    }
    values = adf.inspect_data_source(tmp_path / "t.csv", v2=True)
    kept, dropped, _moved = M.parse_recipes(
        profile, {"recipes": [raw]}, confirmed=R.Confirmed(), values=values
    )
    assert not kept and [d.codes for d in dropped] == [(M.NOT_RENDERABLE,)]
    elig = {e.family: e for e in R.eligible(entry, R.Confirmed(), values=values)}
    assert elig["matrix"].renderable is False


def test_matrix_data_keeps_rows_columns_and_raw_values():
    d = T.matrix_data(["g", "a", "b"], [["x", "1", "-2"], ["y", "3", "4"]], "g", ["a", "b"])
    assert d["names"] == ["x", "y"] and d["cols"] == ["a", "b"]
    assert d["z"] == [[1.0, -2.0], [3.0, 4.0]] and (d["lo"], d["hi"]) == (-2.0, 4.0)


def _tall_matrix(nrows, ncols):
    import random

    rng = random.Random(1201)
    return (
        "\n".join(
            ",".join(row)
            for row in [
                ["Feature", *[f"Sample_{j}" for j in range(ncols)]],
                *[
                    [f"Feature_{i}", *[str(round(rng.uniform(0.1, 0.8), 4)) for _ in range(ncols)]]
                    for i in range(nrows)
                ],
            ]
        )
        + "\n"
    )


def test_tall_heatmap_keeps_every_cell_when_labels_are_spaced(project):
    text = _tall_matrix(200, 40)
    out = run(project, text, hint="heatmap")
    assert codes(out)[0] == "heatmap"
    v = out["items"][0]["values"]
    assert v["x"] == "Feature" and len(v["y"]) == 40
    header, *rows = [line.split(",") for line in text.splitlines()]
    data = T.matrix_data(header, rows, v["x"], v["y"])
    assert data["z"] == [[float(cell) for cell in r[1:]] for r in rows]
    _m, client, _figs, _s = project
    done = commit(client, out["session"], out["items"][0]["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()


@pytest.mark.parametrize("shape", [(201, 15), (100, 41)])
def test_outsize_matrix_is_not_truncated(project, shape):
    assert "heatmap" not in codes(run(project, _tall_matrix(*shape), hint="heatmap"))
