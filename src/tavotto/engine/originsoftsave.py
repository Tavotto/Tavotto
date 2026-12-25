"""Save an Origin copy even when some edits have no native representation.

The normal save writes every edit or raises. When it raises, the route uses this
module to find the changes that cannot be written, keeps the imported value for
them, and reports every difference between the preview and the reopened copy.
Nothing here writes bytes: each attempt runs the ordinary planner again.
"""

from __future__ import annotations

import copy
import time

from . import chartmodel

# One probe replays the page, so both bounds keep a bad page from stalling a save.
PROBE_LIMIT = 40
TIME_LIMIT_S = 90.0


def _same(left, right) -> bool:
    return left == right or chartmodel.digest_of(left) == chartmodel.digest_of(right)


def _values(patches) -> dict:
    return {(p["gid"], p["prop"]): p["value"] for p in patches or ()}


def changes(body: dict, embedded) -> list[tuple]:
    """What the displayed panel changed since import, data first.

    Each change is ``("data", target)`` or ``("style", gid, prop)``. A change of
    the worksheet shape is one item: half a row edit is never written.
    """
    before = embedded.model["dataset"]
    after = body["chart"]["model"]["dataset"]
    data = []
    if not _same(before, after):
        parts = []
        for section in ("columns", "grids"):
            old, new = before.get(section, {}), after.get(section, {})
            if old.keys() != new.keys() or any(
                len(old[key]) != len(new[key]) for key in old if not _same(old[key], new[key])
            ):
                parts = None
                break
            parts += [("data", (section, key)) for key in old if not _same(old[key], new[key])]
        data = parts if parts else [("data", None)]
    imported, shown = _values(embedded.overrides), _values(body.get("patches"))
    style = [
        ("style", *key)
        for key in dict.fromkeys((*shown, *imported))
        if key not in imported or key not in shown or not _same(imported[key], shown[key])
    ]
    return data + style


def without(body: dict, embedded, dropped) -> dict:
    """The same request with ``dropped`` changes back at their imported values."""
    if not dropped:
        return body
    imported = _values(embedded.overrides)
    styles = {(item[1], item[2]) for item in dropped if item[0] == "style"}
    patches = [p for p in body.get("patches", []) if (p["gid"], p["prop"]) not in styles]
    patches += [
        {"gid": gid, "prop": prop, "value": imported[gid, prop]}
        for gid, prop in imported
        if (gid, prop) in styles
    ]
    reduced = {**body, "patches": patches}
    data = [item[1] for item in dropped if item[0] == "data"]
    if data:
        model = dict(body["chart"]["model"])
        if None in data:
            dataset = embedded.model["dataset"]
        else:
            dataset = copy.copy(model["dataset"])
            for section, key in data:
                dataset[section] = {
                    **dataset[section],
                    key: embedded.model["dataset"][section][key],
                }
        model["dataset"] = dataset
        model["data_digest"] = chartmodel.digest_of(dataset)
        reduced["chart"] = {**body["chart"], "model": model}
    return reduced


class Isolation:
    """Keep the largest set of changes that ``attempt`` accepts, within a budget.

    ``attempt(dropped)`` returns ``(result, None)`` or ``(None, reason)``.
    """

    def __init__(self, items, attempt, *, limit=PROBE_LIMIT, seconds=TIME_LIMIT_S):
        self.items = list(items)
        self.attempt = attempt
        self.limit = limit
        self.deadline = time.monotonic() + seconds
        self.probes = 0
        self.exhausted = False
        self.reasons: dict = {}

    def _probe(self, kept):
        if self.probes >= self.limit or time.monotonic() >= self.deadline:
            self.exhausted = True
            return None, "time_limit"
        self.probes += 1
        return self.attempt([item for item in self.items if item not in kept])

    def run(self, hinted=()):
        """Return ``(accepted attempt or None, dropped items)``.

        ``hinted`` are changes the planner already named. They are left out first;
        when that is enough, a single probe settles the page.
        """
        nothing, why = self._probe(set())
        if nothing is None:
            self.reasons = dict.fromkeys(self.items, why)
            return None, self.items
        kept, best = set(), nothing

        def add(group):
            nonlocal best
            result, why = self._probe(kept | set(group))
            if result is not None:
                kept.update(group)
                best = result
            elif len(group) > 1 and not self.exhausted:
                half = len(group) // 2
                add(group[:half])
                add(group[half:])
                return
            if result is None:
                self.reasons.update(dict.fromkeys(group, why))

        suspects = [item for item in self.items if item in set(hinted)]
        rest = [item for item in self.items if item not in set(suspects)]
        if rest:
            add(rest)
        # A named change can be an alias that its neighbours make writable.
        for item in suspects:
            add([item])
        return best, [item for item in self.items if item not in kept]


def foreign(source: dict, panel: dict) -> bool:
    """Whether a column both sides hold has other values: another project's panel."""
    return any(
        not _same(values, panel[section][key])
        for section in ("columns", "grids")
        for key, values in source.get(section, {}).items()
        if key in panel.get(section, {})
    )


def _cells(before, after):
    """Indices and values of the cells that differ, for one column or grid."""
    wanted, actual = {}, {}
    for index in range(max(len(before), len(after))):
        left = before[index] if index < len(before) else None
        right = after[index] if index < len(after) else None
        if index >= len(before) or index >= len(after) or not _same(left, right):
            wanted[str(index)], actual[str(index)] = left, right
    return wanted, actual


def data_differences(wanted: dict, actual: dict) -> list[dict]:
    """Worksheet columns of ``actual`` that differ from the previewed ``wanted``."""
    found = []
    for section in ("columns", "grids"):
        old, new = wanted.get(section, {}), actual.get(section, {})
        for key in dict.fromkeys((*old, *new)):
            left, right = old.get(key), new.get(key)
            if left is not None and right is not None and _same(left, right):
                continue
            want, got = _cells(left or [], right or [])
            found.append(
                {"gid": key, "prop": "cells", "wanted": want, "actual": got, "kind": "data"}
            )
    return found


def _outline(geometry):
    # Paint order counts every drawn element: one unwritten tick mark renumbers
    # all later objects although none of them moved or restacked.
    if isinstance(geometry, dict):
        return {key: value for key, value in geometry.items() if key != "paint_order"}
    return geometry


def _objects(manifest: dict) -> dict:
    return {
        element["gid"]: (
            _outline(element.get("geometry")),
            {f["prop"]: f["value"] for f in element["editable"] if "value" in f},
        )
        for element in manifest["elements"]
    }


def object_differences(wanted: dict, actual: dict) -> list[dict]:
    """Every editable value or outline of the preview that the copy does not reproduce."""
    shown, saved = _objects(wanted), _objects(actual)
    found = []

    def add(gid, prop, want, got):
        found.append({"gid": gid, "prop": prop, "wanted": want, "actual": got, "kind": "style"})

    for gid in dict.fromkeys((*shown, *saved)):
        if gid not in saved:
            add(gid, "object", True, False)
            continue
        if gid not in shown:
            add(gid, "object", False, True)
            continue
        (shape, values), (other, others) = shown[gid], saved[gid]
        named = False
        for prop in dict.fromkeys((*values, *others)):
            if prop not in values or prop not in others or not _same(values[prop], others[prop]):
                add(gid, prop, values.get(prop), others.get(prop))
                named = True
        if not named and not _same(shape, other):
            add(gid, "geometry", shape, other)
    return found


def appearance() -> dict:
    """The page looks different although no single value does."""
    return {"gid": None, "prop": "appearance", "wanted": None, "actual": None, "kind": "style"}


def report(page, dropped, differences, *, patches=(), reasons=None):
    """One entry per value the copy does not hold as previewed, data first.

    ``differences`` come from reopening the copy and are authoritative. Dropped
    changes that no reopened value shows are still listed, so none goes missing.
    """
    reasons = reasons or {}
    entries = []
    listed = set()
    gone = {(item[1], item[2]) for item in dropped if item[0] == "style"}
    lost = [item[1] for item in dropped if item[0] == "data"]
    for entry in differences:
        key = entry["gid"], entry["prop"]
        listed.add(key)
        if entry["kind"] == "data":
            item = next(
                (
                    ("data", target)
                    for target in lost
                    if target is None or target[1] == entry["gid"]
                ),
                None,
            )
        else:
            item = ("style", *key) if key in gone else None
        why = reasons.get(item, "unsupported") if item else "mismatch"
        entries.append({**entry, "reason": why})
    asked = _values(patches)
    for gid, prop in sorted(gone - listed):
        entries.append(
            {
                "gid": gid,
                "prop": prop,
                "wanted": asked.get((gid, prop)),
                "actual": None,
                "kind": "style",
                "reason": reasons.get(("style", gid, prop), "unsupported"),
            }
        )
    for target in lost:
        gid = target[1] if target else None
        if not any(e["kind"] == "data" and (gid is None or e["gid"] == gid) for e in entries):
            entries.append(
                {
                    "gid": gid,
                    "prop": "cells",
                    "wanted": None,
                    "actual": None,
                    "kind": "data",
                    "reason": reasons.get(("data", target), "unsupported"),
                }
            )
    # The user's own refused changes read before the values that merely came out different.
    entries.sort(key=lambda entry: (entry["kind"] != "data", entry["reason"] == "mismatch"))
    return [{"page": page, **entry} for entry in entries]
