"""显式建模流程的后端合同（SG06 / ADR 0182）：校准证据 → ChartModel + Binding。

用户在确认预览里做的事，落到这里是纯函数：
- **校准证据**（每个轴两条参考：两个已知数据值各在哪个用户单位位置）→
  推出轴范围；线性推导 + log/倒轴校验；**类别轴没有连续映射的证据就不建模型**
  （宁缺勿猜）。
- **系列选择**（场景节点 + 数据列 + 样式保持）→ ChartModel.series。
- 产出一律经 `chartmodel.create_model / validate_binding`——确认产物与
  运行时消费的是同一份合同，不存在第二套判据。
"""

from __future__ import annotations

import math

from tavotto.engine import boxstats, chartdata, chartmodel

#: 校准证据的字段闭集。
CALIBRATION_KEYS = ("p1_user", "p1_value", "p2_user", "p2_value", "scale")
#: 绑定请求的字段闭集。
BINDING_REQUEST_KEYS = (
    "axes_id",
    "rect",
    "y",
    "series",
    "scene_digest",
    "nodes",
    "completeness",
)
#: N4 legend 合同的可选请求键（与 ``x`` 的条件追加同一写法：缺省请求逐字节不变）。
LEGEND_REQUEST_KEYS = ("id", "node", "rect", "entries")
#: 请求条目以**系列的场景节点**指认跟随对象——series id 由本函数按序分配，
#: 前端确认时还没有它；落进 binding 前在这里翻译成 series id。
LEGEND_ENTRY_REQUEST_KEYS = ("index", "label", "series_node")

#: 稳定错误码（确认流程给用户的失败理由）。
ERROR_CODES = (
    "bind_evidence_invalid",  # 校准证据不完整/矛盾
    "bind_log_needs_positive",  # log 轴证据里有非正值
    "bind_degenerate_span",  # 两个参考点重合（推不出范围）
    "bind_node_not_graphic",  # 选中的节点不是可绑定图形元素
    "bind_column_missing",  # 选的数据列不存在
    "bind_series_count",  # 系列数与所选节点数不一致
)


class BindError(ValueError):
    def __init__(self, code: str, detail: str = "", params: dict | None = None) -> None:
        if code not in ERROR_CODES:
            raise AssertionError(f"undisclosed bind error: {code}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        #: 结构化参数（界面按码取文案、填占位符；`detail` 的英文原文只给日志 / 诊断）
        self.params = dict(params or {})


def _issue_params(issue: dict) -> dict:
    """数据表第一条阻断诊断 → 错误体 params：`issue_code` 是 `chartdata` 的 `data_*` 码，其余是定位。"""
    out: dict = {"issue_code": str(issue.get("code", ""))}
    for key in ("row", "col"):
        if isinstance(issue.get(key), int):
            out[key] = issue[key]
    if isinstance(issue.get("column"), str):
        out["column"] = issue["column"]
    return out


def axis_limits_from_evidence(evidence: dict) -> tuple[float, float, str, bool]:
    """两条参考证据 → 该轴的 (lo, hi, scale, inverted)。

    证据的坐标基准是**轴的绘图区用户单位**（rect 的两个端点各自已知数据值）；
    线性外推到绘图区两端即得范围。log 轴要求两个参考值都为正。
    """
    if not isinstance(evidence, dict) or sorted(evidence) != sorted(CALIBRATION_KEYS):
        raise BindError("bind_evidence_invalid", f"expected keys {sorted(CALIBRATION_KEYS)}")
    scale = evidence["scale"]
    if scale not in chartmodel.SCALES:
        raise BindError("bind_evidence_invalid", f"scale must be one of {chartmodel.SCALES}")
    p1u, p1v = float(evidence["p1_user"]), float(evidence["p1_value"])
    p2u, p2v = float(evidence["p2_user"]), float(evidence["p2_value"])
    for v in (p1u, p1v, p2u, p2v):
        if not math.isfinite(v):
            raise BindError("bind_evidence_invalid", "evidence values must be finite")
    if p1u == p2u:
        raise BindError("bind_degenerate_span", "reference points share one position")
    if scale == "log" and (p1v <= 0 or p2v <= 0):
        raise BindError("bind_log_needs_positive", "log evidence needs positive data values")

    def value_at(user: float) -> float:
        # 线性内插/外推：数据值随用户位置线性变化（log 轴在对数域内插）
        if scale == "log":
            lv = math.log10(p1v) + (math.log10(p2v) - math.log10(p1v)) * (user - p1u) / (p2u - p1u)
            return 10.0**lv
        return p1v + (p2v - p1v) * (user - p1u) / (p2u - p1u)

    lo, hi = value_at(0.0), value_at(1.0)
    inverted = lo > hi
    return lo, hi, scale, inverted


def _series_columns(item):
    fields = ("x", "y", "y2", "yerr", "yerr_minus", "baseline_column", "width_column")
    names = [item[key] for key in fields if key in item]
    if spec := item.get("chord"):
        names.extend((spec["weight"], spec["color_column"]))
    if scale := item.get("fill_scale"):
        names.append(scale["column"])
    if scale := item.get("contour_scale"):
        names.append(scale["column"])
    if cells := item.get("square_cells"):
        names.append(cells["label"]["column"])
        if "scale" in cells:
            names.append(cells["scale"]["column"])
    if (scale := item.get("point_scale")) and "density" not in scale:
        names.extend((scale["column"], scale["size_column"]))
    if "region" in item:
        names.extend(item["region"][k] for k in ("radius_x", "radius_y") if k in item["region"])
    if group := item.get("row_groups"):
        if "column" in group:
            names.append(group["column"])
        if measures := group.get("profile_columns"):
            names.remove(item["x"])
            names.extend(measures)
    if "ternary" in item:
        names.append(item["ternary"]["z"])
    if spec := item.get("anchored_stack"):
        names.extend([spec["anchor_y"], *spec["members"]])
    return names


def _check_series_rows(series, columns):
    for item in series:
        if item["kind"] == "image":
            continue
        names = _series_columns(item)
        for name in names:
            if name not in columns:
                raise BindError("bind_column_missing", f"series {item['id']} column {name!r}")
        if "square_cells" in item:
            # A worksheet may end before its X/Y owners. Its trailing cells are blank.
            names = [item["x"], item["y"]]
        if "stored_box_summary" in item:
            names.remove(item["x"])
        if (
            not {"notched_box", "quartile_box", "sample_means"}.intersection(item)
            and len({len(columns[name]) for name in names}) > 1
        ):
            raise BindError(
                "bind_evidence_invalid", f"series {item['id']} columns have different lengths"
            )


def _trim_curve_padding(model, columns):
    """Distinguish a cleared observation from TSV padding under a longer curve."""
    before = model["dataset"]["columns"]
    views = model.get("column_views", {})
    fixed = set(views) | {v["column"] for v in views.values()}
    peers = {}
    for series in model["series"]:
        if series["kind"] == "image":
            continue
        names = _series_columns(series)
        if "missing_rows" not in series:
            fixed.update(names)
            continue
        for name in names:
            peers.setdefault(name, set()).update(names)
    while peers:
        root = next(iter(peers))
        group = {root}
        todo = [root]
        while todo:
            others = peers.pop(todo.pop()) - group
            group.update(others)
            todo.extend(others)
        if group & fixed or not group <= columns.keys():
            continue
        if all(columns[k] == before[k] for k in group):
            continue
        # Preserve an explicit empty tail already present in the source model.
        # If the user cleared the final observation, ignore the padding below it.
        end = max(len(columns[k]) for k in group)
        if any(before[k][-1] != "" for k in group) or all(
            all(value == "" for value in before[k]) for k in group
        ):
            while end and all(end > len(columns[k]) or columns[k][end - 1] == "" for k in group):
                end -= 1
        if end:
            for key in group:
                current = columns[key]
                columns[key] = current[:end] + [""] * max(0, end - len(current))


def _rename_linked_nodes(series, before, columns):
    """A single renamed key keeps its unedited incoming and outgoing references."""
    owners = {}
    for item in series:
        if links := item.get("stroke_scale", {}).get("links"):
            for role in ("source", "target"):
                owners.setdefault(links[role], set()).add(links["node_keys"])
    renames = {}
    for key in {key for keys in owners.values() for key in keys}:
        old, new = before[key], columns.get(key, [])
        if len(old) == len(new):
            changed = [(a, b) for a, b in zip(old, new) if a != b]
            if len(changed) == 1:
                was, now = changed[0]
                if isinstance(now, str) and now and now not in old:
                    renames[key] = (was, now)
    for column, keys in owners.items():
        # A shared endpoint column must have the same meaning in every network.
        proposals = {renames.get(key) for key in keys}
        if len(proposals) != 1 or None in proposals or column not in columns:
            continue
        was, now = proposals.pop()
        for i, (old, value) in enumerate(zip(before[column], columns[column])):
            if value == old == was:
                columns[column][i] = now


def _edited_columns(model, text):
    literals = {ax["category_column"] for ax in model["axes"] if "category_column" in ax}
    literals.update(
        a["text_column"]
        for t in model.get("texts", [])
        if "text_column" in (a := t.get("data_anchor", {}))
    )
    literals.update(
        key
        for ax in model["axes"]
        for key in ax.get("row_tick_labels", {}).values()
        if isinstance(key, str)
    )
    literals.update(
        ax["polar"]["spoke_column"] for ax in model["axes"] if "spoke_column" in ax.get("polar", {})
    )
    literals.update(ax["y_category_column"] for ax in model["axes"] if "y_category_column" in ax)
    literals.update(
        value["end_label_column"]
        for note in model.get("texts", ())
        if "end_label_column" in (value := note.get("bar_value", {}))
    )
    sparse = {}
    mixed = {}
    for table in model.get("tables", []):
        for name in table["columns"]:
            # Keep numbers, literal labels and empty merged cells distinct
            # when editing another column of the linked worksheet.
            values = model["dataset"]["columns"][name]
            if any(isinstance(v, str) for v in values):
                sparse[name] = len(values)
                mixed[name] = values
    for axis in model["axes"]:
        polar = axis.get("polar", {})
        if "sector_column" in polar:
            literals.add(polar["sector_column"])
        if "angular_category" in polar:
            literals.update((polar["angular_category"], polar["radial_category"]))
    for series in model["series"]:
        if series["kind"] == "chord":
            literals.update((series["x"], series["y"]))
        if cells := series.get("square_cells"):
            if "scale" in cells:
                column = cells["scale"]["column"]
                sparse[column] = len(model["dataset"]["columns"][column])
            key = cells["label"]["column"]
            values = model["dataset"]["columns"][key]
            sparse[key] = len(values)
            if any(isinstance(v, str) and v for v in values):
                mixed[key] = values
        if links := series.get("stroke_scale", {}).get("links"):
            literals.update(links[k] for k in ("node_keys", "source", "target"))
        if "radial_bars" in series:
            literals.update((series["x"], series["radial_bars"]["group_column"]))
        if series["kind"] == "pie":
            literals.add(series["x"])
            literals.update(series["pie"].get("subcategories", []))
        for field in ("grouped_intervals", "bridge", "sample_histogram"):
            if group := series.get(field, {}).get("group_column"):
                literals.add(group)
        cells = series.get("image_spec", {}).get("cell_groups", {})
        literals.update(cells.get("label_columns", {}).values())
        for dim in ("x", "y"):
            column = cells.get(dim)
            if isinstance(column, str) and all(
                isinstance(v, str) for v in model["dataset"]["columns"][column]
            ):
                literals.add(column)
        if "column" in series.get("row_groups", {}):
            column = series["row_groups"]["column"]
            if all(isinstance(v, str) for v in model["dataset"]["columns"][column]):
                literals.add(column)
        if series.get("skip_missing") or "missing_rows" in series:
            for key in ("x", "y", "y2"):
                if key not in series:
                    continue
                column = series[key]
                sparse[column] = len(model["dataset"]["columns"][column])
        if "indexed_stack" in series:
            name = series["x"]
            sparse[series["y"]] = len(model["dataset"]["columns"][name])
            if all(isinstance(v, str) for v in model["dataset"]["columns"][name]):
                literals.add(name)
    # A range of worksheet labels is still text, even if every label
    # in the plotted rows looks like a number.
    views = model.get("column_views", {})
    literals.update(alias for alias, view in views.items() if view["column"] in literals)
    before = model["dataset"]["columns"]
    parsed = chartdata.parse_table(
        text,
        bound_width=len(before),
        trim_column_padding=True,
        literal_columns=literals,
        sparse_columns=sparse,
        mixed_columns=mixed,
    )
    if parsed["issues"]:
        raise BindError("bind_evidence_invalid", f"dataset has issues: {parsed['issues'][:3]}")
    columns = parsed["columns"] | {k: v for k, v in parsed["text_columns"].items() if k in literals}
    _rename_linked_nodes(model["series"], before, columns)
    # A rectangular view and the table share a single stored column of cell values.
    for sr in model["series"]:
        if "cell_grid" in sr.get("bar_volume", {}):
            columns.setdefault(sr["y"], before[sr["y"]])
    # Several curves may present different row ranges of one table column. Merge
    # edits by source row before refreshing every view, including sibling ranges.
    edits = {}
    for alias, view in views.items():
        owner, start = view["column"], view["start"]
        if (
            owner not in columns
            or alias not in columns
            or len(columns[alias]) != len(before[alias])
            or start + len(before[alias]) > len(columns[owner])
        ):
            raise BindError(
                "bind_evidence_invalid", "A plotted row range no longer fits its column"
            )
        for index, (old, new) in enumerate(zip(before[alias], columns[alias], strict=True), start):
            if old == new:
                continue
            key = owner, index
            changed = columns[owner][index]
            if (changed != before[owner][index] and changed != new) or edits.get(key, new) != new:
                raise BindError(
                    "bind_evidence_invalid", f"Conflicting values for {owner!r} row {index + 1}"
                )
            edits[key] = new
    for (owner, index), value in edits.items():
        columns[owner][index] = value
    for alias, view in views.items():
        start = view["start"]
        columns[alias] = columns[view["column"]][start : start + len(before[alias])]
    for target, (left, right) in model.get("column_differences", {}).items():
        try:
            values = [a - b for a, b in zip(columns[left], columns[right], strict=True)]
        except (KeyError, ValueError, TypeError) as exc:
            raise BindError(
                "bind_evidence_invalid", "A difference requires two matching numeric columns"
            ) from exc
        if target in columns and columns[target] not in (before[target], values):
            raise BindError(
                "bind_evidence_invalid", "Edit the measurements that determine the difference"
            )
        columns[target] = values
    for item in model["series"]:
        if {"notched_box", "quartile_box", "sample_means"}.intersection(
            item
        ) or "profile_columns" in item.get("row_groups", {}):
            seat = item["x"]
            if seat in columns and columns[seat] != before[seat]:
                raise BindError(
                    "bind_evidence_invalid",
                    "Edit the measurements instead of their generated positions",
                )
            columns[seat] = before[seat]
        spec = item.get("box_summary")
        if stored := item.get("stored_box_summary"):
            targets = list(stored["positions"])
            if "calculation" in stored:
                spec = stored
            else:
                targets.extend(name for role, name in stored.items() if role != "positions")
            for target in targets:
                if target in columns and columns[target] != before[target]:
                    raise BindError(
                        "bind_evidence_invalid", "Edit the source observations of this box"
                    )
                columns[target] = before[target]
        if spec:
            source = item["y"]
            if source not in columns:
                raise BindError(
                    "bind_column_missing", "Missing source observations for box summary"
                )
            try:
                derived = (
                    boxstats.derived(spec, columns[source])
                    if columns[source] != before[source]
                    else {
                        target: before[target]
                        for key, target in spec.items()
                        if key not in ("whisker_iqr", "quantile_method", "calculation", "positions")
                    }
                )
            except (ValueError, OverflowError) as exc:
                raise BindError("bind_evidence_invalid", "Invalid box observations") from exc
            for target, values in derived.items():
                if target in columns and columns[target] not in (before[target], values):
                    raise BindError(
                        "bind_evidence_invalid", "Edit the observations that own this box summary"
                    )
                columns[target] = values
    _trim_curve_padding(model, columns)
    _check_series_rows(model["series"], columns)
    return columns


def _grid_values(text):
    parsed = chartdata.parse_grid(text, allow_missing=True)
    if parsed["issues"] or not parsed["values"]:
        raise BindError("bind_evidence_invalid", f"grid has issues: {parsed['issues'][:3]}")
    return parsed["values"]


def _stored_row(grid, values):
    if "encoding" not in grid:
        return values
    try:
        return chartmodel.float_grid_row(values, grid["encoding"])
    except OverflowError as exc:
        raise BindError("bind_evidence_invalid", "Value exceeds matrix precision") from exc


def _edited_grid_rows(grid, edits):
    # The chart has already been validated. Decode and replace only the touched rows.
    from . import chartprofile

    height = len(grid["values"])

    def read_row(r):
        row = grid["values"][r]
        if "encoding" not in grid:
            return list(row)
        return chartmodel.decode_float_row(
            row, chartprofile.MAX_JSON_NODES // height, grid["encoding"]
        )

    width = len(read_row(0))
    if not isinstance(edits, list) or len(edits) > height * width:
        raise BindError("bind_evidence_invalid", "Expected bounded matrix cell edits")
    changed = {}
    seen = set()
    for cell in edits:
        if not isinstance(cell, list) or len(cell) != 3:
            raise BindError("bind_evidence_invalid", "Expected row, column and value")
        r, c, value = cell
        if (
            type(r) is not int
            or type(c) is not int
            or not 0 <= r < height
            or not 0 <= c < width
            or (r, c) in seen
        ):
            raise BindError("bind_evidence_invalid", "Invalid or repeated matrix cell")
        if value is not None:
            try:
                chartmodel._finite(value, "matrix cell")
            except chartmodel.ChartModelError as exc:
                raise BindError("bind_evidence_invalid", "Expected a finite matrix value") from exc
        if r not in changed:
            changed[r] = read_row(r)
        changed[r][c] = value
        seen.add((r, c))
    rows = list(grid["values"])
    for r, values in changed.items():
        rows[r] = _stored_row(grid, values)
    return rows


def _grid_labels(text):
    if not isinstance(text, str):
        raise BindError("bind_evidence_invalid", "Expected a tab-separated grid of cell labels")
    return [row.split("\t") for row in text.replace("\r\n", "\n").split("\n")]


def edit_bound_data(
    chart,
    scene_digest,
    nodes,
    *,
    dataset_text=None,
    grid_id=None,
    grid_text=None,
    grid_edits=None,
    grid_labels=None,
    depth_headers=None,
):
    """Edit existing data while keeping the graph's calibration and artist identities."""
    if not isinstance(chart, dict) or set(chart) != {"model", "binding"}:
        raise BindError("bind_evidence_invalid", "A bound chart is required")
    model = chartmodel.validate_model(chart["model"])
    binding = chartmodel.validate_binding(chart["binding"], model)
    chartmodel.verify_scene(binding, scene_digest, {node["id"] for node in nodes})
    dataset = dict(model["dataset"])
    if dataset_text is not None:
        if not isinstance(dataset_text, str):
            raise BindError("bind_evidence_invalid", "Expected a data table")
        dataset["columns"] = _edited_columns(model, dataset_text)
    matrix = next(
        (
            sr["bar_volume"]["cell_grid"]
            for sr in model["series"]
            if sr.get("y") == grid_id and "cell_grid" in sr.get("bar_volume", {})
        ),
        None,
    )
    if matrix and grid_id not in dataset.get("grids", {}):
        if not isinstance(grid_text, str) or grid_labels is not None or grid_edits is not None:
            raise BindError("bind_evidence_invalid", "Expected a numeric matrix")
        rows = _grid_values(grid_text)
        height, width = matrix["shape"]
        if len(rows) != height or any(len(row) != width or None in row for row in rows):
            raise BindError("bind_evidence_invalid", "The matrix must keep its dimensions")
        values = [value for row in rows for value in row]
        table_values = dataset["columns"][grid_id]
        if table_values != model["dataset"]["columns"][grid_id] and table_values != values:
            raise BindError("bind_evidence_invalid", "Conflicting table and matrix edits")
        dataset["columns"] = {**dataset["columns"], grid_id: values}
    elif any(v is not None for v in (grid_text, grid_id, grid_labels, grid_edits)):
        grids = dataset.get("grids", {})
        if (
            not isinstance(grid_id, str)
            or grid_id not in grids
            or (grid_text is None and grid_labels is None and grid_edits is None)
        ):
            raise BindError("bind_evidence_invalid", "Expected an existing grid and its data")
        grid = dict(grids[grid_id])
        if grid_edits is not None:
            if grid_text is not None:
                raise BindError("bind_evidence_invalid", "Specify matrix cells or a whole grid")
            grid["values"] = _edited_grid_rows(grid, grid_edits)
        elif grid_text is not None:
            if not isinstance(grid_text, str):
                raise BindError("bind_evidence_invalid", "Expected a numeric grid")
            grid["values"] = [_stored_row(grid, row) for row in _grid_values(grid_text)]
        if grid_labels is not None:
            if "labels" not in grid:
                raise BindError("bind_evidence_invalid", "This grid has no cell label binding")
            grid["labels"] = _grid_labels(grid_labels)
        dataset["grids"] = {**grids, grid_id: grid}
    for name, info in model.get("column_metadata", {}).items():
        if info.get("result") and dataset["columns"].get(name) != model["dataset"]["columns"][name]:
            raise BindError(
                "bind_evidence_invalid", "This column holds results without their samples"
            )
    updated = {**model, "dataset": dataset, "data_digest": chartmodel.digest_of(dataset)}
    if depth_headers is not None:
        metadata = chartmodel.edited_depth_headers(model, depth_headers, binding)
        if metadata:
            updated["column_metadata"] = metadata
        else:
            updated.pop("column_metadata", None)
    return {"model": chartmodel.validate_model(updated), "binding": binding}


def build_model_and_binding(
    request: dict, *, engine_identity: dict, texts: tuple | list = ()
) -> dict:
    """确认动作 → 可校验的 ``{"model": …, "binding": …}``（一律过 chartmodel 闸）。

    ``request``：axes_id / rect([x,y,w,h] 用户单位) / x,y(轴校准证据) /
    series([{node, x_col, y_col, kind, style?}]) / scene_digest / nodes(场景清单) /
    completeness。数据在 ``request["dataset_text"]``（CSV/表格文本）或
    ``request["dataset"]``（已解析列）。
    """
    if not isinstance(request, dict):
        raise BindError("bind_evidence_invalid", "request must be an object")
    required = set(BINDING_REQUEST_KEYS)
    if request.get("x_kind") != "categorical":
        required.add("x")
    missing = sorted(required - set(request))
    if missing:
        raise BindError("bind_evidence_invalid", f"missing keys {missing}")
    scene_digest = request.get("scene_digest")
    nodes = request.get("nodes") or []
    node_ids = {n["id"] for n in nodes if isinstance(n, dict) and "id" in n}
    graphic_ids = {
        n["id"]
        for n in nodes
        if isinstance(n, dict)
        and n.get("tag")
        in ("path", "rect", "circle", "ellipse", "line", "polygon", "polyline", "image", "use", "g")
    }
    rect = request.get("rect")
    if not isinstance(rect, list) or len(rect) != 4 or rect[2] <= 0 or rect[3] <= 0:
        raise BindError("bind_evidence_invalid", "rect must be [x,y,w,h] with positive size")

    series_req = request.get("series") or []
    image_only = bool(series_req) and all(sr.get("kind") == "image" for sr in series_req)
    if "dataset" in request and request["dataset"] is not None:
        parsed = request["dataset"]
        blocking = [
            i
            for i in parsed.get("issues", [])
            if i.get("column") not in (parsed.get("text_columns") or {})
        ]
        if blocking:
            raise BindError(
                "bind_evidence_invalid",
                f"dataset has issues: {blocking[:3]}",
                _issue_params(blocking[0]),
            )
    elif image_only and not (request.get("dataset_text") or "").strip():
        # 纯网格绑定：没有标量数据表是合法的
        parsed = {"columns": {}, "text_columns": {}, "issues": []}
    else:
        parsed = chartdata.parse_table(
            request.get("dataset_text") or "", trim_column_padding=len(series_req) > 1
        )
        text_cols = parsed.get("text_columns") or {}
        blocking = [i for i in parsed["issues"] if i.get("column") not in text_cols]
        if blocking:
            raise BindError(
                "bind_evidence_invalid",
                f"dataset has issues: {blocking[:3]}",
                _issue_params(blocking[0]),
            )
    columns = parsed["columns"]
    if not columns and not image_only:
        raise BindError("bind_column_missing", "no fully numeric columns in the dataset")

    y_ev = request.get("y") or {}
    ylo, yhi, yscale, yinv = axis_limits_from_evidence(y_ev)
    axis_kind = "numeric"
    categories: list[str] | None = None
    if request.get("x_kind") == "categorical":
        # 类别轴：类目来自文本列（用户显式指认），位置 = 序号；绝不套连续数值映射
        cat_col = request.get("categories_col")
        text_columns = parsed.get("text_columns") or {}
        if cat_col not in text_columns:
            raise BindError(
                "bind_column_missing", f"categories_col {cat_col!r} is not a text column"
            )
        categories = text_columns[cat_col]
        axis_kind = "categorical"
        xlo, xhi, xinv, xscale = -0.5, len(categories) - 0.5, False, "linear"
        if request.get("x"):
            raise BindError(
                "bind_evidence_invalid", "categorical axes take categories, not numeric evidence"
            )
    else:
        x_ev = request.get("x") or {}
        xlo, xhi, xscale, xinv = axis_limits_from_evidence(x_ev)

    if not series_req:
        raise BindError("bind_series_count", "at least one series is required")
    series: list[dict] = []
    for i, sr in enumerate(series_req):
        node = sr.get("node")
        if node not in node_ids:
            raise BindError("bind_node_not_graphic", f"node {node!r} is not in the scene")
        if node not in graphic_ids:
            raise BindError("bind_node_not_graphic", f"node {node!r} is not a graphic element")
        if sr.get("kind") != "image":
            # image 系列的数据源是网格，不是 x/y 列
            for key in ("x_col", "y_col"):
                if sr.get(key) not in columns and sr.get(key) not in (
                    parsed.get("text_columns") or {}
                ):
                    raise BindError("bind_column_missing", f"series[{i}].{key} {sr.get(key)!r}")
            if sr.get("x_col") in (parsed.get("text_columns") or {}) and axis_kind != "categorical":
                raise BindError(
                    "bind_evidence_invalid",
                    f"series[{i}].x_col is a text column; the axis must be categorical",
                )
        series.append(
            {
                "id": f"s{i + 1}",
                "kind": sr.get("kind") if sr.get("kind") in chartmodel.SERIES_KINDS else "line",
                "axes": "ax1",
                "node": node,
                "x": sr.get("x_col", "-"),
                "y": sr.get("y_col", "-"),
                "style": dict(sr.get("style") or {}),
                **({"contour_scale": sr["contour_scale"]} if "contour_scale" in sr else {}),
                **({"stroke_scale": sr["stroke_scale"]} if "stroke_scale" in sr else {}),
                **({"image_spec": sr["image_spec"]} if "image_spec" in sr else {}),
                **({"indexed_stack": sr["indexed_stack"]} if "indexed_stack" in sr else {}),
                **({"band_gradient": sr["band_gradient"]} if "band_gradient" in sr else {}),
                **({"y_offset": sr["y_offset"]} if "y_offset" in sr else {}),
            }
        )
    # image 系列的色条区域节点（可选）：组合时由片段的新色条整体接管
    if any(sr.get("cbar_node") for sr in series_req):
        node_ids_pre = {n["id"] for n in (request.get("nodes") or []) if isinstance(n, dict)}
        for i, sr in enumerate(series_req):
            if (sr.get("kind") in ("image", "contour") or "stroke_scale" in sr) and sr.get(
                "cbar_node"
            ):
                if sr["cbar_node"] not in node_ids_pre:
                    raise BindError(
                        "bind_node_not_graphic",
                        f"cbar_node {sr['cbar_node']!r} is not in the scene",
                    )
                series[i]["cbar_node"] = sr["cbar_node"]

    # 图像/网格系列（可选）：grid_text 是数值矩阵文本；样式带 cmap/vmin/vmax
    grids: dict = {}
    if any(sr.get("kind") == "image" for sr in series_req):
        if "grid" in request:
            if (
                "grid_text" in request
                or not isinstance(request["grid"], dict)
                or not isinstance(request["grid"].get("encoding"), str)
                or request["grid"]["encoding"] not in chartmodel.GRID_CELL_BYTES
            ):
                raise BindError("bind_evidence_invalid", "Expected one matrix source")
            grids = {"g1": dict(request["grid"])}
        else:
            grids = {"g1": {"values": _grid_values(request.get("grid_text") or "")}}
        if "grid_labels" in request:
            grids["g1"]["labels"] = _grid_labels(request["grid_labels"])

    # 误差列（可选）：yerr_col 命名数据列，进入模型事实（误差定义随模型走）
    for i, sr in enumerate(series_req):
        if sr.get("kind") == "band":
            upper = sr.get("y2_col")
            if not isinstance(upper, str) or upper not in columns:
                raise BindError("bind_column_missing", f"series[{i}].y2_col {upper!r}")
            series[i]["y2"] = upper
        if sr.get("yerr_col"):
            if sr["yerr_col"] not in columns:
                raise BindError("bind_column_missing", f"series[{i}].yerr_col {sr['yerr_col']!r}")
            series[i]["yerr"] = sr["yerr_col"]

    # 数据列可能长短不齐：以所选系列的 x/y 列对齐为准，短列报错（不静默截断）
    merged = {**columns, **(parsed.get("text_columns") or {})}
    for i, sr in enumerate(series_req):
        if sr.get("kind") == "image":
            # image 系列：数据源是网格；x/y 占位为 "-"（chartmodel 对 image 跳过列校验）
            series[i]["x"] = "-"
            series[i]["y"] = "-"
            series[i]["grid"] = "g1"
    _check_series_rows(series, merged)

    model = chartmodel.create_model(
        axes=[
            {
                "id": "ax1",
                "rect": rect,
                "xlim": [min(xlo, xhi), max(xlo, xhi)],
                "ylim": [min(ylo, yhi), max(ylo, yhi)],
                "xscale": xscale,
                "yscale": yscale,
                "invert_x": xinv,
                "invert_y": yinv,
                "kind": axis_kind,
                **({"categories": categories} if categories is not None else {}),
            }
        ],
        series=series,
        # 文本列（类别/标签）随数据集走：脚手架与校验都能引用（chartmodel 允许字符串值）
        dataset={"columns": merged, **({"grids": grids} if grids else {})},
        scene_digest=scene_digest,
        engine=engine_identity,
        **({"texts": list(texts)} if texts else {}),
    )
    # 绑定条目 = 系列数据节点 + 用户确认的轴区域节点（旧刻度/标注/色条区域）。
    # 轴区域由模型 rect 定义边界；axes_nodes 是**替换范围**（确认预览里列出）。
    entries = [{"object": f"series:{sr['id']}", "node": sr["node"]} for sr in series]
    # N5 所有权贯穿：image 系列声明的 cbar_node 直接进入有效绑定——
    # 组合端据它把旧色条区域替换为片段新色条，不需要调用方再手工传 axes_nodes。
    for sr in series:
        cbar_node = sr.get("cbar_node")
        if cbar_node:
            if cbar_node not in node_ids:
                raise BindError(
                    "bind_node_not_graphic", f"cbar_node {cbar_node!r} is not in the scene"
                )
            entries.append({"object": "axes:ax1", "node": cbar_node})
    for node_id in request.get("axes_nodes") or []:
        if node_id not in node_ids:
            raise BindError("bind_node_not_graphic", f"axes node {node_id!r} is not in the scene")
        entries.append({"object": "axes:ax1", "node": node_id})
    binding = {
        "model_rev": model["rev"],
        "scene_digest": scene_digest,
        "entries": entries,
    }
    legend_req = request.get("legend")
    if legend_req is not None:
        binding["legend"] = _legend_spec_from_request(legend_req, series, node_ids, graphic_ids)
    binding["entries"].extend(
        {"object": "text:" + item["id"], "node": item["node"]} for item in texts
    )
    chartmodel.validate_binding(binding, model)
    result = {"model": model, "binding": binding}
    context = request.get("recipe_context")
    if context is not None:
        result.update(_recipe_outcome(model, context))
    return result


def _recipe_outcome(model: dict, context: object) -> dict:
    """可选的 0178 配方校验；缺省请求完全不走这里，返回形状不变。"""
    if not isinstance(context, dict):
        raise BindError("bind_evidence_invalid", "recipe_context must be an object")
    profile = context.get("profile")
    table = context.get("table")
    family = context.get("family")
    if profile is None or not isinstance(table, str) or not table:
        raise BindError("bind_evidence_invalid", "recipe_context needs profile and table")
    if not isinstance(family, str) or not family:
        raise BindError("bind_evidence_invalid", "recipe_context needs family")
    from tavotto.engine import chartrecipe  # noqa: PLC0415 — 可选路径，避免父进程导入链变重

    confirmed = context.get("confirmed")
    if isinstance(confirmed, dict):
        confirmed = chartrecipe.Confirmed(**confirmed)
    elif confirmed is None:
        confirmed = chartrecipe.Confirmed()
    outcome = chartrecipe.problems_for_model(
        profile,
        model,
        table=table,
        family=family,
        why=str(context.get("why") or "图表绑定"),
        confirmed=confirmed,
        values=context.get("values"),
    )
    if outcome["problems"]:
        raise BindError("bind_evidence_invalid", f"recipe problems: {outcome['problems'][:3]}")
    return {"recipe_unchecked": outcome["unchecked"]} if outcome["unchecked"] else {}


def _legend_spec_from_request(
    legend_req: object, series: list[dict], node_ids: set[str], graphic_ids: set[str]
) -> list[dict]:
    """确认请求的 ``legend`` → 绑定合同的 ``legend``（就地翻译 series 节点 → id）。

    判据：区域节点必须在场景里且是图形元素（与系列节点同一 ``graphic_ids`` 口径，
    否则 `bind_node_not_graphic`）；条目指认的 series_node 必须是本次绑定的某个
    系列节点。形状与值域的最终把关在 `chartmodel.validate_binding`（同一个闸）。
    """
    if not isinstance(legend_req, list) or not legend_req:
        raise BindError("bind_evidence_invalid", "legend must be a non-empty list")
    series_by_node = {}
    for sr in series:
        series_by_node.setdefault(sr["node"], sr["id"])
    legend = []
    for i, item in enumerate(legend_req):
        if not isinstance(item, dict) or set(item) - set(LEGEND_REQUEST_KEYS):
            raise BindError("bind_evidence_invalid", f"legend[{i}] field set")
        node = item.get("node")
        if node not in node_ids:
            raise BindError("bind_node_not_graphic", f"legend node {node!r} is not in the scene")
        if node not in graphic_ids:
            raise BindError(
                "bind_node_not_graphic", f"legend node {node!r} is not a graphic element"
            )
        entries_req = item.get("entries")
        if not isinstance(entries_req, list) or not entries_req:
            raise BindError(
                "bind_evidence_invalid", f"legend[{i}].entries must be a non-empty list"
            )
        entries = []
        for k, entry in enumerate(entries_req):
            if not isinstance(entry, dict) or set(entry) - set(LEGEND_ENTRY_REQUEST_KEYS):
                raise BindError("bind_evidence_invalid", f"legend[{i}].entries[{k}] field set")
            out = {"index": entry.get("index"), "label": entry.get("label")}
            series_node = entry.get("series_node")
            if series_node is not None:
                if series_node not in series_by_node:
                    raise BindError(
                        "bind_node_not_graphic",
                        f"legend[{i}].entries[{k}].series_node {series_node!r} is not a bound series node",
                    )
                out["series"] = series_by_node[series_node]
            entries.append(out)
        legend.append(
            {
                "id": item.get("id"),
                "node": node,
                "rect": item.get("rect"),
                "entries": entries,
            }
        )
    return legend


def preview_deviation(
    model: dict, current_node_extents: dict[str, tuple[float, float]]
) -> list[dict]:
    """确认预览的几何偏差报告：每个系列「重算后位置」与「场景现状」的轴分数差。

    ``current_node_extents``：node id → 该节点当前在轴分数坐标系里的 (fx, fy)
    代表点（前端从场景几何提取；线性/log 的分数映射是纯公式——SG01 实验二
    证明它与 matplotlib 一致到 1e-9）。
    """
    ax = model["axes"][0]
    out = []
    for sr in model["series"]:
        col_x, col_y = chartmodel.series_coordinates(sr, model["dataset"]["columns"])
        pairs = zip(col_x, col_y)
        if "missing_rows" in sr:
            pairs = (pair for pair in pairs if all(map(math.isfinite, pair)))
        pair = next(pairs, None)
        if pair is None:
            continue
        first = _frac(pair[0], ax["xlim"], ax["xscale"]), _frac(pair[1], ax["ylim"], ax["yscale"])
        cur = current_node_extents.get(sr["node"])
        out.append(
            {
                "series": sr["id"],
                "node": sr["node"],
                "recomputed_first_frac": first,
                "current_frac": list(cur) if cur else None,
                "delta": [first[0] - cur[0], first[1] - cur[1]] if cur else None,
            }
        )
    return out


def _frac(v: float, lim: list[float], scale: str) -> float:
    lo, hi = lim
    if scale == "log":
        return (math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))
    return (v - lo) / (hi - lo)
