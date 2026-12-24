"""Worksheet-backed pie sectors in a circular frame shared by chart sources."""

import math
import os

#: 径向文字字体度量缓存：`((fm, ttflist, len_ttf, len_afm, funcs), cached_size, entries)`。
#: 整组打包为单个不可变元组引用，避免并发读写时状态与字典脱节；
#: 字体注册表重载、addfont、ttflist 替换、cache_clear 或测试 monkeypatch 都会使缓存失效。
_RADIAL_FONT_CACHE: tuple | None = None
_RADIAL_FONT_CACHE_LIMIT = 256
_RADIAL_FONT_RC_KEYS = (
    "font.family",
    "font.style",
    "font.variant",
    "font.weight",
    "font.stretch",
    "font.size",
    "font.serif",
    "font.sans-serif",
    "font.cursive",
    "font.fantasy",
    "font.monospace",
)


def _radial_font_metrics(prop, font_manager, mpl) -> tuple[int, int, int]:
    """按字体属性缓存 `(ascender, descender, units_per_EM)`，避免径向标签每次绘制重复查字体。"""
    global _RADIAL_FONT_CACHE

    # 锁定文件路径或自定义 FontProperties 子类直接走原始查找，不缓存
    if type(prop) is not font_manager.FontProperties or prop.get_file() is not None:
        font = font_manager.get_font(font_manager.findfont(prop))
        return font.ascender, font.descender, font.units_per_EM

    fm = font_manager.fontManager
    ttflist = getattr(fm, "ttflist", ())
    afmlist = getattr(fm, "afmlist", ())
    fm_vars = vars(fm)
    funcs = (
        font_manager.findfont,
        font_manager.get_font,
        type(fm).findfont,
        fm_vars.get("findfont"),
    )
    cached_fn = getattr(fm, "_findfont_cached", None)
    cache_info = getattr(cached_fn, "cache_info", None)
    cached_size = cache_info().currsize if callable(cache_info) else None

    snap = _RADIAL_FONT_CACHE
    if (
        snap is not None
        and snap[0] is fm
        and snap[1] is ttflist
        and snap[2] == len(ttflist)
        and snap[3] == len(afmlist)
        and snap[4] == funcs
        and not (cached_size is not None and snap[5] is not None and cached_size < snap[5])
    ):
        entries = snap[6]
    else:
        entries = {}
        _RADIAL_FONT_CACHE = (fm, ttflist, len(ttflist), len(afmlist), funcs, cached_size, entries)

    rc = mpl.rcParams
    if type(rc) is mpl.RcParams:
        g = dict.__getitem__
        key = (
            tuple(prop.get_family()),
            prop.get_style(),
            prop.get_variant(),
            prop.get_weight(),
            prop.get_stretch(),
            prop.get_size(),
            os.environ.get("MPL_IGNORE_SYSTEM_FONTS"),
            tuple(g(rc, "font.family")),
            g(rc, "font.style"),
            g(rc, "font.variant"),
            g(rc, "font.weight"),
            g(rc, "font.stretch"),
            g(rc, "font.size"),
            tuple(g(rc, "font.serif")),
            tuple(g(rc, "font.sans-serif")),
            tuple(g(rc, "font.cursive")),
            tuple(g(rc, "font.fantasy")),
            tuple(g(rc, "font.monospace")),
        )
    else:
        key = (
            tuple(prop.get_family()),
            prop.get_style(),
            prop.get_variant(),
            prop.get_weight(),
            prop.get_stretch(),
            prop.get_size(),
            os.environ.get("MPL_IGNORE_SYSTEM_FONTS"),
            *(
                tuple(v) if isinstance(v, list) else v
                for v in (rc[k] for k in _RADIAL_FONT_RC_KEYS)
            ),
        )
    try:
        hit = entries.get(key)
    except TypeError:
        font = font_manager.get_font(font_manager.findfont(prop))
        return font.ascender, font.descender, font.units_per_EM
    if hit is not None:
        return hit

    font = font_manager.get_font(font_manager.findfont(prop))
    metrics = (font.ascender, font.descender, font.units_per_EM)
    new_size = cache_info().currsize if callable(cache_info) else None
    if len(entries) >= _RADIAL_FONT_CACHE_LIMIT:
        entries = {}
    entries[key] = metrics
    _RADIAL_FONT_CACHE = (fm, ttflist, len(ttflist), len(afmlist), funcs, new_size, entries)
    return metrics


def partition_rows(series, columns):
    """Yield each category path and its worksheet rows in parent/sibling order."""
    keys = [series["x"], *series["pie"].get("subcategories", [])]
    weights = columns[series["y"]]
    parents = [((), list(enumerate(weights)))]
    orders = series["pie"].get("sector_order", {})
    for key in keys:
        children = []
        order = orders.get(key, [])
        ranks = {row: position for position, row in enumerate(order)}
        category_ranks = {}
        if key in series["pie"].get("global_categories", ()):
            values = columns[key]
            names = dict.fromkeys(values[row] for row in order)
            names.update(dict.fromkeys(values))
            category_ranks = {name: rank for rank, name in enumerate(names)}
        for path, rows in parents:
            groups = {}
            for row, weight in rows:
                groups.setdefault(columns[key][row], []).append((row, weight))
            siblings = groups.items()
            if category_ranks:
                siblings = sorted(siblings, key=lambda item: category_ranks[item[0]])
            elif ranks:
                siblings = sorted(siblings, key=lambda item: ranks.get(item[1][0][0], len(ranks)))
            children.extend(((*path, name), members) for name, members in siblings)
        yield children
        parents = children


def sectors(series, columns):
    """Every ring partitions the same total and retains its parents' angular order."""
    spec = series["pie"]
    weights = columns[series["y"]]
    peak = max(weights)
    total = math.fsum(w / peak for w in weights)
    span = spec.get("sweep_angle", 360)
    turn = -span if spec["clockwise"] else span
    for groups in partition_rows(series, columns):
        previous = spec["start_angle"]
        cumulative = 0.0
        previous_parent = None
        ordinal = 0
        for index, (path, rows) in enumerate(groups):
            last = index == len(groups) - 1
            parent = path[:-1]
            if parent != previous_parent and not (last and spec.get("continue_final_ramp")):
                ordinal = 0
            weight = math.fsum(w / peak for _, w in rows)
            cumulative += weight
            end = spec["start_angle"] + turn * (1 if last else cumulative / total)
            yield path, rows, previous, end, weight / total, ordinal
            previous_parent = parent
            ordinal += 1
            previous = end


def contrast_color(rgba):
    red, green, blue, _ = rgba
    return "black" if 0.299 * red + 0.587 * green + 0.114 * blue >= 0.5 else "white"


def _face_color(rgba):
    return rgba


def _label_radius(inner, outer, policy):
    return (inner + outer) / 2 + policy.get("radial_offset", 0) * (outer - inner)


def _shade(ink, step):
    """Adjust lightness in Windows' integer HLS colour space (0 through 240)."""
    if not step:
        return ink
    rgb = bytes.fromhex(ink[1:])
    hi, lo = max(rgb), min(rgb)
    delta = hi - lo
    light = ((hi + lo) * 240 + 255) // 510
    adjusted = max(0, min(240, light + step))
    if not delta:
        return "#" + bytes([adjusted * 255 // 240] * 3).hex()
    denominator = hi + lo if light <= 120 else 510 - hi - lo
    saturation = (delta * 240 + denominator // 2) // denominator
    red, green, blue = [((hi - value) * 40 + delta // 2) // delta for value in rgb]
    if hi == rgb[0]:
        hue = blue - green
    elif hi == rgb[1]:
        hue = 80 + red - blue
    else:
        hue = 160 + green - red
    upper = (
        (adjusted * (240 + saturation) + 120) // 240
        if adjusted <= 120
        else adjusted + saturation - (adjusted * saturation + 120) // 240
    )
    lower = 2 * adjusted - upper

    def channel(angle):
        angle %= 240
        if angle < 40:
            value = lower + ((upper - lower) * angle + 20) // 40
        elif angle < 120:
            value = upper
        elif angle < 160:
            value = lower + ((upper - lower) * (160 - angle) + 20) // 40
        else:
            value = lower
        return (value * 255 + 120) // 240

    return "#" + bytes(channel(angle) for angle in (hue + 80, hue, hue - 80)).hex()


def inscribed_circle(box):
    from matplotlib.transforms import Affine2D, Affine2DBase

    class InscribedCircle(Affine2DBase):
        def __init__(self, box):
            super().__init__()
            self.box = box
            self.set_children(box)

        def get_matrix(self):
            x, y, width, height = self.box.bounds
            # Equivalent viewport fractions can differ by an arithmetic ULP.
            # Use one physical circle for rendering and path simplification on replay.
            radius = round(min(width, height) / 2, 10)
            center = (round(x + width / 2, 10), round(y + height / 2, 10))
            return Affine2D().scale(radius).translate(*center).get_matrix()

    return InscribedCircle(box)


def add(ax, series, columns, render_scale, mappable=None):
    import matplotlib as mpl
    from matplotlib import font_manager
    from matplotlib.patches import Wedge
    from matplotlib.text import Text

    from .bridgeboot import load_render_modules

    runtime = None

    def label_font(policy, row_style):
        nonlocal runtime
        family = policy.get("fontfamily")
        if "fontfamily" in row_style:
            # Reopening a row with an explicit face needs the same fallback
            # fonts as changing that face in the inspector.
            if runtime is None:
                runtime = load_render_modules()
            family = runtime.overrides._family_chain(row_style["fontfamily"])
        return dict(
            fontfamily=family,
            fontweight="bold" if row_style.get("bold", policy.get("bold")) else "normal",
            fontstyle="italic" if row_style.get("italic") else "normal",
            fontsize=row_style.get("fontsize", policy["fontsize"]) / render_scale,
        )

    class RadialText(Text):
        def _get_layout(self, renderer):
            bbox, lines, box = super()._get_layout(renderer)
            if len(lines) != 1 or self.get_va() != "center" or self.get_rotation_mode() != "anchor":
                return bbox, lines, box
            # Center the font's ascent/descent cell on the radius. Matplotlib's
            # default line box uses the ink height of a reference glyph pair.
            ascender, descender, units_per_em = _radial_font_metrics(
                self.get_fontproperties(), font_manager, mpl
            )
            em = renderer.points_to_pixels(self.get_fontsize())
            baseline = -(ascender + descender) * em / (2 * units_per_em)
            angle = math.radians(self.get_rotation())
            nx, ny = -math.sin(angle), math.cos(angle)
            line = lines[0]
            x, y = line[2] if len(line) == 3 else line[2:]
            distance = baseline - (nx * x + ny * y)
            dx, dy = distance * nx, distance * ny
            origin = (x + dx, y + dy)
            if len(line) == 3:
                (cx, cy), size = box
                box = ((cx + dx, cy + dy), size)
                lines = [(*line[:2], origin)]
            else:
                lines = [(*line[:2], *origin)]
            return bbox.translated(dx, dy), lines, box

    class SectorText(Text):
        def _get_layout(self, renderer):
            bbox, lines, box = super()._get_layout(renderer)
            alignment = self.get_verticalalignment()
            if (
                not self.line_box
                or self.get_rotation()
                or alignment not in ("top", "center", "bottom")
            ):
                return bbox, lines, box
            em = renderer.points_to_pixels(self.get_fontsize())
            ascent, descent, step = (v * em for v in self.line_box)
            height = ascent + descent + (len(lines) - 1) * step
            top = {"top": 0, "center": height / 2, "bottom": height}[alignment]
            bbox = type(bbox).from_bounds(bbox.x0, top - height, bbox.width, height)
            # Keep Matplotlib's horizontal glyph metrics and editable Text.
            # 3.11 groups each baseline pair; 3.10 stores x and y separately.
            if len(lines[0]) == 3:
                lines = [
                    (s, metrics, (xy[0], top - ascent - i * step))
                    for i, (s, metrics, xy) in enumerate(lines)
                ]
                box = ((bbox.x0, bbox.y0), (bbox.width, height))
            else:
                lines = [
                    (s, metrics, x, top - ascent - i * step)
                    for i, (s, metrics, x, _) in enumerate(lines)
                ]
                box = descent
            return bbox, lines, box

    ax.set_axis_off()
    transform = inscribed_circle(ax.bbox)
    spec = series["pie"]
    style = series.get("style", {})
    artists, labels = [], []
    centers = [None] * len(columns[series["y"]])
    intervals = len(spec.get("subcategories", []))
    hole = spec["radius"] * spec.get("hole_fraction", 0)
    gap = spec.get("ring_gap", 0)
    span = spec["radius"] - hole
    # The outer radius stays fixed as gaps grow. Scale per interval first so a
    # finite spacing still produces finite geometry at either end of its range.
    ring_width = (span / intervals) / (1 + gap + 1 / intervals) if intervals else span
    stride = ring_width * (1 + gap)
    mapped_wedges, contrast_labels = [], {}
    parent_colors = {}
    for i, (path, rows, a, b, fraction, ordinal) in enumerate(sectors(series, columns)):
        category = path[-1]
        depth = len(path) - 1
        inner = hole + depth * stride
        outer = inner + ring_width
        if mappable is None:
            if depth:
                parent = path[:-1]
                ink = _shade(parent_colors[parent], spec["sibling_lightness"][depth - 1] * ordinal)
            else:
                index = rows[0][0] if spec.get("color_by_row") else i
                ink = spec["colors"][index % len(spec["colors"])]
            if intervals:
                parent_colors[path] = ink
        else:
            mean = math.fsum(weight / len(rows) for _, weight in rows)
            ink = mappable.to_rgba(mean)
        wedge = Wedge(
            (0, 0),
            outer,
            min(a, b),
            max(a, b),
            width=ring_width if inner else None,
            transform=transform,
            # The axes rectangle locates the circle. Its rim and stroke can extend beyond it.
            clip_on=False,
            label=category,
            facecolor=ink,
            edgecolor=style.get("edgecolor", "none"),
            linewidth=style.get("linewidth", 0) / render_scale,
            visible=a != b,
        )
        wedge._tavotto_sector_rows = rows
        wedge._tavotto_sector_depth = len(path)
        if mappable is not None:
            mapped_wedges.append((wedge, mean, ink))
        ax.add_patch(wedge)
        artists.append(wedge)
        half = math.radians(abs(b - a) / 2)
        radius = 2 / 3 * (outer + inner * inner / (outer + inner)) if outer else 0
        radius *= math.sin(half) / half if half else 1
        angle = math.radians((a + b) / 2)
        point = (radius * math.cos(angle), radius * math.sin(angle))
        for row, _ in rows:
            centers[row] = point
        if policies := spec.get("ring_labels"):
            row = rows[0][0]
            policy = policies[len(path) - 1]
            if policy is None or (row_style := policy.get("rows", {}).get(str(row), {})) is None:
                continue
            caption = category
            if policy["content"] == "category_value":
                value = rows[0][1]
                number = f"{value:.{policy['decimals']}f}"
                caption += " | " + (number.rstrip("0").rstrip(".") if "." in number else number)
            radius = _label_radius(inner, outer, policy)
            rotation = (math.degrees(angle) + 90) % 180 - 90
            label = RadialText(
                radius * math.cos(angle),
                radius * math.sin(angle),
                row_style.get("text", caption),
                transform=transform,
                ha="center",
                va="center",
                rotation=round(rotation),
                rotation_mode="anchor",
                clip_on=False,
                **label_font(policy, row_style),
                color=row_style.get("color", contrast_color(wedge.get_facecolor())),
                visible=row_style.get("visible", fraction * 100 >= spec.get("min_label_percent", 0))
                and a != b,
                parse_math=False,
            )
            ax.add_artist(label)
            if "color" not in row_style:
                contrast_labels[wedge] = label
            label._tavotto_ring_level = len(path)
            label._tavotto_sector_label_row = row
            labels.append((label, wedge, None))
        if policy := spec.get("labels"):
            row = rows[0][0]
            row_style = policy.get("rows", {}).get(str(row), {})
            if row_style is None:
                continue
            x, y = math.cos(angle), math.sin(angle)
            if policy.get("content") == "category":
                caption = category
                distance = _label_radius(inner, outer, policy)
                ha = va = alignment = "center"
                ink_for = contrast_color
            else:
                share = f"{fraction * 100:.{policy['decimals']}f}"
                if "." in share:
                    share = share.rstrip("0").rstrip(".")
                caption = f"{category}\n{share}%"
                # Auto-aligned text uses the nearest of the eight compass points.
                octant = math.floor(angle / (math.pi / 4) + 0.5) % 8
                ha = ("left", "left", "center", "right", "right", "right", "center", "left")[octant]
                va = ("center", "bottom", "bottom", "bottom", "center", "top", "top", "top")[octant]
                alignment = "left"
                distance = policy["distance"] * spec["radius"]
                ink_for = _face_color
            label = SectorText(
                x * distance,
                y * distance,
                row_style.get("text", caption),
                transform=transform,
                ha=ha,
                va=va,
                multialignment=alignment,
                **label_font(policy, row_style),
                color=row_style.get("color", ink_for(wedge.get_facecolor())),
                parse_math=False,
                visible=row_style.get("visible", True) and a != b,
            )
            label.line_box = policy.get("line_box")
            label.set_clip_on(False)
            ax.add_artist(label)
            label._tavotto_sector_label_row = row
            labels.append((label, wedge, None if "color" in row_style else ink_for))
    if mappable is not None:

        def update_colors(scale):
            from matplotlib.colors import to_rgba

            for index, (wedge, mean, previous) in enumerate(mapped_wedges):
                ink = scale.to_rgba(mean)
                if ink == previous:
                    continue
                mapped_wedges[index] = wedge, mean, ink
                if wedge.get_facecolor() != previous:
                    continue
                wedge.set_facecolor(ink)
                label = contrast_labels.get(wedge)
                if label is not None and to_rgba(label.get_color()) == to_rgba(
                    contrast_color(previous)
                ):
                    label.set_color(contrast_color(ink))

        mappable.callbacks.connect("changed", update_colors)
    return artists, labels, (transform, centers)
