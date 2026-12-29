"""自动标定：画一遍、量与来源页的差、补到可调字段上。结果由 ``paint.compare`` 把关。"""

from __future__ import annotations

import copy
import math

from . import claims, key


def _center(box):
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def _mean(values):
    return sum(values) / len(values) if values else 0.0


def _claimed(found: dict, page: dict):
    """页上的文字各认到哪个角色：``(角色, 文字)``；认不到的角色是 None。"""
    axis, panel = found["axes"][0], found["panel"]
    names = {d: {key(t["label"]) for t in axis.get("named_ticks", {}).get(d, [])} for d in "xy"}
    legend = found["legends"][0] if found["legends"] else None
    entries = [e["label"] for e in legend["entries"]] if legend else []
    for item in page["texts"]:
        (cx, cy), text = _center(item["box"]), item["key"]
        role = None
        if legend:
            x, y, w, h = legend["rect"]
            if (
                x - 2 <= cx <= x + w + 2
                and y - 2 <= cy <= y + h + 2
                and any(claims(e, text) for e in entries)
            ):
                role = "legend"
        if role is None:
            if text in names["x"] and cy > panel["y1"]:
                role = "tick_x"
            elif text in names["y"] and cx < panel["x0"] and not item["angle"]:
                role = "tick_y"
            elif claims(axis["xlabel"], text) and cy > panel["y1"]:
                role = "xlabel"
            elif claims(axis["ylabel"], text) and item["angle"]:
                role = "ylabel"
            else:
                role = next((t["id"] for t in found["texts"] if claims(t["text"], text)), None)
        yield role, item


def _roles(found: dict, page: dict) -> dict:
    """页上的文字按角色分组，每组按键值排好。"""
    axis, groups = found["axes"][0], {}
    for role, item in _claimed(found, page):
        text = item["key"]
        if role:
            x, y = item["origin"]
            turned = axis.get("tick_label_baseline")
            if role == "tick_x" and turned and turned["align"] == "right" and item.get("end"):
                x, y = item["end"]  # 右对齐的斜排标签钉在末端
            groups.setdefault(role, []).append((text, (x, y, x, y)))
    for items in groups.values():
        items.sort()
    return groups


# 锚在中间、末端的角色：替换字比原字宽多少，起点按这个比例往回挪
_ANCHORS = {"tick_x": 0.5, "tick_y": 1.0, "xlabel": 0.5, "ylabel": 0.5}


def anchored(found: dict, page: dict) -> tuple[dict, list]:
    """来源页里换了字体的文字（``widen``：随包字体比原字宽多少磅）换算成画面应落的位置。

    同一行里，替换字之后的段顺延，居中、右对齐的整行按锚点回挪。回换算后的页与新出的问题
    （变长后出页、或压到原先不挨着的文字）。
    """
    if not any(item.get("widen") for item in page["texts"]):
        return page, []
    centered = {t["id"] for t in found["texts"]}
    spans = []
    for role, item in _claimed(found, page):
        angle = math.radians(item["angle"])
        u = (math.cos(angle), -math.sin(angle))
        x, y = item["origin"]
        left, top, right, bottom = item["box"]
        start = x * u[0] + y * u[1]
        reach = max(cx * u[0] + cy * u[1] for cx in (left, right) for cy in (top, bottom))
        across = x * -u[1] + y * u[0]
        anchor = 0.5 if role in centered else _ANCHORS.get(role, 0.0)
        spans.append((item["angle"], across, start, reach, u, anchor if role else None, item))
    lines: list = []
    for span in sorted(spans, key=lambda s: (s[0], s[2])):  # 同向的按走向
        angle, across, start, size = *span[:3], span[6]["size"]
        line = next(
            (
                line
                for line in reversed(lines)
                if line[0][0] == angle
                # 上下标偏离基线不到一个字高；它认不到角色，跟着同行走
                and abs(line[0][1] - across) < 0.8 * max(size, line[0][6]["size"])
                and start - max(s[3] for s in line) < size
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
        for *_, u, _anchor, item in line:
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


def _frame(found: dict, page: dict):
    x, y, w, h = found["legends"][0]["rect"]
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


def turned_labels(found: dict) -> dict | None:
    """横轴斜排刻度标签的认领条件；没有斜排就没有。"""
    axis = found["axes"][0]
    if not (at := axis.get("tick_label_baseline")):
        return None
    names = axis.get("named_ticks", {}).get("x", [])
    return dict(
        keys={key(t["label"]) for t in names}, align=at["align"], below=found["panel"]["y1"]
    )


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
        if (below := axis.get("tick_label_baseline")) and (rows := moved.get("tick_x")):
            below["x"] = max(below["x"] + _mean([d[2] for d in rows]), 0.0)
            below["dx"] += _mean([d[1] for d in rows])
        pad = axis["tick_label_pad"]
        pad["x"] = max(pad["x"] + _mean([d[2] for d in moved.get("tick_x", [])]), 0.0)
        pad["y"] = max(pad["y"] - _mean([d[1] for d in moved.get("tick_y", [])]), 0.0)
        if rows := moved.get("tick_y"):
            size = _value(result, "axes_0.yticks", "fontsize")
            axis["tick_label_shift"]["y"][1] -= _mean([d[2] for d in rows]) / size
        for role, name in (("xlabel", "xlabel_tick_clearance"), ("ylabel", "left_ylabel_layout")):
            if rows := moved.get(role):
                offset = axis[name]["offset_pt"]
                offset[0] += _mean([d[1] for d in rows])
                offset[1] += _mean([d[2] for d in rows])
        for text in result["texts"]:
            if rows := moved.get(text["id"]):
                text["x"] += _mean([d[1] for d in rows])
                text["y"] += _mean([d[2] for d in rows])
        if result["legends"]:
            _legend(
                result,
                ref,
                page,
                want.get("legend", []),
                got.get("legend", []),
                moved.get("legend", []),
            )
    return result


def _key_drop(found, page, items):
    """最上面一行里，线样本或记号的中心比文字基线高出多少（向下为正）。"""
    x, y, w, h = found["legends"][0]["rect"]
    top = min(items, key=lambda i: (i[1][1], i[1][0]))[1]
    boxes = [f["box"] for f in page["fills"]]  # 实心记号没有描边
    for stroke in page["strokes"]:
        xs, ys = [p[0] for p in stroke["points"]], [p[1] for p in stroke["points"]]
        boxes.append((min(xs), min(ys), max(xs), max(ys)))
    for left, low, right, high in boxes:
        middle = (low + high) / 2
        if (
            x + 0.5 < left <= right < top[0] <= x + w
            # 横线样本或小记号；色块样本的高度直接来自提取结果，不动
            and (high - low < 0.05 or max(right - left, high - low) < 9)
            and top[1] - 9 < middle < top[1] + 2
        ):
            return middle - top[1]
    return None


def _legend(found, ref, page, want, got, moved) -> None:
    size = _value(found, "axes_0.legend", "fontsize")
    for axis, prop in ((1, "labelspacing"), (0, "columnspacing")):
        theirs, ours = _pitch(want, axis), _pitch(got, axis)
        if axis == 0:  # 列距按每列最左的文字量
            theirs, ours = _columns(want), _columns(got)
        if theirs is not None and ours is not None:
            _set(found, "axes_0.legend", prop, (theirs - ours) / size, 0.0, 6.0)
    if want and got:
        theirs, ours = _key_drop(found, ref, want), _key_drop(found, page, got)
        if theirs is not None and ours is not None:  # 键高决定线样本对文字的高低
            item = found["legends"][0]
            item["handle_height"] = round(
                min(max(item["handle_height"] - (theirs - ours) / size / 0.35, 0.05), 10.0), 4
            )
    edges = found["legends"][0]["row_padding"]["clear"]
    a, b = _frame(found, ref), _frame(found, page)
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
    found["legends"][0]["row_padding"]["painted"] = list(edges)


def _columns(items):
    """相邻两列文字左缘之差。"""
    lefts = []
    for x in sorted(box[0] for _, box in items):
        if not lefts or x - lefts[-1] > 2:
            lefts.append(x)
    return _mean([b - a for a, b in zip(lefts, lefts[1:])]) if len(lefts) > 1 else None
