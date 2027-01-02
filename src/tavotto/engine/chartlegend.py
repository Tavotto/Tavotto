"""Reflow native Legend boxes from row/column minima and live text metrics."""

from __future__ import annotations

from itertools import accumulate

from matplotlib.lines import Line2D
from matplotlib.offsetbox import PackerBase
from matplotlib.patches import Rectangle
from matplotlib.transforms import Bbox

from .mixedtext import _flat_lines


def _label(box, spec, renderer):
    """Padded width, padded height, and the baseline offset in an assigned cell."""
    text = box._text
    if not text.get_text() or not text.get_visible():
        return 0, 0, lambda *_: (0, 0)
    unit = renderer.points_to_pixels(1)
    horizontal, vertical = spec.get("align", (0, 0.5))
    left, top, right, bottom = (p * unit for p in spec.get("padding", (0,) * 4))
    cap, descent = (p * unit * text.get_fontsize() for p in spec.get("metrics", (0.72, 0.24)))
    box.set_multilinebaseline(False)
    width = box.get_bbox(renderer).width
    _, lines, _ = text._get_layout(renderer)

    # 3.10 reports x and y separately. 3.11 returns them as a pair.
    def baseline(line):
        return line[3] if _flat_lines() else line[2][1]

    last = baseline(lines[-1])
    height = cap + baseline(lines[0]) - last

    def offset(x, y, w, h):
        return (
            x + left + horizontal * (w - left - right - width),
            y + bottom + vertical * (h - bottom - top - height) - last,
        )

    return width + left + right, height + descent + top + bottom, offset


def _key(box, w, h, fraction):
    """Keep the bound artist objects. Only adjust their geometry within the box."""
    box.width, box.height = w, h
    box.xdescent = box.ydescent = 0
    for artist in box.get_children():
        artist.set_clip_on(True)
        artist.set_clip_box(box.figure.bbox)
        if isinstance(artist, Rectangle):
            artist.set_bounds(0, 0, w, h)
        elif isinstance(artist, Line2D):
            ends = [0.5 - fraction / 2, 0.5 + fraction / 2]
            if artist.get_marker() not in (
                None,
                "",
                "None",
                "none",
                " ",
            ) and artist.get_markevery() == [1]:
                ends.insert(1, 0.5)
            if getattr(artist, "_tavotto_vertical_sample", False):
                artist.set_data([0.5 * w] * len(ends), [p * h for p in ends])
            else:
                artist.set_data([p * w for p in ends], [0.5 * h] * len(ends))


def _starts(values, gap):
    return list(accumulate((v + gap for v in values), initial=0))


class GridLegend(PackerBase):
    """An offset box sharing the legend's real title, text areas and sample boxes."""

    def __init__(self, leg, rows):
        self.leg = leg
        self.rows = rows
        self.heading = leg._legend_title_box
        children = [
            self.heading,
            *(key for key, _ in rows),
            *(area for _, area in rows),
        ]
        super().__init__(children=children)
        self.set_figure(leg.figure)
        leg.get_frame().set_clip_box(leg.figure.bbox)
        leg.get_frame().set_clip_on(True)
        leg.get_frame().set_joinstyle("round")
        self.set_offset(leg._findoffset)

    def draw(self, renderer):
        """Preserve the slot of each sample when all keys precede all labels."""
        labels = {key: box._text.get_gid() for key, box in self.rows}
        bounds, offsets = self._get_bbox_and_child_offsets(renderer)
        px, py = self.get_offset(bounds, renderer)
        for child, (dx, dy) in zip(self.get_visible_children(), offsets, strict=True):
            child.set_offset((px + dx, py + dy))
            if not (label := labels.get(child)):
                child.draw(renderer)
                continue
            renderer.open_group("legend_key", gid=f"{label}.key")
            try:
                child.draw(renderer)
            finally:
                renderer.close_group("legend_key")
        self.stale = False

    def _get_bbox_and_child_offsets(self, renderer):
        leg = self.leg
        grid, _, _ = leg._tavotto_grid
        unit = renderer.points_to_pixels(1)
        em = unit * leg._fontsize
        widths, heights = grid["widths"], grid["heights"]
        n = len(self.rows)
        # Keep the saved grid's empty columns. A partial set of keys can
        # leave a trailing track in an explicitly sized legend.
        cols = min(max(leg._ncols, 1), max(n, len(widths)))
        rows = max(1, (n + cols - 1) // cols)
        if cols == len(widths) and n == len(leg._tavotto_grid_entries):
            rows = len(heights)
        kw = [widths[min(i, len(widths) - 1)] * unit * leg.handlelength for i in range(cols)]
        kh = [heights[min(i, len(heights) - 1)] * unit for i in range(rows)]
        lw, lh = [0] * cols, [0] * rows
        label = grid.get("label", {})
        side = label.get("side", "right")
        across = side in ("left", "right")
        cells = []
        for i, (key, box) in enumerate(self.rows):
            r, c = divmod(i, cols) if grid["by_row"] else divmod(i, rows)[::-1]
            w, h, offset = _label(box, label, renderer)
            lw[c], lh[r] = max(lw[c], w), max(lh[r], h)
            cells.append((r, c, key, box, offset))
        pad = em * leg.handletextpad
        for i in range(cols):
            if not across:
                kw[i] = max(kw[i], lw[i])
        for i in range(rows):
            if across:
                kh[i] = max(kh[i], lh[i])
        dx, dy = grid["gap"]
        dx, dy = dx * unit + em * leg.columnspacing, dy * unit + em * leg.labelspacing
        xs = _starts([kw[i] + (lw[i] + pad if across else 0) for i in range(cols)], dx)
        ys = _starts([kh[i] + (0 if across else lh[i] + pad) for i in range(rows)], dy)
        w, h = xs[-1] - dx, ys[-1] - dy

        title = grid.get("title", {})
        tx, ty = title.get("align", (0, 0.5))
        at = title.get("side", "top")
        left, top, right, bottom = (p * unit + em * leg.borderpad for p in grid["padding"])
        tw, th, heading = _label(self.heading, title, renderer)
        if at in ("top", "bottom"):
            x, y = left + tx * max(0, tw - w), bottom + (th if at == "bottom" else 0)
            width, height = max(w, tw), th + h
            anchor = heading(left, bottom + (h if at == "top" else 0), width, th)
        else:
            x, y = left + (tw if at == "left" else 0), bottom + ty * max(0, th - h)
            width, height = tw + w, max(h, th)
            anchor = heading(left + (w if at == "right" else 0), bottom, tw, height)
        offsets = {self.heading: anchor}
        for index, (r, c, key, box, offset) in enumerate(cells):
            x0, y1 = x + xs[c], y + h - ys[r]
            _key(key, kw[c] / unit, kh[r] / unit, grid.get("sample_fraction", 0.8))
            slot = 0
            for sample in key.get_children():
                if getattr(sample, "_tavotto_swatch", False):
                    suffix = f"_{slot}" if slot else ""
                    sample.set_gid(f"{leg._tavotto_grid_id}.sample_{index}{suffix}")
                    slot += 1
            offsets[key] = (
                x0 + (lw[c] + pad if side == "left" else 0),
                y1 - kh[r] - (lh[r] + pad if side == "top" else 0),
            )
            offsets[box] = offset(
                x0 + (kw[c] + pad if side == "right" else 0),
                y1 - (kh[r] if across else lh[r]) - (kh[r] + pad if side == "bottom" else 0),
                lw[c] if across else kw[c],
                kh[r] if across else lh[r],
            )
        bounds = Bbox.from_bounds(0, 0, width + left + right, height + top + bottom)
        return bounds, [offsets[child] for child in self.get_visible_children()]

    def get_offset(self, bbox, renderer):
        """Align the live group inside the shared frame unless the user moved it."""
        x, y = super().get_offset(bbox, renderer)
        leg = self.leg
        grid, frame, peers = leg._tavotto_grid
        if leg._bbox_to_anchor is not leg._tavotto_grid_anchor or leg._loc != 2:
            return x, y
        shown = [p for p in peers if p is leg or p.get_visible()]
        sizes = [p._legend_box.get_bbox(renderer) if p is not leg else bbox for p in shown]
        index = shown.index(leg)
        unit = renderer.points_to_pixels(1)
        gap = grid["spacing"] * unit
        left, top, right, bottom = (p * unit for p in grid["box_padding"])
        ax, ay = grid["align"]
        if grid["direction"] == "horizontal":
            w = sum(b.width for b in sizes) + gap * (len(sizes) - 1)
            h = max(b.height for b in sizes)
            dx = sum(b.width + gap for b in sizes[:index])
            dy = (h - bbox.height) * (1 - ay)
        else:
            w = max(b.width for b in sizes)
            h = sum(b.height for b in sizes) + gap * (len(sizes) - 1)
            dx = (w - bbox.width) * ax
            dy = sum(b.height + gap for b in sizes[:index])
        px, py = grid["position"]
        jx, jy = grid["justify"]
        return (
            x + frame[0] * unit * px - (w + left + right) * jx + left + dx,
            y - frame[1] * unit * (1 - py) + (h + top + bottom) * (1 - jy) - top - dy,
        )
