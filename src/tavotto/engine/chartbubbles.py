"""Draw sized points and their representative values in physical page units."""

import math
import struct


def diameter_factor(weights, area, float32_unit=None, edgewidth=0):
    """A single inspector area scales all radii in proportion to the source column."""
    peak = max(weights)
    if not peak or not math.isfinite(area) or area <= 0:
        raise ValueError("A positive mean area requires nonzero bubble weights")
    rms = math.sqrt(math.fsum((w / peak) ** 2 for w in weights) / len(weights))
    factor = (math.sqrt(area) / rms) / peak
    if edgewidth:
        # Physical ink includes the centred outline. Only the inset centre-line
        # area is exposed by Matplotlib. Small symbols can reach zero.
        target = math.sqrt(area)
        low, high = 0.0, (target * math.sqrt(len(weights)) + edgewidth) / peak
        for _ in range(55):
            mid = (low + high) / 2
            if math.fsum((max(0.0, v * mid - edgewidth) / target) ** 2 for v in weights) < len(
                weights
            ):
                low = mid
            else:
                high = mid
        factor = high
    if float32_unit is None:
        return factor
    # The file stores a nominal symbol size, while the artist draws its physical
    # diameter. Apply that precision before drawing so reopening yields the same path.
    nominal = factor / float32_unit
    if not 0 < nominal <= 3.4028234663852886e38:
        raise ValueError("Bubble diameter lies outside its source precision")
    stored = struct.unpack("<f", struct.pack("<f", nominal))[0]
    if not stored:
        raise ValueError("Bubble diameter is below its source precision")
    return stored * float32_unit


def _category_codes(scale, columns):
    names = dict.fromkeys(columns[scale["column"]])
    return {name: 1 + i % len(scale["colors"]) for i, name in enumerate(names)}


def diameter_steps(area, step):
    """Use the same representable marker diameter in the inspector and the file."""
    if not math.isfinite(area) or area <= 0 or not math.isfinite(area**0.5 / step):
        raise ValueError("Invalid marker area")
    return max(1, round(math.sqrt(area) / step))


def point_values(scale, columns, coordinates):
    size, values, _ = _point_data(scale, columns, coordinates)
    return size, values


def _point_data(scale, columns, coordinates):
    if "density" in scale:
        import numpy as np

        from .chartdensity import at_levels, relative_density

        relative = relative_density(*coordinates)
        return np.ones(len(relative)), at_levels(relative, scale["levels"]), relative
    weights = columns[scale["size_column"]]
    values = columns[scale["column"]]
    if not scale.get("category_color"):
        return weights, values, None
    codes = _category_codes(scale, columns)
    return weights, [codes[name] for name in values], None


def diameters(weights, factor, edgewidth=0):
    import numpy as np

    return np.maximum(0.0, np.asarray(weights, dtype=float) * factor - edgewidth)


def draw(ax, coordinates, columns, scale, style, palette, norm, render_scale, page_transform):
    size, values, relative = _point_data(scale, columns, coordinates)
    factor = scale["diameter_factor"] / render_scale
    edgewidth = scale.get("edgewidth", 0) / render_scale
    diameter = diameters(size, factor, edgewidth)
    points = ax.scatter(
        *coordinates,
        s=diameter**2,
        c=values,
        cmap=palette,
        norm=norm,
        linewidths=edgewidth,
        edgecolors=scale.get("edgecolor", "none"),
        zorder=2,
        alpha=style.get("alpha", 1),
    )
    # A variable area is data. Record its unit so the common verifier can compare
    # the artist's actual areas with the bound column in both render profiles.
    points._tavotto_size_unit = render_scale
    if relative is not None:
        from .chartdensity import at_levels

        # The density is relative to the scale. Do not repeat the kernel
        # estimate or infer new values from already rounded colour bins.
        points._tavotto_set_levels = lambda levels: points.set_array(at_levels(relative, levels))
    if scale.get("category_color"):
        points._tavotto_category_labels = tuple(_category_codes(scale, columns).items())
    key = scale.get("size_key")
    resize_key = None
    if key and key["visible"]:
        if "range_count" in key:
            resize_key = concentric_key(ax, key, size, page_transform, render_scale)
        else:
            resize_key = draw_key(ax, points, key, values[0], page_transform, render_scale)
        if resize_key is not None:
            resize_key(factor)

    def set_area(value):
        if isinstance(value, (float, int)) and (step := scale.get("diameter_step")):
            new_factor = diameter_steps(value * render_scale**2, step) * step / render_scale
            points.set_sizes(diameters(size, new_factor) ** 2)
        elif isinstance(value, (float, int)):
            new_factor = (
                diameter_factor(
                    size,
                    value * render_scale**2,
                    scale.get("float32_diameter_unit"),
                    scale.get("edgewidth", 0),
                )
                / render_scale
            )
            points.set_sizes(diameters(size, new_factor, edgewidth) ** 2)
        else:
            # The common override handler restores the original per-point array on undo.
            new_factor = factor
            points.set_sizes(value)
        if resize_key is not None:
            resize_key(new_factor)

    points._tavotto_set_bound_area = set_area
    return points


def draw_key(ax, points, key, first_value, page_transform, render_scale):
    from tavotto.svgcoord import apply

    fig = ax.figure
    left, top, _, _ = key["rect"]
    left, top = apply(page_transform, left, top)
    w, h = fig.get_size_inches() * 72
    font = key["fontsize"] / render_scale
    labels = [
        ax.text(
            0,
            0,
            format(value, ".12g"),
            transform=fig.transFigure,
            va="baseline",
            ha="left",
            fontsize=font,
            fontfamily=key.get("fontfamily"),
            clip_on=False,
        )
        for value in key["values"]
    ]
    ink = points.to_rgba(first_value)
    handles = ax.scatter(
        [],
        [],
        color=[ink],
        linewidths=0,
        transform=fig.transFigure,
        clip_on=False,
    )

    def recolor(source):
        handles.set_facecolor([source.to_rgba(first_value)])

    points.callbacks.connect("changed", recolor)

    def resize(factor):
        diameters = [v * factor for v in key["values"]]
        maximum = max(diameters)
        cx = left + maximum / 2 + 1.23 * font
        label_x = cx + maximum / 2 + 0.37 * font
        cy = top + 1.8 * font
        positions = []
        for i, (label, diameter) in enumerate(zip(labels, diameters, strict=True)):
            if i:
                cy += max(1.35 * font, (diameters[i - 1] + diameter) / 2 + 0.965 * font)
            positions.append((cx / w, 1 - cy / h))
            label.set_position((label_x / w, 1 - (cy + 0.35 * font) / h))
        handles.set_offsets(positions)
        handles.set_sizes([d * d for d in diameters])

    return resize


def automatic_key_values(weights, count):
    """Evenly spaced guide labels over the nonzero diameter range."""
    lo = min((w for w in weights if w > 0), default=0)
    if not lo:
        return []
    hi = max(weights)
    if lo == hi:
        lo, hi = lo * 0.9, hi * 1.1
    return [lo + (hi - lo) * (i / (count - 1)) for i in range(count)]


def concentric_key(ax, key, weights, transform, render_scale):
    from matplotlib.collections import LineCollection

    from tavotto.svgcoord import apply

    fig = ax.figure
    w, h = fig.get_size_inches() * 72
    left, top = apply(transform, *key["rect"][:2])
    font = key["fontsize"] / render_scale
    vals = automatic_key_values(weights, key["range_count"])
    if not vals:
        return None
    texts = [
        ax.text(
            0,
            0,
            f"{v:.1f}",
            fontsize=font,
            fontfamily=key.get("fontfamily"),
            va="center",
            transform=fig.transFigure,
            clip_on=False,
        )
        for v in vals
    ]
    marks = ax.scatter(
        [],
        [],
        facecolors="none",
        edgecolors="black",
        linewidths=0.5 / render_scale,
        transform=fig.transFigure,
        clip_on=False,
    )
    leaders = LineCollection(
        [], colors="black", linewidths=0.5 / render_scale, transform=fig.transFigure, clip_on=False
    )
    ax.add_collection(leaders, autolim=False)

    def resize(factor):
        # Concentric circles share a lower tangent. Increase label spacing when
        # the range of diameters exceeds the height of the text rows.
        ds = [max(0, v * factor - 0.5 / render_scale) for v in vals]
        largest = ds[-1]
        cx = left + largest / 2 + 1.23 * font
        stepped = key.get("stepped_leader")
        label_x = cx + (2.527 if stepped else 2.47) * font
        pitch = max(1.13 * font, (largest - ds[0]) / max(1, len(ds) - 1))
        first_y = top + (1.855 if stepped else 2.15) * font
        # 圆的公共底边在最下一行标签之下。
        base = first_y + (len(ds) - 1) * pitch + (1.07 if stepped else 0.70) * font
        positions = []
        segments = []
        for i, (artist, diameter) in enumerate(zip(texts, ds, strict=True)):
            y = first_y + (len(ds) - 1 - i) * pitch
            artist.set_position((label_x / w, 1 - y / h))
            positions.append((cx / w, 1 - (base - diameter / 2) / h))
            top_of_circle = (cx / w, 1 - (base - diameter) / h)
            if stepped:
                # 引线是横、斜、横三段：从圆顶水平引出，末段水平接到文字前。
                segments.append(
                    [
                        top_of_circle,
                        ((cx + 0.63 * font) / w, 1 - (base - diameter) / h),
                        ((label_x - 0.636 * font) / w, 1 - y / h),
                        (label_x / w, 1 - y / h),
                    ]
                )
            else:
                segments.append(
                    [
                        top_of_circle,
                        ((label_x - 0.4 * font) / w, 1 - y / h),
                        ((label_x - 0.2 * font) / w, 1 - y / h),
                    ]
                )
        marks.set_offsets(positions)
        marks.set_sizes([d * d for d in ds])
        leaders.set_segments(segments)

    return resize
