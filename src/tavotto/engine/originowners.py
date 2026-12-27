"""Which object each previewed element is, independent of its position in the figure.

A gid such as ``axes_0.lines_0`` numbers artists in the order they are drawn.
Restoring a setting that cannot be written can reorder, add or remove artists,
so a kept edit has to follow its object to the new number, or be dropped with it.
An object is described by what it plots: its series and worksheet columns, the
row of a bar, the curve of a legend entry, the text of a tick label.
"""

from __future__ import annotations

import collections
import re

_INDEXED = re.compile(r"(.*?)_(\d+)$")


def _series_key(series: dict) -> tuple:
    return (
        "series",
        *(str(series.get(k)) for k in ("kind", "node", "x", "y", "y2", "yerr", "grid")),
    )


def _row_key(series: dict | None, dataset: dict, index: int) -> tuple:
    """The worksheet row behind the ``index``-th drawn mark of ``series``."""
    columns = dataset.get("columns", {})
    xs, ys = columns.get((series or {}).get("x")), columns.get((series or {}).get("y"))
    if xs is None or ys is None or len(xs) != len(ys):
        return ("position", index, len(xs or ()))
    drawn = [i for i, value in enumerate(ys) if value not in ("", None)]
    if index >= len(drawn):
        return ("position", index, len(xs))
    value = xs[drawn[index]]
    return ("row", str(value), sum(str(xs[i]) == str(value) for i in drawn[:index]))


def _value_at(values: list | None, row: int) -> tuple:
    if values is None or row >= len(values):
        return ("position", row, len(values or ()))
    value = str(values[row])
    return ("row", value, sum(str(v) == value for v in values[:row]))


def _member(values: list | None, used: list[int], index: int) -> tuple:
    """Which of one series' several marks ``index`` is, by what it stands for."""
    if len(used) < 2:
        return ()
    ordinal = used.index(index)
    categories = list(dict.fromkeys(str(v) for v in values or ()))
    if len(categories) == len(used):
        return ("category", categories[ordinal])
    if len(values or ()) == len(used):
        return _value_at(values, ordinal)
    return ("ordinal", ordinal, *categories)


def owners(manifest: dict, gid_roles: dict, chart: dict) -> dict:
    """``{gid: description}`` of every element; equal descriptions are one object."""
    model, binding = chart.get("model", {}), chart.get("binding", {})
    series = {sr["id"]: sr for sr in model.get("series", ())}
    legends = {leg["id"]: leg for leg in binding.get("legend", ())}
    dataset = model.get("dataset", {})
    elements = {e["gid"]: e for e in manifest.get("elements", ())}
    # The numbers one role uses in a container: "the line" or "the second of them".
    siblings = collections.defaultdict(list)
    for gid in elements:
        match = _INDEXED.match(gid.rsplit(".", 1)[-1])
        if match:
            siblings[gid_roles.get(gid), gid.rpartition(".")[0], match[1]].append(int(match[2]))
    columns = dataset.get("columns", {})

    def role_key(gid):
        role = gid_roles.get(gid)
        if role is None:
            return ("gid", gid), None
        kind, _, name = role.partition(":")
        if kind == "series" and name in series:
            return _series_key(series[name]), series[name]
        return (kind, name), None

    def describe(gid, seen=()):
        key, sr = role_key(gid)
        if key[0] == "gid":
            return key
        element = elements[gid]
        parts = gid.split(".")
        path = []
        for depth, token in enumerate(parts):
            match = _INDEXED.match(token)
            if match is None:
                path.append(token)
                continue
            word, index = match[1], int(match[2])
            if depth == 0 and word == "axes":
                path.append(word)
            elif word == "bar" and depth > 1:
                path.append((word, _row_key(sr, dataset, index)))
            elif word == "texts" and depth and parts[depth - 1] == "legend":
                source = (element.get("legend_entry") or {}).get("source_gid")
                entries = legends.get(key[1], {}).get("entries", ())
                entry = next((e for e in entries if e.get("index") == index), None)
                if source in elements and source not in seen:
                    path.append((word, describe(source, (*seen, gid))))
                elif entry and entry.get("series") in series:
                    path.append((word, _series_key(series[entry["series"]])))
                else:
                    path.append((word, entry.get("label") if entry else index))
            elif word.endswith("ticklabels"):
                path.append((word, element.get("label")))
            elif sr is None:
                many = len(siblings[gid_roles.get(gid), ".".join(parts[:depth]), word]) > 1
                path.append((word, index) if many else word)
            elif word.endswith("label"):
                # Sector labels are numbered by the worksheet row they start at.
                path.append((word, _value_at(columns.get(sr.get("x")), index)))
            else:
                used = sorted(siblings[gid_roles.get(gid), ".".join(parts[:depth]), word])
                path.append((word, *_member(columns.get(sr.get("x")), used, index)))
        return (key, *path)

    return {gid: describe(gid) for gid in elements}


def rehome(shown: dict, reduced: dict) -> dict:
    """``{shown gid: gid of the same object in reduced, or None}``."""
    there = collections.defaultdict(list)
    for gid, key in reduced.items():
        there[key].append(gid)
    here = collections.Counter(shown.values())
    mapping = {}
    for gid, key in shown.items():
        found = there.get(key, [])
        if len(found) == 1 and here[key] == 1:
            mapping[gid] = found[0]
        else:
            # Indistinguishable objects keep their number only if none came or went.
            mapping[gid] = gid if gid in found and len(found) == here[key] else None
    return mapping


def moved_patches(patches, asked, mapping, imported, identities):
    """``patches`` with every asked edit on its own object, and the edits that cannot be.

    ``asked`` is the ``(gid, prop)`` the user changed, in shown numbers,
    ``imported`` the project's own values in the restored numbering.
    """
    kept, lost, moved, left = [], [], [], set()
    for patch in patches:
        key = patch["gid"], patch["prop"]
        if key not in asked:
            kept.append(patch)
            continue
        target = mapping.get(patch["gid"], patch["gid"])
        identity = patch.get("identity")
        if target is None or (identity and identities.get(target) != identity):
            lost.append(key)
            left.add(key)
            continue
        if target != patch["gid"]:
            left.add(key)
        moved.append({**patch, "gid": target})
    taken = {(p["gid"], p["prop"]) for p in moved}
    kept = [p for p in kept if (p["gid"], p["prop"]) not in taken]
    taken |= {(p["gid"], p["prop"]) for p in kept}
    kept += [
        {"gid": gid, "prop": prop, "value": imported[gid, prop]}
        for gid, prop in left - taken
        if (gid, prop) in imported
    ]
    return kept + moved, lost


def _related(gid: str, other: str, elements: dict) -> bool:
    if gid == other or gid.startswith(other + ".") or other.startswith(gid + "."):
        return True
    covers = (elements.get(other) or {}).get("alias_covers") or {}
    return any(
        gid in names
        for groups in (covers.values() if isinstance(covers, dict) else ())
        for names in groups.values()
    )


def misplaced(shown_manifest, shown, candidate, original, reduced, asked) -> list[tuple]:
    """Values the copy gives an object nobody asked to change.

    ``shown`` and ``reduced`` describe the objects of the preview the user saw
    and of the restored panel the copy was written from; ``candidate`` and
    ``original`` are reopened manifests. This looks only at the written bytes, so
    it catches an edit that followed a number to another object.
    """

    def values(manifest):
        return {
            (e["gid"], f["prop"]): f.get("value")
            for e in manifest["elements"]
            for f in e["editable"]
        }

    seen, after, before = values(shown_manifest), values(candidate), values(original)
    wanted = [(gid, prop, seen[gid, prop]) for gid, prop in asked if (gid, prop) in seen]
    elements = {e["gid"]: e for e in candidate["elements"]}
    wrong = []
    for (gid, prop), value in after.items():
        if (gid, prop) not in before or before[gid, prop] == value:
            continue
        claims = [g for g, p, v in wanted if p == prop and v == value]
        if claims and not any(
            _related(gid, other, elements)
            for claim in claims
            for other, key in reduced.items()
            if key == shown.get(claim)
        ):
            wrong.append((gid, prop))
    return wrong
