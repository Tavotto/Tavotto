"""Route the R adapter's drawing and write-back operations through the same geometries."""

from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType

from . import Refusal, _need, bars

# The existing flat r.json identifies its single layer by a geometry field.
# Each handler reads its own data and owns the object ids it can write back.
_GEOMETRIES = {"bars": bars}


@dataclass(frozen=True)
class Layer:
    field: str
    geometry: ModuleType
    data: object


def _fields(payload: dict, prefix: str = "") -> list[str]:
    # Keep input order. The draft stores measurements under source_<field>.
    # They never enter the saved chart model.
    names = {prefix + field: field for field in _GEOMETRIES}
    fields = [names[key] for key in payload if key in names]
    _need(fields, "r_not_bar")
    return fields


def read(facts: dict) -> list[Layer]:
    layers = []
    for field in _fields(facts):
        geometry = _GEOMETRIES[field]
        layers.append(Layer(field, geometry, geometry.read(facts)))
    return layers


def measure(layers: list[Layer], source: str, left: float, panel: dict) -> dict:
    return {
        f"source_{layer.field}": layer.geometry.measure(layer.data, source, left, panel)
        for layer in layers
    }


def build(layers: list[Layer], marks: dict, names: list, put) -> dict:
    sections = dict(series=[], dataset={"columns": {}}, column_metadata={})
    for layer in layers:
        layer.geometry.build(layer.data, sections, marks, names, put)
    return sections


def verify(found: dict, svg: str, left: float) -> list[dict]:
    wrong = []
    for field in _fields(found, "source_"):
        measured = found[f"source_{field}"]
        wrong.extend(_GEOMETRIES[field].verify(measured, svg, left, found["panel"]))
    return wrong


def data_records(layers: list[Layer], document: dict) -> list[dict]:
    records = []
    for layer in layers:
        records.extend(layer.geometry.data_records(layer.data, document))
    return records


def plan(layers: list[Layer], record: dict, given: set) -> None:
    for layer in layers:
        if at := layer.geometry.OBJECT.fullmatch(record["object"]):
            layer.geometry.plan(layer.data, record, at, given)
            return
    record["reason"] = "r_write_only_bar_colours"


def calls(name: str, record: dict) -> list[str]:
    # The plan has already located each object. Use the same object ids to
    # generate calls without running R again or changing the saved records.
    for geometry in _GEOMETRIES.values():
        if at := geometry.OBJECT.fullmatch(record["object"]):
            return geometry.calls(name, record, at)
    raise Refusal("r_write_only_bar_colours")
