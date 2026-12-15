"""「读懂数据」笼统的选列不推翻规则按取值认出的结构，也不丢模型自己判成测量值的列（ADR 0178 修订 2026-12-15）。

真机评测（ChatGPT 登录，luna / sol 各 68 表 × 3）：LC-13（实测 vs 预测）、LC-15（每行合计 100 的构成）规则臂都对，模型给
「x = none、y = 全部列」后被改成按列比较；LC-14（loss + acc 四列）sol 只点两列 loss，acc 被丢掉。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_roles as R

CASES = {
    c["id"]: c
    for c in json.loads(
        (Path(__file__).parent / "fixtures/data_figure_cases/layout_cases.json").read_text(
            encoding="utf-8"
        )
    )["cases"]
}


def _answers(tmp_path, cid, columns, picks):
    p = tmp_path / "t.csv"
    p.write_text(next(iter(CASES[cid]["tables"].values())), encoding="utf-8")
    entry = adf.profile_folder(tmp_path).tables[0]
    values = adf.inspect_data_source(p, v2=True)
    cols = [{"name": c, "role": r} for c, r in columns.items()]
    shape = R.validate_roles_shape({"columns": cols, "picks": picks, "cells": []})
    return R.derive(entry, values, R.Judgement(shape), None).to_payload("t.csv")["answers"]


def test_same_quantity_pair_keeps_the_identity_scatter(tmp_path):
    cols = {"measured_MPa": "measure", "predicted_MPa": "measure"}
    a = _answers(tmp_path, "LC-13", cols, {"y": list(cols), "x": "none"})
    assert "y" not in a and a.get("x") != "none"


def test_composition_keeps_the_stacked_bar(tmp_path):
    cols = {
        "sample": "replicate_unit",
        "anatase_%": "measure",
        "rutile_%": "measure",
        "brookite_%": "measure",
    }
    a = _answers(tmp_path, "LC-15", cols, {"y": list(cols)[1:], "x": "none"})
    assert a.get("x") != "none"


LOG = {
    "epoch": "ordered_x",
    "train_loss": "measure",
    "val_loss": "measure",
    "train_acc": "measure",
    "val_acc": "measure",
}


def test_a_subset_that_drops_the_models_own_measures_is_not_adopted(tmp_path):
    a = _answers(tmp_path, "LC-14", LOG, {"y": ["train_loss", "val_loss"]})
    assert "y" not in a


@pytest.mark.parametrize("role", ["error", "other", "note"])
def test_a_subset_is_adopted_when_the_dropped_columns_are_not_measures(tmp_path, role):
    a = _answers(
        tmp_path,
        "LC-14",
        {**LOG, "train_acc": role, "val_acc": role},
        {"y": ["train_loss", "val_loss"]},
    )
    assert a.get("y") == ["train_loss", "val_loss"]


@pytest.mark.parametrize(
    ("cid", "columns", "picks"),
    [
        (
            "LC-13",
            {"measured_MPa": "note", "predicted_MPa": "measure"},
            {"x": "none", "y": ["predicted_MPa"]},
        ),
        (
            "LC-15",
            {
                "sample": "replicate_unit",
                "anatase_%": "error",
                "rutile_%": "measure",
                "brookite_%": "measure",
            },
            {"x": "none", "y": ["rutile_%", "brookite_%"]},
        ),
    ],
    ids=["identity-x-vetoed", "composition-part-vetoed"],
)
def test_an_explicit_veto_is_not_overridden_by_the_structure(tmp_path, cid, columns, picks):
    """Codex #2947 P1：模型明确否决了结构里的某一列，保护不生效，逐项否决照旧（与 main 同）。"""
    a = _answers(tmp_path, cid, columns, picks)
    assert a.get("x") == "none"
