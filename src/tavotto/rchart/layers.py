"""A layer owns its series, its share of the drawing and its write-back calls."""

from __future__ import annotations

import copy
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from . import (
    Refusal,
    _diff,
    _interleaved,
    _need,
    axes,
    bands,
    bars,
    distributions,
    labels,
    lines,
    rangegroups,
    ranges,
    spans,
    svg,
    text,
)

_GEOMETRIES = {
    "bars": bars,
    "lines": lines,
    "paths": lines,
    "segments": lines,
    "bands": bands,
    "rectangles": bars,
    "panel_spans": spans,
    "steps": lines,
    "points": lines,
    "ranges": ranges,
    "labels": labels,
    "grouped_ranges": rangegroups,
    "distributions": distributions,
}


class Facts(dict):
    def __missing__(self, key):
        # Read-only compatibility for the original cache test. Product code must
        # use layers[] even for one layer. This alias is never stored or serialized.
        layers = self.get("layers", ())
        if key == "bars" and len(layers) == 1 and layers[0]["geometry"] == "bars":
            return copy.deepcopy(layers[0]["data"])
        raise KeyError(key)


@dataclass(frozen=True)
class Series:
    id: str
    gid: str


@dataclass(frozen=True)
class Layer:
    index: int
    kind: str
    axes: dict
    scale: dict
    rows: list
    data: object
    series: list[Series]

    @property
    def geometry(self):
        return _GEOMETRIES[self.kind]

    def row_order(self) -> dict:
        # The retained worksheet rows decide object identity. Neither a
        # style edit nor today's visible overlap can change their numbering.
        if len(self.series) < 2 or not _interleaved(self.rows):
            return {}
        order = {s.id: dict(group=self.series[0].id, rows=[]) for s in self.series}
        for i, row in enumerate(self.rows):
            order[self.series[row["level"] - 1].id]["rows"].append(i)
        return order


def read(facts: dict) -> list[Layer]:
    """Number model ids by layer, but object ids by the renderer's artist lists."""
    layers = []
    offsets = Counter()
    raw = facts["layers"]
    _need(raw and all(type(item.get("index")) is int for item in raw), "r_layer_count")
    for i, item in enumerate(sorted(raw, key=lambda item: item["index"]), 1):
        _need(item["index"] == i, "r_layer_count")
        kind = item["geometry"]
        _need(kind in _GEOMETRIES, code="r_geometry_unrecognised")
        geometry = _GEOMETRIES[kind]
        data = geometry.read(item)
        objects = geometry.objects(item)
        prefix = "" if i == 1 else f"l{i}_"
        # Some layers own more than one artist family, e.g. a box and its centre line.
        series = []
        for family, stem, count in objects if isinstance(objects, list) else [objects]:
            for _ in range(count):
                series.append(
                    Series(f"{prefix}g{len(series) + 1}", f"axes_0.{stem}_{offsets[family]}")
                )
                offsets[family] += 1
        layers.append(Layer(i, kind, facts["axes"], item["scale"], item["data"], data, series))
    return layers


def _columns(layers: list[Layer]) -> dict:
    """One declaration for both the model and the exact data check on save."""
    return {
        name: (values, layer, series)
        for layer in layers
        for series, name, values in layer.geometry.data_records(layer)
    }


def build(layers: list[Layer], marks: dict, names: dict, put) -> dict:
    columns = {k: values for k, (values, _, _) in _columns(layers).items()}
    sections = dict(series=[], dataset={"columns": columns}, column_metadata={})
    for layer in layers:
        layer.geometry.build(layer, sections, marks, names, put)
        if len(layers) > 1 or layer.kind == "bands":
            # Equal zorder makes the renderer follow insertion order even when
            # two geometries have different defaults (a line, then a bar).
            for series in layer.series:
                put(series.gid, zorder=2)
    return sections


def features(layers, facts=None):
    """Only admit data paint declared by one of this figure's geometries."""
    readers = {r for layer in layers for r in layer.geometry.readers()}
    tags = set()
    if svg.polyline in readers:
        tags.update(("polyline", "line"))
    if svg.circle in readers:
        tags.add("circle")
    if svg.polygon in readers:
        tags.add("polygon")
    options = {"data_shapes": tags} if tags else {}
    if any(getattr(layer.geometry, "translucent", lambda _: False)(layer) for layer in layers):
        options["translucent"] = True
    if facts:
        boxes, slots = [], set()
        for layer in layers:
            if layer.kind == "distributions":
                bodies, keys = distributions.dashed_boxes(layer, facts)
                boxes.extend(bodies)
                slots.update(keys)
        if boxes or slots:
            options.update(dashed_boxes=boxes, dashed_slots=slots)
    return options


def _primitives(plan, source, left, panel, background, gids=(), facts=None, symbol_gids=()):
    readers = dict.fromkeys(reader for kind, _, _ in plan for reader in _GEOMETRIES[kind].readers())
    scaffold = axes.scaffold(facts) if facts and svg.polyline in readers else ()
    frame = facts["border"] if facts else None
    return svg.primitives(
        source, left, panel, background, readers, gids, frame, scaffold, symbol_gids
    )


def measure(layers: list[Layer], source: str, left: float, facts: dict) -> dict:
    panel, background = facts["cells"]["panel"], facts["background"]
    plan = [(layer.kind, layer.series, layer.geometry.measure(layer, panel)) for layer in layers]
    return dict(
        layer_plan=plan,
        panel_fill=background,
        source_primitives=_primitives(plan, source, left, panel, background, facts=facts),
    )


def verify(found: dict, drawing: str, left: float) -> list[dict]:
    """Consume each node once, in layer order, including coincident or hidden shapes."""
    plan, source = found["layer_plan"], found["source_primitives"]
    series = [s for _, group, _ in plan for s in group]
    counts = Counter(p.owner for _, _, expected in plan for p in expected)
    ordered = [s.gid for s in series for _ in range(counts[s.gid])]
    model = found["series"]
    if [s["id"] for s in model] != [s.id for s in series]:
        return [_diff("layer_order")]
    batches = {s.gid: m["row_order"]["group"] for s, m in zip(series, model) if "row_order" in m}
    # A bar series can lose its contiguous SVG wrapper. Each of its patches
    # still has a distinct GID and owns exactly one measured worksheet row.
    bar_rows = {
        f"{s.gid}.bar_{i}": (s.gid, rank)
        for s, m in zip(series, model)
        if m["kind"] == "bar" and "row_order" in m
        for i, rank in enumerate(m["row_order"]["rows"])
    }
    symbols = {s.gid for s, m in zip(series, model) if m["kind"] == "scatter" and s.gid in batches}
    drawn = _primitives(
        plan,
        drawing,
        left,
        found["panel"],
        found["panel_fill"],
        {s.gid for s in series} | bar_rows.keys(),
        symbol_gids=symbols,
    )
    if len(drawn) != len(ordered):
        # Per-geometry comparisons would now report changes against the wrong series.
        return [_diff("layer_order")]
    wrong, start, offset = [], 0, 0
    for kind, group, expected in plan:
        end = start + len(expected)
        shown = sum(p.owner is not None for p in expected)
        stop = offset + shown
        # A complete layer may follow its series order or R's row order.
        # Count measured marks, including both strokes of a cross.
        interleaved = any(s.gid in batches for s in group)
        if interleaved and (
            kind not in ("points", "bars") or any(batches.get(s.gid) != group[0].id for s in group)
        ):
            return [_diff("layer_order")]
        observed = drawn[offset:stop]
        if interleaved and kind == "bars":
            if any(p.owner not in bar_rows for p in observed):
                return [_diff("layer_order")]
            rows = [bar_rows[p.owner] for p in observed]
            if sorted(rank for _, rank in rows) != list(range(len(expected))) or any(
                expected[rank].owner != owner or not expected[rank].matches(p)
                for (owner, rank), p in zip(rows, observed)
            ):
                return [_diff("bars")]
            observed = [replace(p, owner=owner) for p, (owner, _) in zip(observed, rows)]
        owners = [p.owner for p in observed]
        if owners != ordered[offset:stop] and not (
            interleaved and owners == [p.owner for p in expected]
        ):
            return [_diff("layer_order")]
        actual = source[start:end]
        # svglite emits the empty outlines of an unedged ribbon. Require the
        # exact number, vertices and absence of ink before consuming them.
        if (
            len(actual) != len(expected)
            or len(drawn) < stop
            or any(
                p.owner is None and (kind != "bands" or p.style not in (("NONE",), ("NONE", None)))
                for p in expected
            )
            or not all(a.matches(b) for a, b in zip(expected, actual))
        ):
            wrong.append(_diff(kind))
        else:
            # Bind each R mark to its series before the geometry reorders it for comparison.
            claimed = [
                replace(a, owner=e.owner) for a, e in zip(actual, expected) if e.owner is not None
            ]
            wrong.extend(_GEOMETRIES[kind].verify(claimed, observed))
        start, offset = end, stop
    if len(source) > start or len(drawn) > offset:
        wrong.append(_diff("unclaimed_marks"))
    return wrong


def data_records(layers: list[Layer], document: dict) -> list[dict]:
    """Every change counts, including columns added to or removed from an old document."""
    source = document["source"]
    original = _columns(layers)
    columns = document["chart"]["model"]["dataset"]["columns"]
    records = []
    for name in dict.fromkeys([*original, *columns]):
        was, layer, series = original.get(name, (None, None, None))
        now = columns.get(name)
        if was == now:
            continue
        record = dict(
            source={"path": source["path"], "sha256": source["sha256"]},
            object=f"series:{series.id}" if series else f"column:{name}",
            prop="data",
            before=was,
            after=now,
            locators=[dict(column=name)],
            affected=[series.gid] if series else [],
            writable=False,
            reason="r_data_write_unsupported",
        )
        if layer and len(layers) > 1:
            record.update(layer=layer.index, geometry=layer.kind)
        records.append(record)
    return records


def plan(layers: list[Layer], record: dict, given: set) -> None:
    gid = record["object"]
    for layer in layers:
        if at := layer.geometry.OBJECT.fullmatch(gid):
            for level, series in enumerate(layer.series, 1):
                if gid == series.gid or gid.startswith(series.gid + "."):
                    if len(layers) > 1 or layer.kind != "bars" or record.get("scoped"):
                        record.update(layer=layer.index, geometry=layer.kind)
                    layer.geometry.plan(layer, level, record, at, given)
                    return
    record["reason"] = "r_write_only_bar_colours"


def calls(name: str, record: dict) -> list[str]:
    geometry = _GEOMETRIES[record.get("geometry", "bars")]
    if at := geometry.OBJECT.fullmatch(record["object"]):
        return geometry.calls(name, record, at)
    raise Refusal("r_write_only_bar_colours")


def write(folder: Path, name: str, records: list[dict]) -> list[str]:
    """Only include helpers for edited geometries. Keep the old single-bar block intact."""
    scoped = any(r.get("scoped") or "layer" in r for r in records)
    target = ".plot" if scoped else name
    helpers, edits = {}, []
    for record in records:
        if text.TITLE.fullmatch(record["object"]) and "geometry" not in record:
            edits.append(text.call(target, record))
        else:
            if scoped:
                helpers["r_layer_helpers.R"] = None
                if record["prop"] == "visible" and record["geometry"] in (
                    "segments",
                    "labels",
                    "distributions",
                ):
                    helpers["r_layer_visibility.R"] = None
                helpers[_GEOMETRIES[record["geometry"]].helper()] = None
            edits.extend(calls(target, record))
    if not scoped:
        helpers["r_chart_helpers.R"] = None
    block = []
    for path in helpers:
        block.extend((folder / path).read_text(encoding="utf-8").rstrip("\n").split("\n"))
    block.extend(edits)
    if scoped:
        return [f"{name} <- base::local({{", f".plot <- {name}", *block, ".plot", "})"]
    return block
