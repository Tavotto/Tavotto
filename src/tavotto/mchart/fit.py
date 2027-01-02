"""自动标定：画一遍、量与来源页的差、补到可调字段上。结果由 ``paint.compare`` 把关。"""

from __future__ import annotations

import copy
import math

from . import claims, key


def _center(box):
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def _mean(values):
    return sum(values) / len(values) if values else 0.0


def _away(point, box) -> float:
    """点到矩形的距离（框内为 0）。"""
    x, y = point
    return math.hypot(max(box["x0"] - x, 0, x - box["x1"]), max(box["y0"] - y, 0, y - box["y1"]))


def _spot(found: dict, text: dict) -> tuple:
    """页面文字在页上的落点（挂在子图上的按它的锚点与偏移换算）。"""
    if not (anchor := text.get("data_anchor")):
        return text["x"], text["y"]
    index = next(i for i, a in enumerate(found["axes"]) if a["id"] == anchor["axes"])
    box, axis = found["panels"][index], found["axes"][index]
    across, up = (
        anchor[d] if anchor.get("space") == "axes" else _fraction(axis, d, anchor[d]) for d in "xy"
    )
    return (
        box["x0"] + across * (box["x1"] - box["x0"]) + text["x"],
        box["y1"] - up * (box["y1"] - box["y0"]) - text["y"],
    )


def _fraction(axis: dict, dim: str, value: float) -> float:
    low, high = axis[dim + "lim"]
    if axis[dim + "scale"] == "log":
        low, high, value = (math.log10(v) for v in (low, high, value))
    return (value - low) / (high - low)


def _headings(found: dict, page: dict) -> dict:
    """整页总标题、总轴标题各认页上字同、离落点最近的那一处：``{id(图元): 文字 id}``。"""
    taken: dict = {}
    for text in found["texts"]:
        if text["id"] not in found["headings"]:
            continue
        same = [i for i in page["texts"] if claims(text["text"], i["key"]) and id(i) not in taken]
        if same:
            best = min(same, key=lambda i: math.dist(_center(i["box"]), _spot(found, text)))
            taken[id(best)] = text["id"]
    return taken


def _powers(found: dict, page: dict) -> dict:
    """×10ⁿ 的指数单独成一段，容易当成同字的刻度文字：认紧接在“×10”后面的小字。"""
    taken: dict = {}
    for text in found["texts"]:
        if "follows_ticks" not in text:
            continue
        spot = _spot(found, text)
        pieces = [i for i in page["texts"] if claims(text["text"], i["key"])]
        bodies = [i for i in pieces if "10" in i["key"]]
        if not bodies:
            continue
        body = min(bodies, key=lambda i: math.dist(i["origin"], spot))
        taken[id(body)] = text["id"]
        for item in pieces:
            gap = item["box"][0] - body["box"][2]
            rise = body["origin"][1] - item["origin"][1]
            if item["size"] < body["size"] and abs(gap) < body["size"] / 2:
                if 0 < rise < body["size"]:
                    taken[id(item)] = text["id"]
    return taken


def _claimed(found: dict, page: dict):
    """页上的文字各认到哪个角色：``(角色, 图元)``。

    角色是 ``(子图序号, 名目)`` 或 ``("text", 文字 id)``；认不到的是 None。几个子图都认得时归最近的那个：
    横轴的字只认在它上方的子图，纵轴的字只认在它右侧的。
    """
    panels, several = found["panels"], len(found["panels"]) > 1
    names = [
        {d: {key(t["label"]) for t in _names(axis, d)} for d in "xy"} for axis in found["axes"]
    ]
    headings = _headings(found, page)

    def legend_of(cx, cy, text):
        for legend in found["legends"]:
            x, y, w, h = legend["rect"]
            if (
                x - 2 <= cx <= x + w + 2
                and y - 2 <= cy <= y + h + 2
                and any(claims(e["label"], text) for e in legend["entries"])
            ):
                return next(i for i, a in enumerate(found["axes"]) if a["id"] == legend["axes"])
        return None

    headings |= _powers(found, page)
    for item in page["texts"]:
        (cx, cy), text = _center(item["box"]), item["key"]
        role = ("text", headings[id(item)]) if id(item) in headings else None
        if role is None:
            for at, scale in enumerate(found.get("scales", ())):
                x, y, w, h = scale["rect"]
                em, side = item["size"], scale["side"]
                if side in ("left", "right"):
                    gap, along = (
                        (cx - x - w if side == "right" else x - cx),
                        y - em <= cy <= y + h + em,
                    )
                else:
                    gap, along = (
                        (cy - y - h if side == "bottom" else y - cy),
                        x - em <= cx <= x + w + em,
                    )
                if 0 < gap < 6 * em and along:
                    upright = side in ("left", "right")
                    if (item["angle"] or not upright) and claims(
                        scale["spec"]["colorbar_title"], text
                    ):
                        role = (at, "scale_title")
                    elif text in {key(name) for name in scale["names"]}:
                        role = (at, "scale")
        if role is None and (at := legend_of(cx, cy, text)) is not None:
            role = (at, "legend")
        if role is None:
            fits = []  # (距离, 子图序号, 名目)
            for index, (axis, panel) in enumerate(zip(found["axes"], panels, strict=True)):
                below, left = cy > panel["y1"], cx < panel["x0"]
                if _on_right(axis):
                    left = cx > panel["x1"]
                if "x_axis_side" in axis:
                    below = cy < panel["y0"]
                # 几个子图时刻度文字只能落在自己那一段轴旁：别处同字的（另一图对数刻度的指数）不认
                reach = item["size"] if several else math.inf
                beside_x = panel["x0"] - reach <= cx <= panel["x1"] + reach
                beside_y = panel["y0"] - reach <= cy <= panel["y1"] + reach
                if text in names[index]["x"] and below and beside_x:
                    name = "tick_x"
                elif text in names[index]["y"] and left and beside_y and not item["angle"]:
                    name = "tick_y"
                elif claims(axis["xlabel"], text) and below:
                    name = "xlabel"
                elif claims(axis["ylabel"], text) and item["angle"] and (left or not several):
                    name = "ylabel"
                else:
                    continue
                fits.append((_away((cx, cy), panel), index, name))
            if fits:
                role = min(fits)[1:]
        if role is None:
            same = [
                t
                for t in found["texts"]
                if t["id"] not in found["headings"] and claims(t["text"], text)
            ]
            if same:
                best = min(same, key=lambda t: math.dist((cx, cy), _spot(found, t)))
                role = ("text", best["id"])
        yield role, item


def _roles(found: dict, page: dict) -> dict:
    """页上的文字按角色分组，每组按键值排好。"""
    groups: dict = {}
    for role, item in _claimed(found, page):
        text = item["key"]
        if role:
            x, y = item["origin"]
            turned = found["axes"][0].get("tick_label_baseline")
            if role[1] == "tick_x" and turned and turned["align"] == "right" and item.get("end"):
                x, y = item["end"]  # 右对齐的斜排标签钉在末端
            groups.setdefault(role, []).append((text, (x, y, x, y)))
    for items in groups.values():
        items.sort()
    return groups


# 锚在中间、末端的角色：替换字比原字宽多少，起点按这个比例往回挪
_ANCHORS = {"tick_x": 0.5, "tick_y": 1.0, "xlabel": 0.5, "ylabel": 0.5, "scale_title": 0.5}
_SCALE_ANCHORS = {"right": 0.0, "left": 1.0, "top": 0.5, "bottom": 0.5}


def _text_anchor(found: dict, text_id: str) -> float:
    """标题居中；写在坐标区里的文字照它自己的对齐。"""
    at = next(i for i, t in enumerate(found["texts"]) if t["id"] == text_id)
    if not text_id.startswith("note"):
        return 0.5
    edits = found["overrides"]
    ha = [e["value"] for e in edits if (e["gid"], e["prop"]) == (f"fig.texts_{at}", "ha")]
    return dict(left=0.0, center=0.5, right=1.0)[ha[-1] if ha else "left"]


def anchored(found: dict, page: dict) -> tuple[dict, list]:
    """来源页里换了字体的文字（``widen``：随包字体比原字宽多少磅）换算成画面应落的位置。

    同一行里，替换字之后的段顺延，居中、右对齐的整行按锚点回挪。回换算后的页与新出的问题
    （变长后出页、或压到原先不挨着的文字）。
    """
    if not any(item.get("widen") for item in page["texts"]):
        return page, []
    spans = []
    for role, item in _claimed(found, page):
        angle = math.radians(item["angle"])
        u = (math.cos(angle), -math.sin(angle))
        x, y = item["origin"]
        left, top, right, bottom = item["box"]
        start = x * u[0] + y * u[1]
        reach = max(cx * u[0] + cy * u[1] for cx in (left, right) for cy in (top, bottom))
        across = x * -u[1] + y * u[0]
        name = role[1] if role else None
        anchor = _text_anchor(found, name) if role and role[0] == "text" else _ANCHORS.get(name, 0)
        if name == "tick_y" and _on_right(found["axes"][role[0]]):
            anchor = 0.0
        if name == "scale":
            anchor = _SCALE_ANCHORS[found["scales"][role[0]]["side"]]
        spans.append((item["angle"], across, start, reach, u, anchor if role else None, item, role))
    lines: list = []
    for span in sorted(spans, key=lambda s: (s[0], s[2])):  # 同向的按走向
        angle, across, start, size = *span[:3], span[6]["size"]
        mine = span[7]
        line = next(
            (
                line
                for line in reversed(lines)
                if line[0][0] == angle
                # 上下标偏离基线不到一个字高；它认不到角色，跟着同行走
                and abs(line[0][1] - across) < 0.8 * max(size, line[0][6]["size"])
                and start - max(s[3] for s in line) < size
                # 各有各的角色就不是一行：最上面的刻度文字紧挨着 ×10ⁿ
                and not (
                    mine
                    and size >= 0.9 * max(s[6]["size"] for s in line)  # 上下标总跟着同行走
                    and any(s[7] not in (None, mine) for s in line)
                )
            ),
            None,
        )
        if line is None:
            lines.append(line := [])
        line.append(span)
    moved = []  # (行号, 原文字, 换算后的文字)
    for number, line in enumerate(lines):
        total, before = sum(s[6].get("widen", 0) for s in line), 0.0
        anchor = next((s[5] for s in line if s[5] is not None), 0.0)
        for *_, u, _anchor, item, _role in line:
            shift, widen = before - anchor * total, item.get("widen", 0)
            before += widen
            box = list(item["box"])
            for axis in (0, 1):
                box[axis] += shift * u[axis]
                box[axis + 2] += shift * u[axis]
                far = axis + 2 if u[axis] > 0 else axis
                box[far] += widen * u[axis]
            origin = tuple(v + shift * d for v, d in zip(item["origin"], u))
            moved.append((number, item, dict(item, origin=origin, box=tuple(box))))
    width, height = page["page"]

    def inside(box):
        return min(box[0], box[1]) >= -0.5 and box[2] <= width + 0.5 and box[3] <= height + 0.5

    def overlap(a, b):
        return min(a[2], b[2]) - max(a[0], b[0]) > 0.5 and min(a[3], b[3]) - max(a[1], b[1]) > 0.5

    issues = []
    for number, old, new in moved:
        spot = dict(at=[round(v, 2) for v in new["box"][:2]], text=new["text"])
        if inside(old["box"]) and not inside(new["box"]):
            issues.append(dict(code="text_outside", **spot))
        if any(
            other != number
            and overlap(new["box"], later["box"])
            and not overlap(old["box"], first["box"])
            for other, first, later in moved
        ):
            issues.append(dict(code="text_overlap", **spot))
    return dict(page, texts=[new for _, _, new in moved]), issues


def _deltas(want, got):
    """同一角色里同名文字两两相减（来源 − 我们）。"""
    left = list(got)
    found = []
    for text, box in want:
        same = [i for i, (t, _) in enumerate(left) if t == text]
        if not same:
            continue
        cx, cy = _center(box)
        best = min(
            same, key=lambda i: abs(_center(left[i][1])[0] - cx) + abs(_center(left[i][1])[1] - cy)
        )
        ox, oy = _center(left.pop(best)[1])
        found.append((text, cx - ox, cy - oy))
    return found


def _frame(legend: dict, page: dict):
    x, y, w, h = legend["rect"]
    boxes = []
    for stroke in page["strokes"]:
        xs, ys = [p[0] for p in stroke["points"]], [p[1] for p in stroke["points"]]
        box = (min(xs), min(ys), max(xs), max(ys))
        off = max(abs(box[0] - x), abs(box[1] - y), abs(box[2] - x - w), abs(box[3] - y - h))
        if len(stroke["points"]) >= 4 and off < 12:
            boxes.append((off, box))
    return min(boxes)[1] if boxes else None


def _pitch(items, axis):
    values = sorted({round(_center(box)[axis], 1) for _, box in items})
    steps = [b - a for a, b in zip(values, values[1:]) if b - a > 2]
    return _mean(steps) if steps else None


def _set(found, gid, prop, change, low, high):
    for edit in found["overrides"]:
        if edit["gid"] == gid and edit["prop"] == prop:
            edit["value"] = round(min(max(edit["value"] + change, low), high), 4)


def _value(found, gid, prop):
    return next(e["value"] for e in found["overrides"] if e["gid"] == gid and e["prop"] == prop)


def _frame_from_data(axis, ref, page) -> None:
    """坐标区不画时页上没有框可对齐（来源落笔对齐像素格）：用画出来的图元外框校绘图区。"""

    def extent(source):
        points = [p for s in source["strokes"] for p in s["points"]]
        points += [p for f in source["fills"] for p in f["points"]]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        return min(xs), min(ys), max(xs), max(ys)

    a, b = extent(ref), extent(page)
    x, y, w, h = axis["rect"]
    move = [want - got for want, got in zip(a, b)]
    if max(abs(v) for v in move) < 2:
        axis["rect"] = [x + move[0], y + move[1], w + move[2] - move[0], h + move[3] - move[1]]


def _names(axis: dict, dim: str) -> list:
    """一根轴写死了文字的主刻度。"""
    fixed = axis.get("fixed_ticks", {}).get(dim, {}).get("major", [])
    return [*axis.get("named_ticks", {}).get(dim, []), *fixed]


def turned_labels(found: dict) -> dict | None:
    """横轴斜排刻度标签的认领条件；没有斜排就没有。"""
    axis = found["axes"][0]
    if not (at := axis.get("tick_label_baseline")):
        return None
    names = _names(axis, "x")
    return dict(
        keys={key(t["label"]) for t in names}, align=at["align"], below=found["panels"][0]["y1"]
    )


def colour_bands(found: dict) -> list:
    """填色等高线：所在绘图区的外框与各段颜色；格子图：格子铺到的那一块与色表。"""
    boxes = {axis["id"]: axis["rect"] for axis in found["axes"]}
    limits = {axis["id"]: (axis["xlim"], axis["ylim"]) for axis in found["axes"]}
    bands = []
    for series in found["series"]:
        spec = series.get("image_spec", {})
        if spec.get("contours", {}).get("filled"):
            x, y, w, h = boxes[series["axes"]]
            colors = [[int(c[k : k + 2], 16) for k in (1, 3, 5)] + [255] for c in spec["colors"]]
            bands.append(((x, y, x + w, y + h), colors))
        elif spec.get("exact_cells"):
            x, y, w, h = boxes[series["axes"]]
            extent, (across, up) = spec["extent"], limits[series["axes"]]
            left, right = sorted(
                x + w * min(max((v - across[0]) / (across[1] - across[0]), 0), 1)
                for v in extent[:2]
            )
            top, bottom = sorted(  # 页面坐标朝下
                y + h * min(max((up[1] - v) / (up[1] - up[0]), 0), 1) for v in extent[2:]
            )
            colors = [[int(c[k : k + 2], 16) for k in (1, 3, 5)] + [255] for c in spec["colors"]]
            values = found["dataset"]["grids"][series["grid"]]["values"]
            rows, cols = len(values), len(values[0])
            edges = (  # 每条格子边在页面上的位置
                [
                    x
                    + w
                    * (extent[0] + (extent[1] - extent[0]) * k / cols - across[0])
                    / (across[1] - across[0])
                    for k in range(cols + 1)
                ],
                [
                    y
                    + h * (up[1] - extent[2] - (extent[3] - extent[2]) * k / rows) / (up[1] - up[0])
                    for k in range(rows + 1)
                ],
            )
            bands.append(((left, top, right, bottom), colors, edges))
    return bands


def calibrate(found: dict, ref: dict, draw, passes: int = 4) -> dict:
    """``draw(草稿) -> 页面图元``。"""
    result = copy.deepcopy(found)
    want = _roles(result, ref)
    for _ in range(passes):
        page = draw(result)
        got = _roles(result, page)
        axis = result["axes"][0]
        if result["hidden"]:
            _frame_from_data(axis, ref, page)
        moved = {role: _deltas(items, got.get(role, [])) for role, items in want.items()}
        for index, axis in enumerate(result["axes"]):
            _axis_text(result, index, axis, moved)
        for text in result["texts"]:
            if rows := moved.get(("text", text["id"])):
                text["x"] += _mean([d[1] for d in rows])
                # 挂在子图上的偏移向上为正，页面坐标向下为正
                text["y"] += _mean([d[2] for d in rows]) * (-1 if "data_anchor" in text else 1)
        for at, scale in enumerate(result["scales"]):
            if rows := moved.get((at, "scale")):
                style = scale["spec"]["colorbar_style"]
                size = _value(result, scale["gid"], "fontsize")
                dx, dy = (_mean([d[i] for d in rows]) for i in (1, 2))
                away = dict(right=dx, left=-dx, bottom=dy, top=-dy)[scale["side"]]
                style["label_pad"] = max(style["label_pad"] + away, 0.0)
                if scale["side"] in ("left", "right"):
                    style["label_shift_em"][1] -= dy / size
                else:
                    style["label_shift_em"][0] += dx / size
            if rows := moved.get((at, "scale_title")):
                title = scale["spec"]["colorbar_style"]["title"]
                dx, dy = (_mean([d[i] for d in rows]) for i in (1, 2))
                away = dict(right=dx, left=-dx, bottom=dy, top=-dy)[scale["side"]]
                title["gap"] = max(title["gap"] + away, 0.0)
        for legend in result["legends"]:
            index = next(i for i, a in enumerate(result["axes"]) if a["id"] == legend["axes"])
            role = (index, "legend")
            _legend(
                result,
                index,
                legend,
                ref,
                page,
                want.get(role, []),
                got.get(role, []),
                moved.get(role, []),
            )
    return result


def _on_right(axis) -> bool:
    """纵轴的刻度与文字在右边。"""
    return "right_y_of" in axis or "y_axis_side" in axis


def _axis_text(found, index, axis, moved) -> None:
    """一个子图的刻度文字与轴标题按量到的差挪。"""
    x, y = (moved.get((index, f"tick_{d}"), []) for d in "xy")
    if (below := axis.get("tick_label_baseline")) and x:
        below["x"] = max(below["x"] + _mean([d[2] for d in x]), 0.0)
        below["dx"] += _mean([d[1] for d in x])
    pad = axis["tick_label_pad"]
    right = _on_right(axis)
    if "x" in pad:
        pad["x"] = max(
            pad["x"] + _mean([d[2] for d in x]) * (-1 if "x_axis_side" in axis else 1), 0
        )
    pad["y"] = max(pad["y"] - _mean([d[1] for d in y]) * (-1 if right else 1), 0.0)
    if y:
        size = _value(found, f"axes_{index}.yticks", "fontsize")
        axis["tick_label_shift"]["y"][1] -= _mean([d[2] for d in y]) / size
    beside = "right_ylabel_layout" if right else "left_ylabel_layout"
    for role, name in (("xlabel", "xlabel_tick_clearance"), ("ylabel", beside)):
        if rows := moved.get((index, role)):
            offset = axis[name]["offset_pt"]
            offset[0] += _mean([d[1] for d in rows])
            offset[1] += _mean([d[2] for d in rows])


def _boxes(page) -> list:
    boxes = [f["box"] for f in page["fills"]]  # 实心记号没有描边
    for stroke in page["strokes"]:
        xs, ys = [p[0] for p in stroke["points"]], [p[1] for p in stroke["points"]]
        boxes.append((min(xs), min(ys), max(xs), max(ys)))
    return boxes


def _key_drops(legend, page, items) -> list:
    """从上往下每个有线样本或记号的行里，样本中心比文字基线高出多少（向下为正）。"""
    x, y, w, h = legend["rect"]
    boxes, drops = _boxes(page), []
    for _, row in sorted(items, key=lambda i: (i[1][1], i[1][0])):
        found = []  # (优先级, 高出基线)
        for left, low, right, high in boxes:
            middle = (low + high) / 2
            if (
                x + 0.5 < left <= right < row[0] <= x + w
                # 横线样本或小记号；色块样本另由 _key_block 校
                and (high - low < 0.05 or max(right - left, high - low) < 9)
                and row[1] - 9 < middle < row[1] + 2
            ):
                found.append(((right - left > 9, high - low >= 0.05), middle - row[1]))
        if found:
            # 长线样本优先，其次记号、竖棒：误差示意的帽也是短横线，高低不代表样本中心
            drops.append(max(found, key=lambda f: f[0])[1])
    return drops


def _key_block(legend, page, items):
    """从上往下第一个色块样本的 (高, 中心比文字基线高出多少)；没有色块时为 None。"""
    x, y, w, h = legend["rect"]
    for _, row in sorted(items, key=lambda i: (i[1][1], i[1][0])):
        for left, low, right, high in _boxes(page):  # 空心的同心椭圆只有描边
            inside = x + 0.5 < left <= right < row[0] <= x + w and right - left > 9
            if inside and high - low > 1 and row[1] - 9 < (low + high) / 2 < row[1] + 2:
                return high - low, (low + high) / 2 - row[1]
    return None


def _legend(found, index, item, ref, page, want, got, moved) -> None:
    gid = f"axes_{index}.legend"
    size = _value(found, gid, "fontsize")
    for axis, prop in ((1, "labelspacing"), (0, "columnspacing")):
        theirs, ours = _pitch(want, axis), _pitch(got, axis)
        if axis == 0:  # 列距按每列最左的文字量
            theirs, ours = _columns(want), _columns(got)
        if theirs is not None and ours is not None:
            _set(found, gid, prop, (theirs - ours) / size, 0.0, 6.0)
    if want and got:
        theirs, ours = _key_drops(item, ref, want), _key_drops(item, page, got)
        if theirs and ours:  # 键高决定线样本对文字的高低
            # 带下标的行高低略有不同，全图例只有一个键高：按各行平均。认到的行数不同时只看第一行
            rows = len(theirs) if len(theirs) == len(ours) else 1
            off = _mean(theirs[:rows]) - _mean(ours[:rows])
            item["handle_height"] = round(
                min(max(item["handle_height"] - off / size / 0.35, 0.05), 10.0), 4
            )
        theirs, ours = _key_block(item, ref, want), _key_block(item, page, got)
        if "sample_box" in item and theirs and ours:  # 色块高会按名称字体的行高缩放
            box = item["sample_box"]
            # 页面坐标只精确到 0.05 pt 上下，差得更小的不跟
            if abs(theirs[0] - ours[0]) > 0.1:
                box[2] = round(min(box[2] * theirs[0] / ours[0], 3.0), 4)
            if abs(theirs[1] - ours[1]) > 0.1:
                box[3] = round(min(max(box[3] - (theirs[1] - ours[1]) / size, -1), 1), 4)
    edges = item["row_padding"]["clear"]
    a, b = _frame(item, ref), _frame(item, page)
    if moved and want and got:
        first_want = min(want, key=lambda i: (round(i[1][0]), i[1][1]))
        first_got = min(got, key=lambda i: (round(i[1][0]), i[1][1]))
        edges[0] += (first_want[1][0] - first_got[1][0]) / size
        edges[1] += (_center(first_want[1])[1] - _center(first_got[1])[1]) / size
        if a and b:
            edges[2] += ((a[2] - a[0]) - (b[2] - b[0])) / size - (
                first_want[1][0] - first_got[1][0]
            ) / size
            edges[3] += ((a[3] - a[1]) - (b[3] - b[1])) / size - (
                _center(first_want[1])[1] - _center(first_got[1])[1]
            ) / size
    edges[:] = [round(min(max(v, 0.0), 10.0), 4) for v in edges]
    item["row_padding"]["painted"] = list(edges)


def _columns(items):
    """相邻两列文字左缘之差。"""
    lefts = []
    for x in sorted(box[0] for _, box in items):
        if not lefts or x - lefts[-1] > 2:
            lefts.append(x)
    return _mean([b - a for a, b in zip(lefts, lefts[1:])]) if len(lefts) > 1 else None
