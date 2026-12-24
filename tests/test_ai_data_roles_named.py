"""「读懂数据」逐列的笼统判断不换掉「列名写明角色」才认出来的图（ADR 0178 修订 2026-12-23）。

桑基、网络、Tauc、森林图……每一列派什么用场由列名定；模型说「Source 是分组、Flow 是测量值」没有错，但照它套用就只剩一张按组比较的点图。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe, ai_data_roles as R

SANKEY = (
    ["Source", "Target", "Flow"],
    [("A", "C", 8), ("A", "D", 4), ("B", "C", 3), ("B", "D", 6)],
)
FOREST = (
    ["Study", "Odds ratio", "95% CI lower", "95% CI upper"],
    [(f"Trial {i}", 1 + i / 10, 0.7 + i / 10, 1.4 + i / 10) for i in range(6)],
)
TAUC = (
    ["Wavelength (nm)", "Absorbance", "Photon energy (eV)", "Tauc value"],
    [(300 + 5 * i, 1 - i / 40, 4 - i / 20, i**1.5) for i in range(30)],
)
PLAIN = (
    ["Group", "Weight", "Length"],
    [(g, 5 + i * 0.3, 9 - i * 0.2) for g in ("Ctrl", "Drug") for i in range(6)],
)


def _read(tmp_path, header, rows):
    p = tmp_path / "t.csv"
    p.write_text("\n".join(",".join(map(str, r)) for r in [header, *rows]) + "\n", encoding="utf-8")
    return adf.profile_folder(tmp_path).tables[0], adf.inspect_data_source(p, v2=True)


def _answers(entry, values, picks, **more):
    said = {
        c: "group" if values.per_column[c].kind == "text" else "measure" for c in values.columns
    }
    cols = [{"name": c, "role": r} for c, r in said.items()]
    shape = R.validate_roles_shape({"columns": cols, "picks": picks, "cells": [], **more})
    out = R.derive(entry, values, R.Judgement(shape), None)
    assert out.roles and all(said[c] == r for c, r in out.roles)  # 列角色的标注照旧给
    return out.to_payload("t.csv")["answers"]


@pytest.mark.parametrize(
    ("table", "picks"),
    [
        (SANKEY, {"x": "none", "y": ["Flow"], "group": "Source"}),
        (FOREST, {"x": "none", "y": ["95% CI upper"], "group": "none"}),
        (FOREST, {"x": "none", "y": ["Odds ratio", "95% CI lower", "95% CI upper"]}),
        (TAUC, {"x": "Wavelength (nm)", "y": ["Absorbance", "Tauc value"], "group": "none"}),
        (TAUC, {"x": "none", "y": ["Tauc value"], "group": "none"}),
    ],
)
def test_a_figure_named_by_its_columns_is_kept(tmp_path, table, picks):
    entry, values = _read(tmp_path, *table)
    assert recipe.named_figure(entry, values, None, {})
    assert _answers(entry, values, picks) == {}


def test_every_column_is_a_group_does_not_replace_it_either(tmp_path):
    entry, values = _read(tmp_path, *TAUC)
    picks = {"x": "none", "y": list(TAUC[0]), "group": "none"}
    assert _answers(entry, values, picks, layout="groups") == {}


def test_ordinary_tables_are_not_covered(tmp_path):
    entry, values = _read(tmp_path, *PLAIN)
    assert not recipe.named_figure(entry, values, None, {})


def test_without_the_guard_the_same_answer_would_replace_it(tmp_path, monkeypatch):
    entry, values = _read(tmp_path, *SANKEY)
    monkeypatch.setattr(recipe, "named_figure", lambda *a: False)
    assert _answers(entry, values, {"x": "none", "y": ["Flow"], "group": "Source"})


def test_what_the_user_said_or_picked_comes_first(tmp_path):
    entry, values = _read(tmp_path, *TAUC)
    assert not recipe.named_figure(entry, values, "只看 Absorbance", {})
    assert not recipe.named_figure(entry, values, None, {"y": "Absorbance"})
    assert recipe.named_figure(entry, values, None, {"y": "unsure"})
