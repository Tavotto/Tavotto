"""数据出图 v2：点名的横轴已被采用为类别轴时，不再附「指定的横轴未采用」（ADR 0178 修订 2026-12-05）。

`x_not_usable` 这条说明的意思是「你点名的横轴**没被采用**」。#2597 / #2605 之后，列名像个体编号（`specimen` / `sample` 一类，
`id_like` 按**列名**判）的文字列可以被用户点成类别横轴并真的画出来——图用了它，话却仍说「未采用：编号列不能作为横轴」。

判据的主语：

* **量的对象**：`propose` 的响应——备选的配方（图是不是真用这一列当类别轴）与 `dropped` 里的 `x_not_usable`。
* **采用 = 某个备选的配方把这一列用作 `x` / `group` / `facet`**；采用了就不许再附这句。
* **原有情形不变**（对照）：数值样的编号列（个体编号 1..N）被点名当横轴，规则不采用它，说明照旧。

数据是手写的合成表，列名与名字都是 ASCII；不渲染、不调用任何外部模型。
"""

from __future__ import annotations

import csv
import socket
from pathlib import Path

import pytest

from tavotto.engine import ai_data_propose as P, ai_data_recipe as R
from tavotto.engine.agent_runner import wires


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


def _table(tmp_path: Path, name: str, header: list[str], rows: list[list]) -> Path:
    f = tmp_path / ("proj_" + name) / "g"
    f.mkdir(parents=True)
    with open(f / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header, *rows])
    return f


def _run(f: Path, answers: dict) -> dict:
    return P.propose(
        f.parent, project="p", folder="g", render="lazy", understand=False, answers=answers
    )


def _x_not_usable(out: dict) -> list[dict]:
    return [d for d in out.get("dropped", []) if d.get("reason_code") == "x_not_usable"]


def _recipe_of(resp: dict, code: str) -> R.FigureRecipe:
    (it,) = [i for i in resp["items"] if i["title_code"] == code]
    _sess, item = P.get_item("p", resp["session"], it["id"])
    return item.recipe


def _names_table(tmp_path: Path, n: int, label: str) -> Path:
    """`label` 是 `specimen` / `sample` 这类像个体编号的列名；名字 S07x… 行序打乱、带字母后缀（不是行序编号）。"""
    rows = [[f"S{(i * 11) % n:02d}x", round(300 + (i * 7) % 31 + i * 0.1, 2)] for i in range(n)]
    return _table(tmp_path, f"{label}{n}", [label, "temp_K"], rows)


@pytest.mark.parametrize(
    ("n", "label", "code"),
    [
        (40, "specimen", "ranking_dots"),  # 31–200 个名字：横向排序点图
        (12, "sample", "ranking_points"),  # ≤ 30 个名字：竖向排序图
    ],
)
def test_a_named_text_x_that_is_used_as_the_category_axis_carries_no_not_used_note(
    tmp_path, n, label, code
):
    out = _run(_names_table(tmp_path, n, label), {"x": label, "y": "temp_K"})
    assert out["kind"] == "candidates"
    assert _recipe_of(out, code).x == label  # 图确实用它当类别轴
    assert _x_not_usable(out) == []  # 所以不许再说「指定的横轴未采用」


def test_the_note_stays_when_a_numeric_id_column_is_refused_as_the_axis(tmp_path):
    """原有情形不变：数值样的编号列（个体编号 1..N）被点名当横轴，规则不采用它，说明照旧。"""
    rows = [[i + 1, round(3 + (i * 7) % 11 + i * 0.1, 2)] for i in range(40)]
    f = _table(tmp_path, "numid", ["subject_id", "value"], rows)
    out = _run(f, {"x": "subject_id", "y": "value"})
    notes = _x_not_usable(out)
    assert notes and notes[0]["params"] == {"column": "subject_id", "why": "id_like"}
    assert all(i["values"].get("x") != "subject_id" for i in out.get("items", []))
