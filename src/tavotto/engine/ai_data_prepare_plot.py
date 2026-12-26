"""交卷时先试一次：模型建议的画法（`finish(plot=…)`）在它写出的表上到底画得成什么（ADR 0215 修订 2026-12-25）。纯标准库，不碰项目、不建候选。

用的是出备选的同一套规则（`ai_data_recipe.default_candidates`），所以「会漏掉哪几列」不是另猜一遍。只给整理会话退回一次用
（`ai_data_prepare.Checker.review_plot`）；列名都是模型自己写的，回给它不多发任何数据。判断不了一律回 None，绝不因为这一项让交卷出错。"""

from __future__ import annotations

from pathlib import Path

from . import (
    ai_data_figure as adf,
    ai_data_propose as propose_mod,
    ai_data_recipe as recipe_mod,
)

_LONG = (
    "To compare several measurements between conditions, write one row per value: one column naming what was a "
    "column (condition, region, replicate ...), one value column; then `y` = the value column and `x` / `group` = the "
    "naming columns. A naming column may hold at most 8 different names: when a name combines two factors, split it into "
    "two columns. Several `y` columns only work as curves over one numeric or date `x` with each x value once."
)


def _first(values: adf.DataSummary, roles: dict):
    """这份建议排在第一的配方与是否有候选；与 `propose` 懒模式同样地替用户答问题。"""
    entry = adf.TableEntry("table.csv", values.sheet, False, values)
    profile = adf.FolderProfile((entry,), (), False, None)
    ans = propose_mod.suggested_answers(values, roles)
    rules: dict = {}
    for _round in range(propose_mod.MAX_AUTO_ROUNDS):
        confirmed, picks = propose_mod.confirmed_from(ans)
        res = recipe_mod.default_candidates(
            profile,
            table=entry.path,
            sheet=entry.sheet,
            confirmed=confirmed,
            values=values,
            picks=picks,
            cells=rules,
        )
        if isinstance(res, recipe_mod.MixedCells):
            for col in res.columns:
                rules[col["column"]] = recipe_mod.CellRule.from_dict(
                    {"column": col["column"], "mode": "skip"}
                )
            continue
        if isinstance(res, recipe_mod.NeedsChoice):
            opt = res.unsure or (res.options[0] if res.options else None)
            if opt is None:
                return None, False
            ans.update(opt.answer)
            continue
        if not res.items:
            return None, True
        return propose_mod._as_asked(res, ans, "", profile, values)[0].items[0].recipe, True
    return None, False


def _repeated(values: adf.DataSummary, x: str | None) -> str:
    """横轴只有零星几处重复（多半是表尾多出的一行）：指明是哪几个值——它们让整条曲线画不成。"""
    if x not in values.columns:
        return ""
    at = values.columns.index(x)
    seen: dict = {}
    for row in values.rows:
        key = adf.parse_cell(row[at])[1]
        seen[key] = seen.get(key, 0) + 1
    many = [k for k, n in seen.items() if n > 1 and k is not None]
    if not many or len(many) * 20 > len(seen):
        return ""
    shown = ", ".join(str(k) for k in many[:3])
    return (
        f" {x!r} holds {shown} more than once, so the columns are not drawn as curves: look at those rows of the source and "
        "drop, with a reason, any that are not part of the curve."
    )


def _one_row_each(values: adf.DataSummary, recipe) -> bool:
    """每个位置只有一行：画的是已经算好的数。一处有几行时画的就是重复值本身，旁边的误差列不用画。"""
    at = [
        values.columns.index(c)
        for c in (recipe.x, recipe.group, recipe.facet)
        if c in values.columns
    ]
    cells = [tuple(row[i] for i in at) for row in values.rows]
    return len(set(cells)) == len(cells)


def review(table: Path, roles: dict) -> str | None:
    """→ 退回给模型的一段话；画得全 = None。"""
    values = adf.inspect_data_source(table, None, v2=True, allow_large=True)
    if values.large is not None or not values.rows:
        return None
    values = propose_mod.with_stated_errors(values, roles)
    recipe, settled = _first(values, roles)
    if not settled:
        return None
    if recipe is None:
        return (
            "Tavotto cannot draw any figure from this table as it is. Measured values must be plain numbers with a dot as decimal "
            f"separator; split a cell that holds two numbers (a value and its error or share) into two columns. {_LONG}"
        )
    # 建议当纵轴的一列被规则拿去当横轴，也是没照建议画
    measured = {*recipe.y, *(recipe.stack or ())}
    drawn = {recipe.x, recipe.group, recipe.facet, recipe.color, *measured, *recipe.err_cols}
    lost = [c for c in roles.get("y") or [] if c not in measured]
    if lost:
        return (
            f"With this `plot` Tavotto would leave out {', '.join(map(repr, lost))}."
            f"{_repeated(values, roles.get('x'))} {_LONG}"
        )
    unused = [c for c in (roles.get("x"), roles.get("group")) if c and c not in drawn]
    if unused:
        return f"With this `plot` Tavotto would not use {', '.join(map(repr, unused))}. {_LONG}"
    stated = [c for c in roles.get("error") or [] if c not in drawn]
    if stated:
        return (
            f"The spread in {', '.join(map(repr, stated))} would not be drawn. Error bars need exactly one row per x and group: when "
            "rows still differ in another column (measure, panel, condition), put that column in `x` or `group`, or write only the "
            'rows the request asks for. For a numeric x the points must follow it (`x_kind` "ordered": time, age, dose, depth).'
        )
    errs = [c for c in recipe_mod.error_columns(values) if c not in drawn]
    if errs and not recipe.err_cols and _one_row_each(values, recipe):
        return (
            f"The table has spread column(s) {', '.join(map(repr, errs))} that would not be drawn. When each row is already a "
            "mean, name the one that belongs to `y` in `plot.error` (one row per x and group). When the table also holds the "
            "replicate values, write those as one row per value instead and leave the computed mean and spread out: Tavotto "
            "draws the points and the mean from them."
        )
    return None
