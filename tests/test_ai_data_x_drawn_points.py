"""数据出图 v2：关系图的横轴「至少 2 个不同取值」按**真画出来的点**判（ADR 0178「修订（2026-12-02）：常数列不当横轴、少于 3 个点先说明」的补充；准则 G-018 / G-038）。

#2526 的 `x_single_valued` 量的是横轴列**整表**的有限取值。漏掉的情形：整列有好几个取值，但别的取值所在的行纵轴都缺失——
横纵配对之后画出来的点全落在同一个横坐标上，仍是一条竖线。

判据的主语：

* 「画出来的点」= 横轴与纵轴**同一行都是有限数值**的行（散点脚本就是这么配对的）；一份配方有多条纵轴时把各条的点并起来。
* 被拒 = `validate_recipe(values=…)` 给出 `x_single_valued`；推荐里不出现 = `default_candidates` 的备选里没有以这一列为横轴的关系图。
* 对照（证明判据没有过宽）：只补上一个纵轴值、让画出来的点有 2 个不同横坐标，同一份配方照旧合格。

边界（如实）：这条要行数据。大表（只有扫描摘要、没有行）仍只按整列判。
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

NONE = R.Confirmed()
HEADER = ["dose", "response", "reading"]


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


def _rows(*, extra_y: bool = False, second: bool = False) -> list[list]:
    """10 行：`dose` 整列有 3 个取值（5.5 ×8、1.0、9.0），但 1.0 与 9.0 那两行的 `response` 缺失——
    配对后 8 个点全在 dose=5.5。`extra_y` 给 dose=1.0 那一行补上 `response`（9 个点、2 个横坐标）；
    `second` 让第二条纵轴 `reading` 在 dose=9.0 那一行有值（`response` 仍缺）。"""
    rows = [[5.5, round(1.0 + 0.37 * i, 2), round(2.0 + 0.11 * i, 2)] for i in range(8)]
    rows.append([1.0, 2.4 if extra_y else "", ""])
    rows.append([9.0, "", 3.3 if second else ""])
    return rows


def _write(folder: Path, rows: list[list]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "t.csv"
    p.write_bytes(
        ("\n".join(",".join(str(c) for c in r) for r in [HEADER, *rows]) + "\n").encode("utf-8")
    )
    return p


def _scatter(y: list[str]) -> R.FigureRecipe:
    return R.FigureRecipe.from_dict(
        {
            "table": "t.csv",
            "family": "relationship",
            "layers": [{"mark": "points"}],
            "y": y,
            "x": "dose",
            "why": "一句话",
        }
    )


def _load(folder: Path):
    return adf.profile_folder(folder), adf.inspect_data_source(folder / "t.csv", None, v2=True)


def _drawn_x(values: adf.DataSummary, x: str, ys: list[str]) -> set[float]:
    """独立于产品代码的配对：同一行横、纵都解析成数值才算一个点。"""
    xi = values.columns.index(x)
    out: set[float] = set()
    for y in ys:
        yi = values.columns.index(y)
        for row in values.rows:
            (cx, vx), (cy, _vy) = adf.parse_cell(row[xi]), adf.parse_cell(row[yi])
            if cx == "numeric" and cy == "numeric":
                out.add(vx)
    return out


def test_fixture_really_has_several_x_values_but_one_drawn_x(tmp_path):
    """前提自检：整列 3 个取值（所以 #2526 的整列判据不拦），配对后只剩 1 个横坐标。"""
    f = tmp_path / "f"
    _write(f, _rows())
    prof, values = _load(f)
    assert not R.single_valued(values, "dose")
    assert _drawn_x(values, "dose", ["response"]) == {5.5}
    # 没有行数据时这条判不出来（如实的边界）：只按整列判，整列不是常数 → 不报
    assert R.validate_recipe(prof, _scatter(["response"]), confirmed=NONE) == []


def test_scatter_whose_drawn_points_share_one_x_is_refused(tmp_path):
    f = tmp_path / "f"
    _write(f, _rows())
    prof, values = _load(f)
    got = R.validate_recipe(prof, _scatter(["response"]), confirmed=NONE, values=values)
    assert [(p.code, p.field, p.detail) for p in got] == [("x_single_valued", "x", "dose")]


def test_one_more_paired_point_with_a_different_x_keeps_the_scatter(tmp_path):
    """对照：只补一个纵轴值——画出 9 个点、2 个不同横坐标，同一份配方合格。"""
    f = tmp_path / "f"
    _write(f, _rows(extra_y=True))
    prof, values = _load(f)
    assert _drawn_x(values, "dose", ["response"]) == {5.5, 1.0}
    assert R.validate_recipe(prof, _scatter(["response"]), confirmed=NONE, values=values) == []


def test_several_y_columns_are_judged_on_the_union_of_their_points(tmp_path):
    """两条纵轴画在同一张图上：`response` 的点全在 5.5，`reading` 另有一个点在 9.0——图上不止一个横坐标，不算竖线。"""
    f = tmp_path / "f"
    _write(f, _rows(second=True))
    prof, values = _load(f)
    assert _drawn_x(values, "dose", ["response"]) == {5.5}
    assert _drawn_x(values, "dose", ["response", "reading"]) == {5.5, 9.0}
    both = R.validate_recipe(prof, _scatter(["response", "reading"]), confirmed=NONE, values=values)
    assert "x_single_valued" not in {p.code for p in both}
    alone = R.validate_recipe(prof, _scatter(["response"]), confirmed=NONE, values=values)
    assert "x_single_valued" in {p.code for p in alone}


def test_a_whole_column_constant_is_still_reported_once(tmp_path):
    """整列就是常数的情形两处判据都成立：只报一次。"""
    f = tmp_path / "f"
    _write(f, [[5.5, round(1.0 + 0.37 * i, 2), 2.0] for i in range(8)])
    prof, values = _load(f)
    got = R.validate_recipe(prof, _scatter(["response"]), confirmed=NONE, values=values)
    assert [p.code for p in got] == ["x_single_valued"]


def test_recommendation_does_not_offer_the_vertical_line_scatter(tmp_path):
    """推荐里没有「以 dose 为横轴、response 为纵轴」的关系图；对照表里有。"""

    def scatter_offered(rows: list[list]) -> bool:
        f = tmp_path / f"f{len(list(tmp_path.iterdir()))}"
        _write(f, rows)
        prof, values = _load(f)
        picks: dict = {"x": "dose", "y": "response"}
        key_of = {"pick_value": "y", "pick_group": "group", "pick_x": "x"}
        res = None
        for _ in range(6):
            res = R.default_candidates(
                prof, table="t.csv", confirmed=NONE, values=values, picks=picks
            )
            key = key_of.get(getattr(res, "question_code", ""))
            if key is None:
                break
            picks[key] = "unsure"
        recipes = [c.recipe for c in getattr(res, "items", [])]
        return any(
            r.family == "relationship" and r.x == "dose" and "response" in r.y for r in recipes
        )

    assert scatter_offered(_rows(extra_y=True)) is True
    assert scatter_offered(_rows()) is False
