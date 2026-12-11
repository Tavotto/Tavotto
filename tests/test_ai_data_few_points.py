"""数据出图 v2：少于 3 行先说明、不直接出图，「仍然绘图」才画（ADR 0178「修订（2026-12-02）：常数列不当横轴、少于 3 个点先说明」；准则 G-068）。

判据的主语：

* 「点太少」量的是**选中这张表的数据行数**（`row_count` / `len(rows)`：表头之后、去掉纯空行的行；合画是拼好那张表的总行数）——不是某一列去掉缺失后还剩几个，也不是分组数。
  `< R.MIN_POINTS`（3）才拦；3 行的表与从前逐字相同。
* 拦下来的响应是 `kind == "nothing"`、`reasons == ["too_few_points"]`、`params == {"n": 实际行数}`。
* 「仍要画」是闭集回答 `answers.few_points == "draw"`：只放开「少于 3 行」这一条，别的判据（拟合线每组 ≥ 6、箱线每组 ≥ 5、直方图 ≥ 10……）一个不放宽；
  不算接管列角色（`_user_took_over`），响应如实带 `few_points: {"n": N}`，备选的 `facts.rows` / `drawn` 是真实点数。
* 本来就画不了的表（没有数值列等）仍报原来的原因：「仍要画」对它是死路，不能被「点太少」盖住。
"""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as P,
    ai_data_recipe as R,
    ai_data_roles as ROLES,
)
from tavotto.engine.agent_runner import wires

HEADER = ["step", "probe_atom_id", "dx", "potential_energy", "fx", "fy"]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network touched")

    monkeypatch.setattr(wires, "post_json", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")
    ROLES.reset_for_tests()
    yield
    ROLES.reset_for_tests()


def _rows(n: int) -> list[list]:
    return [
        [
            i,
            15877,
            round(i * 0.1 - 0.05, 3),
            round(-3167064.79 + 7 * i * i, 2),
            60 + 3 * i,
            -61 + (i % 3),
        ]
        for i in range(n)
    ]


def _put(tmp_path: Path, n: int, header=HEADER, rows=None) -> Path:
    root = tmp_path / "view"
    d = root / "data"
    d.mkdir(parents=True, exist_ok=True)
    rows = rows if rows is not None else _rows(n)
    (d / "prepared.csv").write_bytes(
        ("\n".join(",".join(str(c) for c in r) for r in [header, *rows]) + "\n").encode("utf-8")
    )
    return root


def _propose(root: Path, **answers):
    return P.propose(
        root,
        project="p",
        folder="data",
        table="prepared.csv",
        render="lazy",
        understand=False,
        **({"answers": answers} if answers else {}),
    )


# =========================================================================== 少于 3 行：说明，不出图
@pytest.mark.parametrize("n", [1, 2])
def test_fewer_than_three_rows_says_so_and_draws_nothing(tmp_path, n):
    out = _propose(_put(tmp_path, n))
    assert out["kind"] == "nothing"
    assert out["reasons"] == ["too_few_points"]
    assert out["params"] == {"n": n}
    assert "items" not in out


@pytest.mark.parametrize("n", [1, 2])
def test_a_suggested_axis_does_not_get_around_it(tmp_path, n):
    """AI 建议了横轴 / 纵轴（`answers.x` / `y`）：同样先说明，不出一张一两个点的散点。"""
    out = _propose(_put(tmp_path, n), y="fx", x="dx")
    assert (out["kind"], out["reasons"], out["params"]) == ("nothing", ["too_few_points"], {"n": n})


def test_three_rows_draw_as_before(tmp_path):
    out = _propose(_put(tmp_path, 3))
    assert out["kind"] == "candidates"
    assert "few_points" not in out and "params" not in out
    # 宽表有 6 列：默认画前 3 条系列（ADR 0178 修订 2026-12-09），点数在每条线的 `series_facts` 里
    assert out["items"][0]["series_facts"]["rows"] == 3


def test_the_question_is_not_asked_first(tmp_path):
    """两个数值列分不清谁是测量值（本来要问「画哪一列」）的一两行表：先说「只有 N 个值」，不先问一道题。"""
    rows = [[1.0, 2.0, 3.0], [2.0, 5.0, 1.0]]
    root = _put(tmp_path, 0, header=["a", "b", "c"], rows=rows)
    out = P.propose(root, project="p", folder="data", table="prepared.csv", understand=False)
    assert out["kind"] == "nothing" and out["reasons"] == ["too_few_points"]


def test_a_table_that_cannot_be_drawn_anyway_keeps_its_own_reason(tmp_path):
    """没有数值列的一行表：原因仍是 `no_usable_table` / `no_numeric_column`，不被「点太少」盖住（那样「仍然绘图」就是死路）。"""
    root = _put(tmp_path, 0, header=["name", "note"], rows=[["a", "x"], ["b", "y"]])
    out = _propose(root)
    assert out["kind"] == "nothing" and "too_few_points" not in out["reasons"]


def test_the_row_count_is_the_tables_not_the_columns_valid_cells(tmp_path):
    """主语是整张表的数据行数：3 行里纵轴只有 1 个有效值，仍按「3 行」判（不在这条判据里）；纯空行不算数据行。"""
    rows = [
        [0, 1, 0.1, 5, "", 1],
        [1, 1, 0.2, 6, "", 2],
        [2, 1, 0.3, 7, 9, 3],
        ["", "", "", "", "", ""],
    ]
    out = _propose(_put(tmp_path, 0, rows=rows))
    assert out["kind"] != "nothing" or out["reasons"] != ["too_few_points"]


# =========================================================================== 仍然绘图
@pytest.mark.parametrize("n", [1, 2])
def test_draw_anyway_gives_candidates_with_the_true_point_count(tmp_path, n):
    out = _propose(_put(tmp_path, n), few_points="draw")
    assert out["kind"] == "candidates" and out["items"]
    assert out["few_points"] == {"n": n}
    for it in out["items"]:
        assert it["facts"]["rows"] == n and it["facts"]["drawn"] == n


def test_draw_anyway_does_not_relax_other_thresholds(tmp_path):
    """拟合线每组 ≥ 6、箱线每组 ≥ 5、直方图每组 ≥ 10：开关只放开「少于 3 行」，别的一个不放宽。"""
    for n in (1, 2):
        out = _propose(_put(tmp_path, n), few_points="draw")
        for it in out["items"]:
            marks = {layer["mark"] for layer in it["values"]["layers"]}
            assert not marks & {"fit_line", "box", "violin", "hist", "density"}, (n, marks)
    # 同样的规则在配方层直接判：2 行的拟合线 / 箱线仍被拒
    root = _put(tmp_path, 2)
    prof = adf.profile_folder(root / "data")
    values = adf.inspect_data_source(root / "data" / "prepared.csv", None, v2=True)
    fit = R.FigureRecipe.from_dict(
        {
            "table": "prepared.csv",
            "family": "relationship",
            "layers": [
                {"mark": "points"},
                {"mark": "fit_line", "summary": "none", "role": "overlay"},
            ],
            "y": ["fx"],
            "x": "dx",
            "why": "一句话",
        }
    )
    assert "fit_line_n_small" in {
        p.code for p in R.validate_recipe(prof, fit, confirmed=R.Confirmed(), values=values)
    }


def test_few_points_answer_is_a_closed_set(tmp_path):
    for bad in ("yes", "true", "", "DRAW", "draw "):
        out = _propose(_put(tmp_path, 2), few_points=bad)
        assert out["kind"] == "nothing" and out["reasons"] == ["too_few_points"], bad
    assert "few_points" not in P.parse_answers({"few_points": "yes"})
    assert P.parse_answers({"few_points": "draw"}) == {"few_points": "draw"}


def test_few_points_does_not_count_as_taking_over_the_roles():
    """它不是列角色：不进 `_user_took_over`（与 `purpose` / `error` 同理）。"""
    assert P._user_took_over({"few_points": "draw"}) is False


def test_three_rows_with_the_switch_are_unchanged_and_carry_no_marker(tmp_path):
    a = _propose(_put(tmp_path, 3))
    b = _propose(_put(tmp_path, 3), few_points="draw")
    assert "few_points" not in b
    assert [i["title_code"] for i in a["items"]] == [i["title_code"] for i in b["items"]]


# =========================================================================== 合画与已汇总的表
def _summ(tmp_path, header, rows):
    return _put(tmp_path, 0, header=header, rows=rows)


@pytest.mark.parametrize(
    "header,rows",
    [
        (["group", "mean_resp", "sd"], [["ctrl", 3.1, 0.4], ["drug", 5.2, 0.6]]),
        (["group", "mean_resp", "sd", "n"], [["ctrl", 3.1, 0.4, 12], ["drug", 5.2, 0.6, 11]]),
    ],
)
def test_a_two_row_summarised_table_is_not_stopped_and_draws_error_bars(tmp_path, header, rows):
    """已汇总的表（每个位置一行 + 配得上的误差列）：两组各一行是常见的图，每一行背后是许多观测——这道门让路，照常出带误差线的备选，与改动前一致。"""
    out = _propose(_summ(tmp_path, header, rows))
    assert out["kind"] == "candidates"
    assert out["items"][0]["title_code"] in ("points_err", "bar_err")
    assert "few_points" not in out and "params" not in out


def test_a_two_row_table_with_an_invalid_error_column_is_still_stopped(tmp_path):
    """误差列过不了 `_summarised_shape`（名字认不出是误差量）：不是已汇总形状，仍是「只有 2 个点」。"""
    out = _propose(
        _summ(tmp_path, ["group", "mean_resp", "other"], [["ctrl", 3.1, 0.4], ["drug", 5.2, 0.6]])
    )
    assert (out["kind"], out["reasons"], out["params"]) == ("nothing", ["too_few_points"], {"n": 2})


def test_a_one_row_summarised_table_is_still_stopped(tmp_path):
    """1 行的汇总表：一组没有可比的第二组，仍拦。"""
    out = _propose(_summ(tmp_path, ["group", "mean_resp", "sd"], [["ctrl", 3.1, 0.4]]))
    assert (out["kind"], out["reasons"], out["params"]) == ("nothing", ["too_few_points"], {"n": 1})


def test_a_two_row_ranking_table_is_still_stopped(tmp_path):
    """2 行的排序表（一个类别一个值、没有误差列）不是已汇总形状：仍拦。"""
    out = _propose(_summ(tmp_path, ["city", "population"], [["a", 10], ["b", 20]]))
    assert (out["kind"], out["reasons"]) == ("nothing", ["too_few_points"])


def test_a_three_row_summarised_table_is_unchanged(tmp_path):
    out = _propose(
        _summ(
            tmp_path,
            ["dose", "mean_resp", "sd"],
            [["ctrl", 3.1, 0.4], ["low", 4.0, 0.5], ["high", 5.2, 0.6]],
        )
    )
    assert out["kind"] == "candidates" and out["items"][0]["title_code"] in (
        "points_err",
        "bar_err",
    )
