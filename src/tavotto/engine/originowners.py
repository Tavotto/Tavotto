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
_BAR = re.compile(r"\.bar_(\d+)$")


def _series_key(series: dict) -> tuple:
    return (
        "series",
        *(
            str(series.get(k))
            for k in ("kind", "node", "x", "y", "y2", "yerr", "yerr_minus", "grid")
        ),
    )


def _drawn_rows(series: dict | None, dataset: dict) -> list[tuple] | None:
    """``(x, y)`` of each drawn mark of ``series`` in order, or ``None`` without both columns."""
    columns = dataset.get("columns", {})
    xs, ys = columns.get((series or {}).get("x")), columns.get((series or {}).get("y"))
    if xs is None or ys is None or len(xs) != len(ys):
        return None
    return [(str(x), str(y)) for x, y in zip(xs, ys) if y not in ("", None)]


def _row_key(series: dict | None, dataset: dict, index: int) -> tuple:
    """The worksheet row behind the ``index``-th drawn mark of ``series``."""
    rows = _drawn_rows(series, dataset)
    if rows is None or index >= len(rows):
        columns = dataset.get("columns", {})
        named = [columns.get((series or {}).get(k)) for k in ("x", "y")]
        return ("position", index, *(len(values or ()) for values in named))
    name = rows[index][0]
    # Rows of one name are told apart by their order, which holds only while all
    # of them are the same: with one removed, the first is another row.
    namesakes = tuple(y for x, y in rows if x == name)
    if len(namesakes) == 1:
        return ("row", name)
    return ("row", name, sum(x == name for x, _ in rows[:index]), namesakes)


def _value_at(values: list | None, row: int) -> tuple:
    if values is None or row >= len(values):
        return ("position", row, len(values or ()))
    value = str(values[row])
    same = [str(v) == value for v in values]
    return ("row", value, sum(same[:row]), sum(same))


def _label_key(values: list | None, used: list[int], index: int) -> tuple:
    """A sector label by its group when each group has one, or else by its row."""
    if len({str(v) for v in values or ()}) == len(used) and index < len(values or ()):
        return ("category", str(values[index]))
    return _value_at(values, index)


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
    # Two series of the same columns are told apart by their ids.
    plotted = collections.Counter(map(_series_key, series.values()))

    def series_key(sr):
        key = _series_key(sr)
        return key if plotted[key] == 1 else (*key, sr["id"])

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
            return series_key(series[name]), series[name]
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
                    path.append((word, series_key(series[entry["series"]])))
                else:
                    path.append((word, entry.get("label") if entry else index))
            elif word.endswith("ticklabels"):
                path.append((word, element.get("label")))
            elif sr is None:
                many = len(siblings[gid_roles.get(gid), ".".join(parts[:depth]), word]) > 1
                path.append((word, index) if many else word)
            elif word.endswith("label"):
                # Sector labels are numbered by the worksheet row they start at.
                used = siblings[gid_roles.get(gid), ".".join(parts[:depth]), word]
                path.append((word, _label_key(columns.get(sr.get("x")), used, index)))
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
        for gid, prop in sorted(left - taken)
        if (gid, prop) in imported
    ]
    return kept + moved, lost


def misplaced(shown_manifest, shown, candidate, original, reduced, asked) -> list[tuple]:
    """Edited values the copy gives an object the user never saw them on.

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
    edited = [(prop, seen[gid, prop]) for gid, prop in asked if (gid, prop) in seen]
    there = collections.defaultdict(list)
    for gid, key in shown.items():
        there[key].append(gid)
    wrong = []
    for (gid, prop), value in after.items():
        if (gid, prop) not in before or before[gid, prop] == value or (prop, value) not in edited:
            continue
        counterparts = there.get(reduced.get(gid), [])
        if counterparts:
            if not any(seen.get((other, prop)) == value for other in counterparts):
                wrong.append((gid, prop))
        # A restored object the preview had no room for may only take a value
        # that the preview itself spread over several objects.
        elif sum(p == prop and v == value for (_, p), v in seen.items()) <= edited.count(
            (prop, value)
        ):
            wrong.append((gid, prop))
    return wrong


def wrong_rows(shown, restored, gid_roles, mapping, asked) -> list[tuple]:
    """Edited bars whose exact datum is another bar of the restored panel.

    This compares the plotted numbers themselves, not the descriptions the
    mapping came from: a mistake there cannot also hide itself here.
    """
    before = {sr["id"]: sr for sr in shown["model"].get("series", ())}
    after = {sr["id"]: sr for sr in restored["model"].get("series", ())}
    wrong = []
    for gid, prop in asked:
        kind, _, name = (gid_roles.get(gid) or "").partition(":")
        old, new = (_BAR.search(g or "") for g in (gid, mapping.get(gid, gid)))
        if kind != "series" or name not in before or name not in after or not (old and new):
            continue
        here = _drawn_rows(before[name], shown["model"]["dataset"])
        there = _drawn_rows(after[name], restored["model"]["dataset"])
        if not here or not there or int(old[1]) >= len(here):
            continue
        datum, index = here[int(old[1])], int(new[1])
        if datum in there and (index >= len(there) or there[index] != datum):
            wrong.append((gid, prop))
    return wrong
