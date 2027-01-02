"""图表模型 ↔ ADR 0178 配方/期望指纹的桥接（父进程用，纯标准库）。

只做三件事，各自的主语不同：

* **合法性**：把 `ChartModel` 反推成 0178 的 `FigureRecipe`，再跑
  `ai_data_recipe.validate_recipe`。表达不了的模型（image / 混合图元 / 多 x）
  如实回 `model_not_expressible`，绝不伪造一份配方假装判过。
* **绘图值指纹**：按脚手架**实际画出的数组**算期望值，摘要规则是
  `ai_data_figure.digest`（`manifest.canonical_digest` 的 stdlib 镜像）。
* **可核范围**：`errorbar` 等仍不可核的图元沿用
  `ai_data_template.UNCHECKED_MARKS`，不折算成 verified。

gid 只从 `chartmanifest.render_scaffold` 的 `roles[...]["primary_gid"]` 取；
原生 index（`axes_0.lines_j` / `barseries_j`）会被 bar+yerr、前置 errorbar
等合法结构改变，不能预测。
"""

from __future__ import annotations

import math

from . import (
    ai_data_figure as adf,
    ai_data_recipe as recipe_mod,
    ai_data_template as template_mod,
    chartbars,
    chartmodel,
    figureverify,
)

#: 逐轴尺度 → 0178 配方的单尺度词；表里没有的组合不反推。
SCALE_MAP = {
    ("linear", "linear"): "linear",
    ("log", "linear"): "log_x",
    ("linear", "log"): "log_y",
    ("log", "log"): "log_xy",
}

#: ChartModel 的系列种类 → 0178 图元；image 没有可反推的表配方。
_KIND_MARK = {
    "line": "line",
    "scatter": "points",
    "bar": "bar",
    "errorbar": "errorbar",
}

Confirmed = recipe_mod.Confirmed
FigureRecipe = recipe_mod.FigureRecipe


def recipe_from_model(
    model: dict, *, table: str, family: str, why: str
) -> recipe_mod.FigureRecipe | None:
    """把 `ChartModel` 反推成 0178 配方；表达不了时回 None。

    只支持「所有标量系列共享同一 x、同一 kind」的模型。image、混合图元、
    多 x 列都不反推——调用方要把 None 记成 unchecked，不能当成合格。
    """
    series = [sr for sr in model.get("series") or [] if isinstance(sr, dict)]
    if any("y_stack" in ax for ax in model.get("axes", [])):
        return None
    if not series or any(
        sr.get("kind") == "image"
        or sr.get("y_offset")
        or "indexed_stack" in sr
        or "ternary" in sr
        or "notched_box" in sr
        or "quartile_box" in sr
        or "point_scale" in sr
        or "square_cells" in sr
        or "stroke_scale" in sr
        or "sample_means" in sr
        for sr in series
    ):
        return None
    kinds = {sr.get("kind") for sr in series}
    xs = {sr.get("x") for sr in series}
    if len(kinds) != 1 or len(xs) != 1 or len(model.get("axes") or []) > 1:
        return None
    kind = next(iter(kinds))
    mark = _KIND_MARK.get(kind)
    if mark is None:
        return None
    x = next(iter(xs))
    if not isinstance(x, str) or not x:
        return None
    y = tuple(dict.fromkeys(sr.get("y") for sr in series if isinstance(sr.get("y"), str)))
    if not y:
        return None
    axes = (model.get("axes") or [{}])[0]
    scale = SCALE_MAP.get((axes.get("xscale", "linear"), axes.get("yscale", "linear")))
    if scale is None:
        return None
    try:
        return recipe_mod.FigureRecipe.from_dict(
            {
                "table": table,
                "family": family,
                "layers": [{"mark": mark}],
                "x": x,
                "y": list(y),
                "scale": scale,
                "why": why,
            }
        )
    except recipe_mod.RecipeError:
        return None


def problems_for_model(
    profile,
    model: dict,
    *,
    table: str,
    family: str,
    why: str,
    confirmed: recipe_mod.Confirmed,
    values=None,
) -> dict:
    """跑 0178 的 `validate_recipe`，返回 `{"problems": [...], "unchecked": [...]}`。

    `values=None` 时只判结构规则；取值规则（柱图基线、重复 x 等）不判，并在
    `unchecked` 里如实标 `value_rules`。
    """
    recipe = recipe_from_model(model, table=table, family=family, why=why)
    if recipe is None:
        return {"problems": [], "unchecked": ["model_not_expressible"]}
    try:
        problems = recipe_mod.validate_recipe(profile, recipe, confirmed=confirmed, values=values)
    except recipe_mod.RecipeError as exc:
        return {
            "problems": [{"code": exc.code, "field": "", "detail": str(exc)}],
            "unchecked": [],
        }
    return {
        "problems": [problem.to_dict() for problem in problems],
        "unchecked": [] if values is not None else ["value_rules"],
    }


def chart_fingerprints(model: dict, roles: dict) -> list[dict]:
    """脚手架实际画出的数组 → 期望项 `{label, gid, part, digest}`。

    `roles` 是 `render_scaffold` 的返回；gid 取 `primary_gid`。`errorbar`
    不产出（误差棒 cap 线段父进程复现不了）。
    """
    out: list[dict] = []
    axes_by_id = {ax["id"]: ax for ax in model["axes"]}
    dataset = model.get("dataset") or {}
    columns = dataset.get("columns") or {}
    grids = dataset.get("grids") or {}
    series_by_id = {sr["id"]: sr for sr in model.get("series", [])}
    baselines = {
        sr["id"]: bottom
        for groups in chartbars.indexed_clusters(model.get("series", []), axes_by_id).values()
        for stack in groups.values()
        for sr, bottom in chartbars.stack_baselines(stack, columns, len(columns[stack[0]["x"]]))
    }
    for sr in model.get("series") or []:
        axes = axes_by_id[sr["axes"]]
        categorical = axes.get("kind") == "categorical"
        categories = axes.get("categories") or []
        kind = sr.get("kind")
        if kind == "errorbar":
            continue
        role = (roles or {}).get(f"series:{sr.get('id')}") or {}
        gid = role.get("primary_gid")
        if not isinstance(gid, str) or not gid:
            raise ValueError(f"series {sr.get('id')!r} has no primary gid")
        if kind == "image":
            grid = grids.get(sr.get("grid", ""))
            if not isinstance(grid, dict) or not grid.get("values"):
                raise ValueError(f"series {sr.get('id')!r} references unknown grid")
            rows = chartmodel.grid_values(grid)
            flat = [
                float(value)
                if value is not None and value != sr.get("image_spec", {}).get("masked_value")
                else float("nan")
                for row in rows
                for value in row
            ]
            shape = (len(rows), len(rows[0]))
            spec = sr.get("image_spec", {})
            if (
                "cell_groups" in spec
                or "cell_gaps" in spec
                or "sector_column" in axes.get("polar", {})
            ):
                from .chartcells import visible_indices

                triangle = spec.get("cell_groups", {}).get("triangle")
                if triangle:
                    flat = [flat[i] for i in visible_indices(*shape, triangle)]
                shape = (len(flat),)
            part = "array"
        elif kind == "contour":
            coords = [columns[key] for key in (sr["x"], sr["y"], sr["contour_scale"]["column"])]
            flat = [v for row in zip(*coords, strict=True) for v in row]
            part, shape = "xyz", (len(coords[0]), 3)
        elif "square_cells" in sr:
            if sr["square_cells"]["fill"] == "scale":
                from .chartcells import square_color_values

                values = square_color_values(sr, columns)
                out.append(
                    dict(
                        label=sr["id"],
                        gid=gid,
                        part="array",
                        digest=adf.digest(values, (len(values),)),
                    )
                )
            xs, ys = chartmodel.series_coordinates(sr, columns, axes)
            flat = [v for point in zip(xs, ys, strict=True) for v in point]
            shape, part = (len(xs), 2), "offsets"
        elif "point_scale" in sr:
            scale = sr["point_scale"]
            from . import chartbubbles

            xs, ys = chartmodel.series_coordinates(sr, columns, axes)
            weights, values = chartbubbles.point_values(scale, columns, (xs, ys))
            out.append(
                dict(
                    label=sr["id"], gid=gid, part="array", digest=adf.digest(values, (len(values),))
                )
            )
            areas = [
                d * d
                for d in chartbubbles.diameters(
                    weights,
                    scale["diameter_factor"],
                    scale.get("edgewidth", 0),
                )
            ]
            out.append(
                dict(label=sr["id"], gid=gid, part="sizes", digest=adf.digest(areas, (len(areas),)))
            )
            flat = [v for point in zip(xs, ys, strict=True) for v in point]
            shape = (len(xs), 2)
            part = "offsets"
        elif "vectors" in sr.get("stroke_scale", {}):
            scale = sr["stroke_scale"]
            for part, key in (
                ("array", scale["column"]),
                ("direction", scale["vectors"]["direction"]),
                ("magnitude", scale["vectors"]["magnitude"]),
            ):
                values = columns[key]
                out.append(
                    dict(
                        label=sr["id"],
                        gid=gid,
                        part=part,
                        digest=adf.digest(values, (len(values),)),
                    )
                )
            xy = list(zip(*chartmodel.series_coordinates(sr, columns, axes), strict=True))
            flat = [v for point in xy for v in point]
            shape = (len(xy), 2)
            part = "offsets"
        elif "interval_scale_source" in sr or ("stroke_scale" in sr and "depth_projection" in axes):
            xs, ys = columns[sr["x"]], columns[sr["y"]]
            if kind == "band":
                flat = ys[:-1]
                shape = (len(flat),)
                part = "array"
            else:
                out.append(
                    dict(label=sr["id"], gid=gid, part="array", digest=adf.digest(ys, (len(ys),)))
                )
                flat = [
                    v
                    for segment in chartmodel.floor_outline_segments(xs, ys, min(axes["ylim"]))
                    for point in segment
                    for v in point
                ]
                shape = (len(flat) // 2, 2)
                part = "paths"
        elif "stroke_scale" in sr:
            values = columns[sr["stroke_scale"]["column"]][:-1]
            out.append(
                {
                    "label": str(sr["id"]),
                    "gid": gid,
                    "part": "array",
                    "digest": adf.digest(values, (len(values),)),
                }
            )
            xy = list(zip(*chartmodel.series_coordinates(sr, columns, axes), strict=True))
            flat = [v for segment in zip(xy, xy[1:]) for point in segment for v in point]
            shape = (len(flat) // 2, 2)
            part = "paths"
        elif kind in ("line", "scatter"):
            xs, ys = chartmodel.series_coordinates(sr, columns, axes)
            if categorical:
                xs = list(range(len(categories)))
            if len(xs) != len(ys):
                raise ValueError(f"series {sr.get('id')!r} x/y lengths differ")
            flat = [value for x, y in zip(xs, ys) for value in (float(x), float(y))]
            shape = (len(ys), 2)
            part = "xy"
        elif kind == "pie":
            from . import chartsectors

            groups = (group for ring in chartsectors.partition_rows(sr, columns) for group in ring)
            for (path, rows), member in zip(
                groups, role.get("data_gids", role["gids"]), strict=True
            ):
                category = path[-1]
                flat = [value for row in rows for value in row]
                out.append(
                    dict(
                        label=category,
                        gid=member,
                        part="rows",
                        digest=adf.digest(flat, (len(rows), 2)),
                    )
                )
            continue
        elif kind == "region":
            from . import chartregions

            flat = [
                value
                for path in chartregions.paths(
                    sr,
                    columns,
                    axes=axes,
                    source=series_by_id.get(sr.get("region", {}).get("source")),
                )
                for point in path
                for value in point
            ]
            shape = (len(flat) // 2, 2)
            part = "paths"
        elif kind == "band" and "missing_rows" in sr:
            from itertools import groupby

            xs, upper, lower = chartmodel.interval_coordinates(sr, columns, axes)
            vertices = []
            for valid, rows in groupby(
                zip(xs, upper, lower, strict=True), lambda row: all(map(math.isfinite, row))
            ):
                if valid:
                    run = list(rows)
                    edge = [(x, b) for x, _, b in run]
                    vertices.extend(
                        [edge[0], *((x, a) for x, a, _ in run), edge[-1], *reversed(edge), edge[0]]
                    )
            flat = [value for point in vertices for value in point]
            shape = (len(vertices), 2)
            part = "paths"
        elif kind == "band":
            # fill_between forms a closed polygon in data coordinates, including
            # both end caps. Compare the actual collection paths by ownership gid.
            if "histogram_normal" in sr:
                xs, ys = chartmodel.series_coordinates(sr, columns, axes)
            else:
                xs = list(range(len(categories))) if categorical else columns[sr["x"]]
                ys = columns[sr["y"]]
            first = list(zip(xs, ys))
            if sr.get("to_axis_floor"):
                floor = min(axes["ylim"])
                vertices = [(xs[0], floor), *first, (xs[-1], floor), (xs[0], floor)]
            else:
                other = [0] * len(xs) if "histogram_normal" in sr else columns[sr["y2"]]
                second = list(zip(xs, other))
                vertices = [second[0], *first, second[-1], *reversed(second), second[0]]
            flat = [float(value) for xy in vertices for value in xy]
            shape = (len(vertices), 2)
            part = "paths"
        elif kind == "bar":
            ys = columns.get(sr.get("x" if sr.get("orientation") == "horizontal" else "y"))
            if ys is None:
                raise ValueError(f"series {sr.get('id')!r} references unknown column")
            starts = columns[sr["baseline_column"]] if "baseline_column" in sr else [0.0] * len(ys)
            if sr["id"] in baselines:
                flat = [
                    value
                    for base, height in zip(baselines[sr["id"]], ys, strict=True)
                    for value in (base, math.nan if height == "" else height)
                ]
            else:
                flat = [
                    value
                    for start, end in zip(starts, ys, strict=True)
                    for value in (float(start), float(end - start))
                ]
            shape = (len(ys), 2)
            part = "bars"
        else:
            raise ValueError(f"series {sr.get('id')!r} has unsupported kind {kind!r}")
        out.append(
            {
                "label": str(sr.get("id")),
                "gid": gid,
                "part": part,
                "digest": adf.digest(flat, shape),
            }
        )
    return out


def chart_coverage(model: dict) -> dict:
    """每条系列是否可核；`errorbar` 仍不可核，绝不折算成 verified。"""
    layers = []
    for sr in model.get("series") or []:
        kind = sr.get("kind")
        mark = "heatmap" if kind == "image" else _KIND_MARK.get(kind, "")
        reason = template_mod.UNCHECKED_MARKS.get(mark, "")
        layers.append(
            {
                "id": sr.get("id"),
                "kind": kind,
                "checked": not reason,
                "reason": reason,
            }
        )
    return {"layers": layers, "any_checked": any(layer["checked"] for layer in layers)}


def chart_checks(model: dict, scaffold: dict) -> list:
    """脚手架返回 → `figureverify.data_matches_expected` 的检查结果。"""
    return figureverify.data_matches_expected(
        scaffold["manifest"],
        chart_fingerprints(model, scaffold.get("roles") or {}),
    )
