"""Save an Origin copy even when some edits have no native representation.

The normal save writes every edit or raises. When it raises, the route uses this
module to find the changes that cannot be written, keeps the imported value for
them, and reports every difference between the preview and the reopened copy.
Nothing here writes bytes: each attempt runs the ordinary planner again.
"""

from __future__ import annotations

import copy
import re
import time
import xml.etree.ElementTree as ET

from . import chartmodel, origintext

# One probe replays the page, so both bounds keep a bad page from stalling a save.
# Both grow with the number of changes: naming the unwritable ones among many
# takes about two probes each.
PROBE_LIMIT = 40
TIME_LIMIT_S = 90.0
PROBES_PER_CHANGE = 2
SECONDS_PER_CHANGE = 2.0


def _same(left, right) -> bool:
    return left == right or chartmodel.digest_of(left) == chartmodel.digest_of(right)


def _values(patches) -> dict:
    return {(p["gid"], p["prop"]): p["value"] for p in patches or ()}


# Keys that only follow other content.
DERIVED_KEYS = ("dataset", "data_digest", "scene_digest")
# Settings kept inside a series that are edited one field at a time.
SERIES_GROUPS = ("pie", "event_span")
_ABSENT = object()
# A key missing from the panel is a change only where the interface removes it.
REMOVABLE = ("sweep_angle", "hole_fraction", "ring_gap", "column_metadata")


def _by_id(items):
    """``items`` keyed by id, or ``None`` when that does not name each one."""
    if not isinstance(items, list) or not all(isinstance(i, dict) and "id" in i for i in items):
        return None
    keyed = {item["id"]: item for item in items}
    return keyed if len(keyed) == len(items) else None


def _paths(before, after, at=()):
    """Paths of the settings that differ: one per value the user could have set."""
    if before is not _ABSENT and after is not _ABSENT and _same(before, after):
        return
    old, new = _by_id(before), _by_id(after)
    if old is not None and new is not None and list(old) == list(new):
        for key in old:
            yield from _paths(old[key], new[key], (*at, key))
        return
    # The chart, one of its axes, series or legends, a group of series
    # settings and the column headers are containers; anything else is one value.
    nested = (
        len(at) == 0
        or (len(at) == 2 and at[0] in ("axes", "series", "texts", "column_metadata"))
        or (len(at) == 3 and at[0] == "series" and at[2] in SERIES_GROUPS)
        or (len(at) == 1 and at[0] in ("binding", "column_metadata"))
        or (len(at) == 3 and at[:2] == ("binding", "legend"))
    )
    if nested and isinstance(before, dict) and isinstance(after, dict):
        for key in dict.fromkeys((*before, *after)):
            if key not in DERIVED_KEYS:
                yield from _paths(before.get(key, _ABSENT), after.get(key, _ABSENT), (*at, key))
        return
    yield at


def _at(tree, path):
    for key in path:
        if isinstance(tree, list):
            tree = (_by_id(tree) or {}).get(key, _ABSENT)
        elif isinstance(tree, dict):
            tree = tree.get(key, _ABSENT)
        else:
            return _ABSENT
    return tree


def _set(tree, path, value):
    """A copy of ``tree`` holding ``value`` at ``path``; other branches are shared."""
    key, rest = path[0], path[1:]
    if isinstance(tree, list):
        return (
            [_set(item, rest, value) if item["id"] == key else item for item in tree]
            if rest
            else [value if item["id"] == key else item for item in tree]
        )
    tree = dict(tree or {})
    if rest:
        tree[key] = _set(tree.get(key), rest, value)
    elif value is _ABSENT:
        tree.pop(key, None)
    else:
        tree[key] = value
    return tree


def _chart_tree(chart: dict) -> dict:
    return {**chart["model"], "binding": chart.get("binding", {})}


def setting_changes(body: dict, embedded, native=None) -> list[tuple]:
    """``("setting", path)`` for every chart setting the panel holds differently.

    ``native()`` reads the source as today's reader does. A value it shares with
    the panel was added by replaying an older panel, not chosen by the user.
    """
    shown = _chart_tree(body["chart"])
    paths = [
        path
        for path in _paths(
            _chart_tree({"model": embedded.model, "binding": embedded.binding}), shown
        )
        if _at(shown, path) is not _ABSENT or path[-1] in REMOVABLE or path[0] in REMOVABLE
    ]
    if paths and native is not None and (read := native()) is not None:
        today = _chart_tree(read)
        paths = [
            path
            for path in paths
            if (value := _at(shown, path)) is _ABSENT
            or (other := _at(today, path)) is _ABSENT
            or not _same(value, other)
        ]
    return [("setting", path) for path in paths]


def _frame_resets(imported, shown) -> set:
    """Legend paints set to their defaults only because the box is switched off.

    A free legend has no switch of its own, so its preview replaces the dormant
    paints before the box goes. They are part of that switch, never a change of
    their own: written without it they would recolour a box the user kept.
    """
    resets = set()
    for (gid, prop), value in shown.items():
        default = origintext.LEGEND_FRAME_DEFAULTS.get(prop)
        if default is None or not gid.endswith(".legend"):
            continue
        switched = imported.get((gid, "frameon")) is True and shown.get((gid, "frameon")) is False
        if switched and str(value).upper() == str(default).upper():
            resets.add((gid, prop))
    return resets


def changes(body: dict, embedded, native=None) -> list[tuple]:
    """What the displayed panel changed since import, data first.

    Each change is ``("data", target)``, ``("style", gid, prop)`` or
    ``("setting", path)``. A change of the worksheet shape is one item: half a
    row edit is never written.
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
    resets = _frame_resets(imported, shown)
    style = [
        ("style", *key)
        for key in dict.fromkeys((*shown, *imported))
        if key not in resets
        and (key not in imported or key not in shown or not _same(imported[key], shown[key]))
    ]
    return data + setting_changes(body, embedded, native) + style


def without(body: dict, embedded, dropped) -> dict:
    """The same request with ``dropped`` changes back at their imported values."""
    if not dropped:
        return body
    imported = _values(embedded.overrides)
    styles = {(item[1], item[2]) for item in dropped if item[0] == "style"}
    # A switch that stays unwritten takes its default paints back with it.
    for gid, prop in _frame_resets(imported, _values(body.get("patches"))):
        if (gid, "frameon") in styles:
            styles.add((gid, prop))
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
    settings = [item[1] for item in dropped if item[0] == "setting"]
    if settings:
        chart = reduced["chart"]
        tree = _chart_tree(chart)
        imported_tree = _chart_tree({"model": embedded.model, "binding": embedded.binding})
        for path in settings:
            tree = _set(tree, path, _at(imported_tree, path))
        binding = tree.pop("binding")
        reduced["chart"] = {**chart, "model": tree, "binding": binding}
    return reduced


class UnseenMismatch(ValueError):
    """The copy replays differently in a way no picture shows: never written."""


class FixedHeight(ValueError):
    """Titles whose height the project cannot store; ``positions`` is what it can."""

    def __init__(self, positions):
        super().__init__("Origin keeps the height of these titles")
        self.positions = positions


class Isolation:
    """Keep the largest set of changes that ``attempt`` accepts, within a budget.

    ``attempt(dropped)`` returns ``(result, None)`` or ``(None, reason)``.
    """

    def __init__(self, items, attempt, *, limit=None, seconds=None):
        self.items = list(items)
        self.attempt = attempt
        if limit is None:
            limit = max(PROBE_LIMIT, PROBES_PER_CHANGE * len(self.items) + 8)
        if seconds is None:
            seconds = TIME_LIMIT_S + SECONDS_PER_CHANGE * len(self.items)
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

        ``hinted`` are changes the planner already named; a list that ``attempt``
        extends tells which changes each probe named. Named changes are left out
        together and retried in one probe, so a page the planner refuses item by
        item costs a few probes rather than one or two for every change.
        """
        # Leaving everything out can fail while one change succeeds: an older panel
        # may need that change before its page can be written at all.
        best, why = self._probe(set())
        kept = set()
        suspects = set(hinted)

        def probe(group):
            """Keep ``group`` if it writes; otherwise return the members it named."""
            nonlocal best
            seen = len(hinted)
            result, why = self._probe(kept | set(group))
            if result is None:
                return why, set(hinted[seen:]) & set(group)
            kept.update(group)
            best = result
            return None, set()

        def add(group):
            why, named = probe(group)
            if why is None:
                return
            if len(group) == 1 or self.exhausted:
                self.reasons.update(dict.fromkeys(group, why))
            elif named:
                suspects.update(named)
                if others := [item for item in group if item not in named]:
                    add(others)
            else:
                halve(group)

        def halve(group):
            half = len(group) // 2
            add(group[:half])
            add(group[half:])

        if rest := [item for item in self.items if item not in suspects]:
            add(rest)
        # A named change can be an alias that its neighbours make writable, so all
        # of them are tried once more together. One still named among all of its
        # neighbours has no form in the file.
        waiting = [item for item in self.items if item in suspects]
        while waiting:
            why, named = probe(waiting)
            if why is None:
                break
            if not named or self.exhausted:
                if len(waiting) > 1 and not self.exhausted:
                    halve(waiting)
                else:
                    self.reasons.update(dict.fromkeys(waiting, why))
                break
            self.reasons.update(dict.fromkeys(named, why))
            waiting = [item for item in waiting if item not in named]
        # Two changes of one object can be refused only as a pair, such as a named
        # legend corner and an anchor for it: each still gets its own attempt.
        dropped = [item for item in self.items if item in suspects and item not in kept]
        for item in dropped:
            if not self.exhausted and any(o != item and o[:-1] == item[:-1] for o in dropped):
                probe([item])
        return best, [item for item in self.items if item not in kept]


def foreign(source: dict, panel: dict) -> bool:
    """Whether a column both sides hold has other values: another project's panel."""
    return any(
        not _same(values, panel[section][key])
        for section in ("columns", "grids")
        for key, values in source.get(section, {}).items()
        if key in panel.get(section, {})
    )


def _leaves(value, at=()):
    """(path, cell) of a column (a list) or a grid (axes and rows of values)."""
    if isinstance(value, dict | list):
        pairs = value.items() if isinstance(value, dict) else enumerate(value)
        for key, item in pairs:
            yield from _leaves(item, (*at, str(key)))
    else:
        yield ".".join(at), value


def _cells(before, after):
    """Positions and values of the cells that differ, for one column or grid."""
    old, new = dict(_leaves(before)), dict(_leaves(after))
    wanted, actual = {}, {}
    for key in dict.fromkeys((*old, *new)):
        if key not in old or key not in new or not _same(old[key], new[key]):
            wanted[key], actual[key] = old.get(key), new.get(key)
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


def caption_differences(shown: dict, imported: dict, actual: dict) -> list[dict]:
    """Column captions the panel changed that the copy does not hold. They draw nothing."""
    return [
        {
            "gid": key,
            "prop": "label",
            "wanted": shown.get(key),
            "actual": actual.get(key),
            "kind": "data",
        }
        for key in dict.fromkeys((*shown, *imported))
        if not _same(shown.get(key), imported.get(key))
        and not _same(shown.get(key), actual.get(key))
    ]


def _outline(geometry):
    # Paint order counts every drawn element: one unwritten tick mark renumbers
    # all later objects although none of them moved or restacked.
    if isinstance(geometry, dict):
        return {key: value for key, value in geometry.items() if key != "paint_order"}
    return geometry


def _objects(manifest: dict, compared) -> dict:
    """``compared(gid, values)`` is the source's rule for which values count as equal."""
    return {
        element["gid"]: (
            _outline(element.get("geometry")),
            compared(
                element["gid"], {f["prop"]: f["value"] for f in element["editable"] if "value" in f}
            ),
        )
        for element in manifest["elements"]
    }


def vanished(wanted: dict, actual: dict, items) -> set:
    """Changed objects that the reopened copy no longer draws at all."""
    lost = {e["gid"] for e in wanted["elements"]} - {e["gid"] for e in actual["elements"]}
    return {item[1] for item in items if item[0] == "style" and item[2] != "visible"} & lost


def object_differences(wanted: dict, actual: dict, compared) -> list[dict]:
    """Every editable value or outline of the preview that the copy does not reproduce."""
    shown, saved = _objects(wanted, compared), _objects(actual, compared)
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


def _facts(reading, compared) -> dict:
    """Everything one ``(manifest, dataset, captions)`` reading holds, value by value."""
    manifest, dataset, captions = reading
    facts = {}
    for gid, (shape, values) in _objects(manifest, compared).items():
        facts["object", gid] = True
        facts["shape", gid] = shape
        facts.update({("value", gid, prop): value for prop, value in values.items()})
    for section in ("columns", "grids"):
        for key, cells in dataset.get(section, {}).items():
            facts.update({("data", section, key, at): cell for at, cell in _leaves(cells)})
    facts.update({("caption", key): value for key, value in captions.items()})
    return facts


def written_wrongly(saved, allowed, compared) -> list[tuple]:
    """What a reopened copy holds that none of the ``allowed`` readings does.

    The allowed readings are the previews and the untouched original: a copy may
    miss a change, never turn anything into a third value.
    """
    saved = _facts(saved, compared)
    allowed = [_facts(reading, compared) for reading in allowed]
    absent = object()
    wrong = []
    for key in dict.fromkeys((*saved, *(key for facts in allowed for key in facts))):
        value = saved.get(key, absent)
        if not any(
            value is other or (value is not absent and other is not absent and _same(value, other))
            for other in (facts.get(key, absent) for facts in allowed)
        ):
            wrong.append(key)
    return wrong


_OPACITY = re.compile(r"(opacity: )([0-9]*\.?[0-9]+)")


def stored_opacity(svg: str | bytes) -> bytes:
    """``svg`` with each opacity at the nearest of the 256 levels a project stores.

    A preview at 50% and its saved copy at 128/255 are the same ink.
    """

    def level(match):
        return f"{match[1]}{chartmodel.opacity_level(float(match[2]), 255) / 255:.6f}"

    text = svg.decode("utf-8") if isinstance(svg, bytes) else svg
    return _OPACITY.sub(level, text).encode("utf-8")


def redrawn(manifest, before: str, after: str) -> list[dict]:
    """The innermost objects drawn differently, so the list can name them."""
    gids = {element["gid"] for element in manifest.get("elements", ())}
    groups = []
    for svg in (before, after):
        # Source identifiers name the file, which every copy changes.
        text = svg.decode("utf-8") if isinstance(svg, bytes) else svg
        root = ET.fromstring(re.sub(r"tvsrc_\w+", "", text).encode("utf-8"))
        _name_clips_by_shape(root)
        groups.append({node.get("id"): node for node in root.iter() if node.get("id") in gids})
    old, new = groups
    differ = {
        gid for gid in old.keys() & new.keys() if ET.tostring(old[gid]) != ET.tostring(new[gid])
    }
    outer = {
        gid for gid in differ if any(node.get("id") in differ - {gid} for node in old[gid].iter())
    }
    return [{**appearance(), "gid": gid, "prop": "geometry"} for gid in sorted(differ - outer)]


def _name_clips_by_shape(root) -> None:
    """Clip names differ between two drawings of one region; compare the regions."""
    shapes = {
        f"url(#{clip.get('id')})": "".join(ET.tostring(part, encoding="unicode") for part in clip)
        for clip in root.iter()
        if clip.tag.rpartition("}")[2] == "clipPath"
    }
    for node in root.iter():
        for name, value in node.attrib.items():
            if value in shapes:
                node.set(name, shapes[value])


def shifted(shown, saved, size_pt, limit=0.25) -> list[dict]:
    """Plot areas the copy places more than ``limit`` pt from where the preview has them.

    The project stores layer edges as whole page units; a coarse page can move
    an edge far enough to be worth telling the user, though not to refuse.
    """
    positions = [
        {
            element["gid"]: field["value"]
            for element in manifest["elements"]
            for field in element["editable"]
            if field["prop"] == "position" and field.get("value") is not None
        }
        for manifest in (shown, saved)
    ]
    wanted, actual = positions

    def edges(box):
        left, bottom, width, height = box
        return left, bottom, left + width, bottom + height

    pages = (*size_pt, *size_pt)
    return [
        {
            "gid": gid,
            "prop": "position",
            "wanted": box,
            "actual": actual[gid],
            "kind": "style",
            "reason": "mismatch",
        }
        for gid, box in wanted.items()
        if gid in actual
        and max(abs(a - b) * p for a, b, p in zip(edges(box), edges(actual[gid]), pages)) > limit
    ]


def stays(shown, saved, size_pt, gid, limit=0.25) -> bool:
    """Whether every edge of ``gid`` is drawn within ``limit`` pt of where the preview has it."""
    boxes = [
        next((e.get("bbox") for e in manifest["elements"] if e["gid"] == gid), None)
        for manifest in (shown, saved)
    ]
    if None in boxes:
        return boxes[0] is boxes[1]
    edges = [(x, y, x + w, y + h) for x, y, w, h in boxes]
    return all(abs(a - b) * p <= limit for a, b, p in zip(*edges, (*size_pt, *size_pt)))


def appearance() -> dict:
    """The page looks different although no single value does."""
    return {"gid": None, "prop": "appearance", "wanted": None, "actual": None, "kind": "style"}


def report(page, dropped, differences, *, patches=(), reasons=None, changed=None):
    """One entry per value the copy does not hold as previewed, data first.

    ``differences`` come from reopening the copy and are authoritative. Dropped
    changes that no reopened value shows are still listed, so none goes missing.
    A difference in a value outside ``changed`` only follows from another one.
    """
    reasons = reasons or {}
    entries = []
    listed = set()
    gone = {(item[1], item[2]) for item in dropped if item[0] == "style"}
    lost = [item[1] for item in dropped if item[0] == "data"]
    settings = [item[1] for item in dropped if item[0] == "setting"]
    # An object the user only moved, and whose position is listed, is drawn
    # elsewhere for that reason alone: one entry, not the position and the outline.
    moved = {gid for gid, prop in gone if prop == "pos_frac"}
    moved -= {gid for gid, prop in changed or () if prop != "pos_frac"}
    for entry in differences:
        key = entry["gid"], entry["prop"]
        if entry["prop"] == "geometry" and entry["gid"] in moved:
            continue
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
        if item:
            why = reasons.get(item, "unsupported")
        else:
            follows = entry["kind"] != "data" and changed is not None and key not in changed
            # A legend swatch's link to its curve is how the colour is kept, never
            # a second thing the user changed.
            follows = follows or (
                entry["prop"] == "binding"
                and any(
                    other["gid"] == entry["gid"] and other["prop"] != "binding"
                    for other in differences
                )
            )
            why = "follows" if follows else "mismatch"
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
    for path in settings:
        why = reasons.get(("setting", path), "unsupported")
        if path[0] == "column_metadata" and len(path) > 1:
            column = path[1]
            if not any(e["kind"] == "data" and e["gid"] == column for e in entries):
                entries.append(
                    {"gid": column, "prop": "label", "wanted": None, "actual": None}
                    | {"kind": "data", "reason": why}
                )
            continue
        # ``("series", id, "pie", field)`` names its series and field.
        gid = path[1] if path[0] in ("axes", "series", "texts") and len(path) > 1 else None
        entries.append(
            {"gid": gid, "prop": str(path[-1]), "wanted": None, "actual": None}
            | {"kind": "setting", "reason": why}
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
    order = {"mismatch": 1, "follows": 2}
    entries.sort(key=lambda entry: (entry["kind"] != "data", order.get(entry["reason"], 0)))
    return [{"page": page, **entry} for entry in entries]


def attributed(entries: list[dict], changed: bool) -> list[dict]:
    """Give every list something to name.

    When only knock-on values differ, they are what the user's changes came out
    as. On a page without changes nothing explains them: the copy was written
    wrongly.
    """
    if not entries or any(entry["reason"] != "follows" for entry in entries):
        return entries
    if not changed:
        raise ValueError("The reopened copy differs and no change explains it")
    return [{**entry, "reason": "mismatch"} for entry in entries]
